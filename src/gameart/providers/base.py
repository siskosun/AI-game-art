"""Small synchronous adapter contract; job state belongs to the service."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image, UnidentifiedImageError

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_777_216


@dataclass
class ReferenceImage:
    path: Path
    role: str
    label: str = ""
    sha256: str = ""


@dataclass
class GenerationRequest:
    attempt_id: str
    prompt: str
    negative_prompt: str
    width: int
    height: int
    output_dir: Path
    references: list[ReferenceImage]
    model: str = ""
    seed: int | None = None
    options: dict = field(default_factory=dict)


@dataclass
class GenerationResult:
    status: str
    output_path: Path | None = None
    job_id: str | None = None
    actual_cost: float | None = None
    metadata: dict = field(default_factory=dict)
    error: str | None = None


class ProviderError(ValueError):
    """Safe, user-readable local validation error (no remote response bodies)."""


def validate_request(request: GenerationRequest) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request.attempt_id):
        raise ProviderError("Invalid attempt identifier.")
    if any(type(n) is not int or not 8 <= n <= 4096 for n in (request.width, request.height)):
        raise ProviderError("Asset dimensions must be integers between 8 and 4096.")
    if not isinstance(request.prompt, str) or not request.prompt.strip() or len(request.prompt) > 32000:
        raise ProviderError("A non-empty prompt of at most 32000 characters is required.")
    if not isinstance(request.negative_prompt, str) or len(request.negative_prompt) > 16000:
        raise ProviderError("Invalid negative prompt.")
    if len(request.references) > 16:
        raise ProviderError("At most 16 reference images are supported per attempt.")
    if request.seed is not None and (type(request.seed) is not int or not 0 <= request.seed < 2**63):
        raise ProviderError("Seed must be an integer from 0 to 2^63-1.")
    if not isinstance(request.options, dict):
        raise ProviderError("Provider options must be an object.")


def image_info(data: bytes) -> tuple[str, int, int]:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ProviderError("Image is empty or exceeds the 20 MiB limit.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt, width, height = im.format, im.width, im.height
            if fmt not in {"PNG", "JPEG", "WEBP"}:
                raise ProviderError("Only PNG, JPEG, and WebP raster images are supported.")
            if width * height > MAX_IMAGE_PIXELS or max(width, height) > 8192:
                raise ProviderError("Image exceeds the decoded pixel limit.")
            if getattr(im, "n_frames", 1) != 1:
                raise ProviderError("Use individual animation frames, not an animated image.")
            im.verify()
        # Some decoders defer validation until load, so verify and decode separately.
        with Image.open(io.BytesIO(data)) as im:
            im.load()
        return fmt, width, height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ProviderError("Provider returned an invalid raster image.") from exc


def reference_bytes(reference: ReferenceImage) -> tuple[bytes, dict]:
    if reference.role not in {"style", "identity", "composition", "context"}:
        raise ProviderError("Unknown reference image role.")
    path = Path(reference.path)
    if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
        raise ProviderError("Reference image is missing or exceeds the size limit.")
    data = path.read_bytes()
    fmt, width, height = image_info(data)
    digest = hashlib.sha256(data).hexdigest()
    if reference.sha256 and reference.sha256 != digest:
        raise ProviderError("Reference image no longer matches its frozen SHA-256.")
    return data, {
        "sha256": digest,
        "role": reference.role,
        "label": reference.label[:300],
        "format": fmt,
        "width": width,
        "height": height,
    }


def save_output(request: GenerationRequest, data: bytes) -> tuple[Path, dict]:
    fmt, width, height = image_info(data)
    output_dir = Path(request.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[fmt]
    digest = hashlib.sha256(data).hexdigest()
    destination = output_dir / ("source-" + digest + suffix)
    # Files are content-addressed and never overwrite a different attempt artifact.
    if destination.exists():
        if destination.is_symlink() or destination.read_bytes() != data:
            raise ProviderError("Existing output artifact does not match its content hash.")
    else:
        fd, temporary = tempfile.mkstemp(prefix=".image-", dir=output_dir)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return destination, {"source_sha256": digest, "source_width": width, "source_height": height}


def validated_base_url(value: str) -> str:
    """Only administrator environment config chooses a network endpoint."""
    try:
        url = urlsplit(value)
    except ValueError as exc:
        raise ProviderError("Provider endpoint URL is invalid.") from exc
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
        raise ProviderError("Provider endpoint must be HTTP(S) without embedded credentials.")
    if url.query or url.fragment:
        raise ProviderError("Provider endpoint must not contain query parameters or fragments.")
    if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ProviderError("Remote provider endpoints require HTTPS; HTTP is allowed only on loopback.")
    return value.rstrip("/")


def create_client() -> httpx.Client:
    # No redirects: neither tokens nor reference pixels follow a remote redirect.
    return httpx.Client(timeout=httpx.Timeout(180.0, connect=10.0, pool=10.0), follow_redirects=False)


def bounded_response(client: httpx.Client, method: str, url: str, *, limit: int = MAX_RESPONSE_BYTES, **kwargs) -> tuple[int, dict, bytes]:
    with client.stream(method, url, **kwargs) as response:
        size = 0
        chunks = []
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > limit:
                raise ProviderError("Provider response exceeds the configured size limit.")
            chunks.append(chunk)
        return response.status_code, dict(response.headers), b"".join(chunks)


def parse_json(data: bytes) -> dict:
    try:
        result = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProviderError("Provider returned an invalid JSON response.") from exc
    if not isinstance(result, dict):
        raise ProviderError("Provider returned an unexpected JSON response.")
    return result


def request_id(headers: dict) -> str | None:
    value = headers.get("x-request-id", "")
    return value if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) else None


def http_failure(status: int, metadata: dict | None = None, job_id: str | None = None) -> GenerationResult:
    # A 5xx/408 can occur after execution. Do not free a reservation on ambiguity.
    uncertain = status >= 500 or status in {408, 409} or status < 400
    return GenerationResult(
        "unknown" if uncertain else "failed", job_id=job_id, metadata=metadata or {},
        actual_cost=None if uncertain else 0.0,
        error=f"Provider returned HTTP {status}. " + ("Reconcile this attempt before retrying." if uncertain else "Request was not accepted; check provider configuration and options."),
    )


def network_failure(exc: Exception, job_id: str | None = None, *, submitting: bool = True) -> GenerationResult:
    before_send = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
    return GenerationResult(
        "failed" if submitting and before_send else "unknown", job_id=job_id,
        actual_cost=0.0 if submitting and before_send else None,
        error="Could not connect to the provider." if submitting and before_send else "The remote result is uncertain. Poll or reconcile this attempt; do not automatically resubmit.",
    )
