"""A configured ComfyUI API workflow, queue receipts, and read-only polling."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath

import httpx

from .base import (
    GenerationRequest, GenerationResult, MAX_IMAGE_BYTES, ProviderError,
    bounded_response, create_client, http_failure, network_failure, parse_json,
    reference_bytes, save_output, validate_request, validated_base_url,
)

_TOKEN = re.compile(r"__[A-Z][A-Z0-9_]*__")


def _values(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from _values(child)
    elif isinstance(value, list):
        for child in value:
            yield from _values(child)
    else:
        yield value


def _replace(value, bindings):
    if isinstance(value, dict):
        return {k: _replace(v, bindings) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, bindings) for v in value]
    if isinstance(value, str) and value in bindings:
        return bindings[value]
    return value


def _safe_image_descriptor(info: dict) -> dict:
    if not isinstance(info, dict):
        raise ProviderError("Malformed ComfyUI output image descriptor.")
    filename, folder, kind = info.get("filename"), info.get("subfolder", ""), info.get("type", "output")
    if not isinstance(filename, str) or not filename or len(filename) > 255 or "/" in filename or "\\" in filename or filename in {".", ".."}:
        raise ProviderError("ComfyUI returned an invalid image filename.")
    if not isinstance(folder, str) or len(folder) > 1024 or "\\" in folder or folder.startswith("/") or ".." in PurePosixPath(folder).parts:
        raise ProviderError("ComfyUI returned an invalid image folder.")
    if kind not in {"input", "output", "temp"}:
        raise ProviderError("ComfyUI returned an unsupported image storage type.")
    return {"filename": filename, "subfolder": folder, "type": kind}


class ComfyUIProvider:
    def __init__(self, *, client: httpx.Client | None = None):
        self._client = client

    def _url(self) -> str:
        url = os.environ.get("AIGA_COMFYUI_URL", "").strip()
        if not url:
            raise ProviderError("Set AIGA_COMFYUI_URL and AIGA_COMFYUI_WORKFLOW on the server.")
        return validated_base_url(url)

    def _workflow(self, request: GenerationRequest) -> tuple[dict, set[str], str]:
        location = os.environ.get("AIGA_COMFYUI_WORKFLOW", "").strip()
        if not location:
            raise ProviderError("Set AIGA_COMFYUI_WORKFLOW to a trusted API-format workflow file.")
        path = Path(location)
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise ProviderError("Configured ComfyUI workflow is missing or exceeds 2 MiB.")
        data = path.read_bytes()
        workflow = parse_json(data)
        if isinstance(workflow.get("prompt"), dict):
            workflow = workflow["prompt"]
        if not workflow or len(workflow) > 512 or any(not isinstance(v, dict) or not isinstance(v.get("class_type"), str) or not isinstance(v.get("inputs"), dict) for v in workflow.values()):
            raise ProviderError("Use ComfyUI's API-format workflow, not its canvas/UI JSON.")
        tokens = set()
        for value in _values(workflow):
            if isinstance(value, str):
                found = _TOKEN.findall(value)
                if found and (len(found) != 1 or value != found[0]):
                    raise ProviderError("Workflow placeholders must occupy an entire input value.")
                tokens.update(found)
        required = {"__PROMPT__", "__WIDTH__", "__HEIGHT__"}
        if request.negative_prompt:
            required.add("__NEGATIVE_PROMPT__")
        if request.model:
            required.add("__MODEL__")
        if request.seed is not None:
            required.add("__SEED__")
        required.update(f"__REF_{index}__" for index in range(len(request.references)))
        if not required <= tokens:
            raise ProviderError("Configured workflow is missing required bindings: " + ", ".join(sorted(required - tokens)))
        supported = {"__PROMPT__", "__NEGATIVE_PROMPT__", "__WIDTH__", "__HEIGHT__", "__SEED__", "__MODEL__"}
        supported.update(f"__REF_{index}__" for index in range(len(request.references)))
        if tokens - supported:
            raise ProviderError("Configured workflow requests a missing reference or unknown placeholder.")
        if "__MODEL__" in tokens and not request.model:
            raise ProviderError("This workflow requires an explicit model name for __MODEL__.")
        # When output_node is selected, all reference input nodes must participate
        # in its dependency graph. Otherwise an uploaded but orphaned image is misleading.
        output_node = request.options.get("output_node")
        if output_node is None:
            conventional_outputs = [node_id for node_id, node in workflow.items()
                                    if node["class_type"] in {"SaveImage", "PreviewImage"}]
            if len(conventional_outputs) == 1:
                output_node = conventional_outputs[0]
            elif request.references:
                raise ProviderError("Reference workflows need a single SaveImage/PreviewImage sink or an explicit output_node to verify connectivity.")
        if output_node is not None:
            output_node = str(output_node)
            if output_node not in workflow:
                raise ProviderError("Selected output_node is not in the configured workflow.")
            reachable = set()
            def visit(node_id):
                if node_id in reachable:
                    return
                reachable.add(node_id)
                for value in workflow[node_id]["inputs"].values():
                    if isinstance(value, list) and len(value) == 2 and str(value[0]) in workflow:
                        visit(str(value[0]))
            visit(output_node)
            for index in range(len(request.references)):
                token = f"__REF_{index}__"
                if not any(token in list(_values(workflow[node])) for node in reachable):
                    raise ProviderError("A reference image is not connected to the selected output node.")
        return workflow, tokens, hashlib.sha256(data).hexdigest()

    def generate(self, request: GenerationRequest) -> GenerationResult:
        try:
            validate_request(request)
            base_url = self._url()
            workflow, tokens, digest = self._workflow(request)
            reference_data = [reference_bytes(ref) for ref in request.references]
            if sum(len(data) for data, _ in reference_data) > 40 * 1024 * 1024:
                raise ProviderError("Combined references exceed the adapter's 40 MiB limit.")
            seed = request.seed if request.seed is not None else int(hashlib.sha256(request.attempt_id.encode()).hexdigest()[:15], 16)
            bindings = {"__PROMPT__": request.prompt, "__NEGATIVE_PROMPT__": request.negative_prompt,
                        "__WIDTH__": request.width, "__HEIGHT__": request.height,
                        "__SEED__": seed, "__MODEL__": request.model}
            metadata = {"provider": "comfyui", "workflow_sha256": digest, "client_id": request.attempt_id,
                        "references": [info for _, info in reference_data], "model": request.model or None,
                        "seed": seed if "__SEED__" in tokens else None, "cost_status": "not_reported_by_comfyui"}
        except (ProviderError, OSError, RecursionError) as exc:
            return GenerationResult("failed", actual_cost=0.0, error=str(exc) if isinstance(exc, ProviderError) else "Could not load the trusted ComfyUI workflow or references.")
        client = self._client or create_client()
        submitting_prompt = False
        try:
            for index, (data, info) in enumerate(reference_data):
                extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[info["format"]]
                mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[info["format"]]
                filename = f"aiga-{request.attempt_id}-{index}-{info['sha256'][:12]}.{extension}"
                status, _, body = bounded_response(client, "POST", base_url + "/upload/image", limit=1024 * 1024,
                    files={"image": (filename, data, mime)}, data={"type": "input", "overwrite": "false"})
                if not 200 <= status < 300:
                    return GenerationResult("failed", actual_cost=0.0, metadata=metadata, error=f"Reference upload returned HTTP {status}. No generation prompt was submitted.")
                uploaded = parse_json(body)
                desc = _safe_image_descriptor({"filename": uploaded.get("name"), "subfolder": uploaded.get("subfolder", ""), "type": uploaded.get("type", "input")})
                name = (desc["subfolder"] + "/" if desc["subfolder"] else "") + desc["filename"]
                if desc["type"] != "input":
                    raise ProviderError("ComfyUI reference upload did not return an input image.")
                bindings[f"__REF_{index}__"] = name
            prompt = _replace(workflow, bindings)
            submitting_prompt = True
            status, _, body = bounded_response(client, "POST", base_url + "/prompt", limit=2 * 1024 * 1024,
                json={"prompt": prompt, "client_id": request.attempt_id,
                      "extra_data": {"ai_game_art": {"attempt_id": request.attempt_id}}})
            if not 200 <= status < 300:
                return http_failure(status, metadata)
            result = parse_json(body)
            if result.get("error") or result.get("node_errors"):
                return GenerationResult("failed", actual_cost=0.0, metadata=metadata, error="ComfyUI rejected the workflow. Inspect its node validation errors in the ComfyUI server.")
            prompt_id = result.get("prompt_id")
            if not isinstance(prompt_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", prompt_id):
                raise ProviderError("ComfyUI accepted the request without a usable prompt ID. Reconcile its queue before retrying.")
            metadata["queue_number"] = result.get("number") if type(result.get("number")) is int else None
            return GenerationResult("pending", job_id=prompt_id, metadata=metadata)
        except httpx.HTTPError as exc:
            if not submitting_prompt:
                return GenerationResult("failed", actual_cost=0.0, metadata=metadata, error="Reference upload did not complete. No generation prompt was submitted.")
            result = network_failure(exc)
            result.metadata = metadata
            return result
        except (ProviderError, OSError, RecursionError) as exc:
            return GenerationResult("unknown" if submitting_prompt else "failed", metadata=metadata,
                actual_cost=None if submitting_prompt else 0.0,
                error=str(exc) if isinstance(exc, ProviderError) else "Could not prepare or read the ComfyUI request.")
        finally:
            if self._client is None:
                client.close()

    def poll(self, job_id: str, request: GenerationRequest) -> GenerationResult:
        try:
            validate_request(request)
            base_url = self._url()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
                raise ProviderError("Invalid ComfyUI prompt ID.")
        except ProviderError as exc:
            return GenerationResult("unknown", job_id=job_id or None, error=str(exc))
        client = self._client or create_client()
        metadata = {"provider": "comfyui", "client_id": request.attempt_id}
        try:
            status, _, body = bounded_response(client, "GET", base_url + "/history/" + job_id, limit=5 * 1024 * 1024)
            if not 200 <= status < 300:
                return GenerationResult("unknown", job_id=job_id, metadata=metadata, error=f"History lookup returned HTTP {status}. The existing job was not resubmitted.")
            history = parse_json(body).get(job_id)
            if not isinstance(history, dict):
                status, _, body = bounded_response(client, "GET", base_url + "/queue", limit=5 * 1024 * 1024)
                if not 200 <= status < 300:
                    return GenerationResult("unknown", job_id=job_id, metadata=metadata, error="Could not reconcile the existing job against the queue.")
                queue = parse_json(body)
                for field in ("queue_running", "queue_pending"):
                    entries = queue.get(field, [])
                    if isinstance(entries, list) and any(isinstance(item, list) and len(item) > 1 and item[1] == job_id for item in entries):
                        return GenerationResult("pending", job_id=job_id, metadata={**metadata, "queue_state": field})
                return GenerationResult("unknown", job_id=job_id, metadata=metadata, error="Job is absent from history and queue. History may have been cleared; reconcile manually before any new submission.")
            status_info = history.get("status", {})
            if isinstance(status_info, dict) and status_info.get("status_str") == "error":
                return GenerationResult("failed", job_id=job_id, metadata=metadata, error="ComfyUI reported an execution error. Inspect the retained job in its server history.")
            if isinstance(status_info, dict) and status_info.get("completed") is False:
                return GenerationResult("pending", job_id=job_id, metadata=metadata)
            outputs = history.get("outputs", {})
            if not isinstance(outputs, dict):
                raise ProviderError("Malformed ComfyUI output history.")
            image_nodes = {str(k): value["images"] for k, value in outputs.items()
                           if isinstance(value, dict) and isinstance(value.get("images"), list) and value["images"]}
            selected_node = request.options.get("output_node")
            if selected_node is None:
                if len(image_nodes) != 1:
                    raise ProviderError("Select output_node explicitly when the workflow has zero or multiple image output nodes.")
                selected_node = next(iter(image_nodes))
            images = image_nodes.get(str(selected_node))
            index = request.options.get("output_index", 0)
            if not images or type(index) is not int or index < 0 or index >= len(images):
                raise ProviderError("Selected ComfyUI output node or image index is unavailable.")
            descriptor = _safe_image_descriptor(images[index])
            status, _, image_data = bounded_response(client, "GET", base_url + "/view", limit=MAX_IMAGE_BYTES, params=descriptor)
            if not 200 <= status < 300:
                return GenerationResult("unknown", job_id=job_id, metadata=metadata, error=f"Generated image download returned HTTP {status}. Poll this job again; it was not resubmitted.")
            output_path, info = save_output(request, image_data)
            return GenerationResult("succeeded", output_path=output_path, job_id=job_id, metadata={
                **metadata, **info, "output_node": str(selected_node), "output_index": index,
                "available_images_in_node": len(images), "cost_status": "not_reported_by_comfyui",
            })
        except httpx.HTTPError as exc:
            result = network_failure(exc, job_id, submitting=False)
            result.metadata = metadata
            return result
        except (ProviderError, OSError, TypeError, ValueError) as exc:
            return GenerationResult("unknown", job_id=job_id, metadata=metadata,
                error=str(exc) if isinstance(exc, ProviderError) else "Could not read the existing ComfyUI job output. No new job was submitted.")
        finally:
            if self._client is None:
                client.close()
