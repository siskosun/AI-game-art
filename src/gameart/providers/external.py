"""Manual/host-tool bridge. Never implies that a model has been called."""

from __future__ import annotations

import json
from pathlib import Path

from .base import GenerationRequest, GenerationResult, ProviderError, reference_bytes, validate_request


class ExternalProvider:
    def generate(self, request: GenerationRequest) -> GenerationResult:
        try:
            validate_request(request)
            output = Path(request.output_dir)
            output.mkdir(parents=True, exist_ok=True)
            refs = []
            for index, reference in enumerate(request.references):
                data, info = reference_bytes(reference)
                extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[info["format"]]
                filename = f"reference-{index + 1}-{info['sha256'][:12]}.{extension}"
                destination = output / filename
                if destination.exists() and destination.read_bytes() != data:
                    raise ProviderError("Existing external reference differs from its frozen bytes.")
                if not destination.exists():
                    destination.write_bytes(data)
                refs.append({**info, "file": filename})
            brief = {
                "schema_version": 1, "attempt_id": request.attempt_id,
                "prompt": request.prompt, "negative_prompt": request.negative_prompt,
                "width": request.width, "height": request.height, "model": request.model or None,
                "seed": request.seed, "references": refs,
                "instructions": "Attach every listed reference file with its declared role. Generate with your chosen tool, then upload the actual output into this same attempt. No model was called by the external adapter.",
            }
            (output / "generation-brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
            return GenerationResult("awaiting_input", metadata={"provider": "external", "references": refs, "brief_file": "generation-brief.json", "model_called": False})
        except (ProviderError, OSError) as exc:
            return GenerationResult("failed", actual_cost=0.0, error=str(exc) if isinstance(exc, ProviderError) else "Could not write the external generation packet.")

    def poll(self, job_id: str, request: GenerationRequest) -> GenerationResult:
        return GenerationResult("awaiting_input", metadata={"provider": "external", "model_called": False}, error=None)
