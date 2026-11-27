"""OpenAI Images HTTP adapter with explicit model selection and no submit retry."""

from __future__ import annotations

import base64
import binascii
import os

import httpx

from .base import (
    GenerationRequest, GenerationResult, MAX_IMAGE_BYTES, ProviderError,
    bounded_response, create_client, http_failure, network_failure, parse_json,
    reference_bytes, request_id, save_output, validate_request, validated_base_url,
)


def _usage(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in ("total_tokens", "input_tokens", "output_tokens"):
        n = value.get(key)
        if type(n) is int and n >= 0:
            result[key] = n
    details = value.get("input_tokens_details")
    if isinstance(details, dict):
        result["input_tokens_details"] = {k: v for k, v in details.items()
                                          if k in {"text_tokens", "image_tokens"} and type(v) is int and v >= 0}
    return result


class OpenAIProvider:
    def __init__(self, *, client: httpx.Client | None = None):
        # An injected client is used only by contract tests; runtime config is env-only.
        self._client = client

    def generate(self, request: GenerationRequest) -> GenerationResult:
        try:
            validate_request(request)
            key = os.environ.get("OPENAI_API_KEY", "").strip()
            model = request.model or os.environ.get("OPENAI_IMAGE_MODEL", "").strip()
            if not key:
                raise ProviderError("Set OPENAI_API_KEY on the server to enable this provider.")
            if not model or len(model) > 200:
                raise ProviderError("Select an image model explicitly, or set OPENAI_IMAGE_MODEL on the server.")
            if request.seed is not None:
                raise ProviderError("OpenAI Images does not expose a reproducible seed parameter; omit seed for this adapter.")
            base_url = validated_base_url(os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
            size = request.options.get("size")
            if size is None:
                size = "1536x1024" if request.width > request.height * 1.2 else "1024x1536" if request.height > request.width * 1.2 else "1024x1024"
            # Keep a conservative cross-model size set; the runtime fits to the asset canvas.
            if not isinstance(size, str) or size not in {"1024x1024", "1536x1024", "1024x1536", "auto"}:
                raise ProviderError("OpenAI adapter size must be 1024x1024, 1536x1024, 1024x1536, or auto.")
            quality = request.options.get("quality", "auto")
            if not isinstance(quality, str) or quality not in {"auto", "low", "medium", "high", "xhigh", "max"}:
                raise ProviderError("Invalid image quality option.")
            background = request.options.get("background", "transparent" if request.options.get("transparent", True) else "opaque")
            if not isinstance(background, str) or background not in {"auto", "transparent", "opaque"}:
                raise ProviderError("Invalid background option.")
            refs, files = [], []
            total_bytes = 0
            for index, reference in enumerate(request.references):
                data, info = reference_bytes(reference)
                total_bytes += len(data)
                if total_bytes > 40 * 1024 * 1024:
                    raise ProviderError("Combined references exceed the adapter's 40 MiB limit.")
                refs.append(info)
                extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[info["format"]]
                mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[info["format"]]
                files.append(("image[]", (f"reference-{index + 1}.{extension}", data, mime)))
            prompt = request.prompt
            if refs:
                prompt += "\n\nAttached reference roles, in upload order:\n" + "\n".join(
                    f"{index + 1}. {info['role']}: {info['label']}" for index, info in enumerate(refs))
            if request.negative_prompt:
                prompt += "\n\nAvoid: " + request.negative_prompt
            if len(prompt) > 32000:
                raise ProviderError("Combined prompt and reference descriptions exceed 32000 characters.")
            payload = {"model": model, "prompt": prompt, "n": 1, "size": size,
                       "quality": quality, "background": background, "output_format": "png"}
            fidelity = request.options.get("input_fidelity")
            if fidelity is not None:
                if not refs or not isinstance(fidelity, str) or fidelity not in {"high", "low"}:
                    raise ProviderError("input_fidelity requires references and high or low.")
                if model == "gpt-image-1.5" or (model == "gpt-image-1-mini" and fidelity == "low"):
                    payload["input_fidelity"] = fidelity
                else:
                    raise ProviderError("Only explicitly supported older image models accept input_fidelity. Omit it for newer models.")
            headers = {"Authorization": f"Bearer {key}", "X-Client-Request-Id": request.attempt_id}
            metadata = {"provider": "openai", "model": model, "references": refs,
                        "client_request_id": request.attempt_id, "requested_size": size,
                        "target_size": [request.width, request.height], "seed_supported": False,
                        "cost_status": "unknown_until_provider_billing"}
        except (ProviderError, OSError) as exc:
            return GenerationResult("failed", actual_cost=0.0, error=str(exc) if isinstance(exc, ProviderError) else "Could not load a frozen reference image.")

        client = self._client or create_client()
        try:
            if files:
                status, response_headers, data = bounded_response(client, "POST", base_url + "/images/edits",
                    headers=headers, data={k: str(v) for k, v in payload.items()}, files=files)
            else:
                status, response_headers, data = bounded_response(client, "POST", base_url + "/images/generations", headers=headers, json=payload)
            rid = request_id(response_headers)
            if rid:
                metadata["request_id"] = rid
            if not 200 <= status < 300:
                return http_failure(status, metadata)
            result = parse_json(data)
            images = result.get("data")
            if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
                raise ProviderError("Provider returned no unambiguous single image; reconcile this attempt.")
            encoded = images[0].get("b64_json")
            if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE_BYTES * 4 // 3 + 4):
                raise ProviderError("Provider did not return a supported bounded base64 image. URL-only responses are not downloaded automatically.")
            try:
                pixels = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ProviderError("Provider returned malformed base64 image data.") from exc
            output, info = save_output(request, pixels)
            metadata.update(info)
            metadata["usage"] = _usage(result.get("usage"))
            return GenerationResult("succeeded", output_path=output, actual_cost=None, metadata=metadata)
        except httpx.HTTPError as exc:
            result = network_failure(exc)
            result.metadata = metadata
            return result
        except (ProviderError, OSError) as exc:
            return GenerationResult("unknown", metadata=metadata,
                error=str(exc) if isinstance(exc, ProviderError) else "Generation may have completed, but the image could not be archived. Reconcile this attempt.")
        finally:
            if self._client is None:
                client.close()

    def poll(self, job_id: str, request: GenerationRequest) -> GenerationResult:
        return GenerationResult("unknown", job_id=job_id or None,
            error="The synchronous Images endpoint has no job polling API. Reconcile the saved request ID or upload the known output; do not automatically resubmit.")
