"""Loopback-first HTTP application. No unauthenticated remote write surface."""

import asyncio
import hmac
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from . import __version__
from .errors import ArtError
from .models import (AssetInput, AssetSpec, EvaluationInput, EvaluationScores, ExportInput,
                     GenerationInput, ImageInput, ProjectInput, ResolveInput, ReviewInput, StyleInput)
from .service import ArtService


class RebaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    style_id: str


class BodyLimitMiddleware:
    """Bound streamed bodies too, including requests without Content-Length."""

    def __init__(self, app, limit=50 * 1024**2):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        messages, total = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            total += len(message.get("body", b""))
            if total > self.limit:
                response = JSONResponse({"error": "Request exceeds 50 MiB", "code": "request_size"}, status_code=413)
                return await response(scope, receive, send)
            messages.append(message)
            if not message.get("more_body", False):
                break
        iterator = iter(messages)

        async def replay():
            try:
                return next(iterator)
            except StopIteration:
                return await receive()

        return await self.app(scope, replay, send)


def _loopback(hostname):
    return hostname in {"127.0.0.1", "::1", "localhost", "testserver"}


def create_app(data_dir=None, *, token=None, worker=True):
    root = data_dir or os.environ.get("AIGA_DATA_DIR", ".art-data")
    service = ArtService(root)
    token = token if token is not None else os.environ.get("AIGA_TOKEN", "")
    stop = threading.Event()

    def worker_loop():
        while not stop.is_set():
            try:
                result = service.worker_once()
            except Exception:
                # Recovery happens through leases and explicit evidence; do not print
                # request payloads/credentials or repeatedly re-submit uncertain jobs.
                result = None
            stop.wait(3 if result else 1)

    @asynccontextmanager
    async def lifespan(app):
        service.recover_expired()
        thread = None
        if worker:
            thread = threading.Thread(target=worker_loop, daemon=True, name="aiga-worker")
            thread.start()
        yield
        stop.set()
        if thread:
            # Paid calls may be in flight. Their leases keep them from being replayed.
            await asyncio.to_thread(thread.join, 1)

    app = FastAPI(title="AI Game Art", version=__version__, lifespan=lifespan,
                  description="Local game art production. All mutation clients send X-AIGA-Request: 1.")
    app.state.service = service
    app.state.token_required = bool(token)
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        host = request.url.hostname or ""
        # Only an explicit access token permits a non-loopback Host (DNS rebinding).
        if not _loopback(host) and not token:
            return JSONResponse({"error": "Remote access requires AIGA_TOKEN", "code": "remote_disabled"}, status_code=403)
        path = request.url.path
        if path.startswith("/api/") and token:
            authorization = request.headers.get("authorization", "")
            if not hmac.compare_digest(authorization, "Bearer " + token):
                return JSONResponse({"error": "Access token required", "code": "unauthorized"}, status_code=401)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("x-aiga-request") != "1":
                return JSONResponse({"error": "X-AIGA-Request: 1 header required", "code": "request_header"}, status_code=403)
            origin = request.headers.get("origin")
            if origin:
                source = urlsplit(origin)
                target = urlsplit(str(request.url))
                if source.scheme not in ("http", "https") or source.netloc != target.netloc or source.scheme != target.scheme:
                    return JSONResponse({"error": "Cross-origin writes are disabled", "code": "origin"}, status_code=403)
            length = request.headers.get("content-length")
            try:
                if length and int(length) > 50 * 1024**2:
                    return JSONResponse({"error": "Request exceeds 50 MiB", "code": "request_size"}, status_code=413)
            except ValueError:
                return JSONResponse({"error": "Invalid request size", "code": "request_size"}, status_code=400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
            "img-src 'self' blob: data:; connect-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if path.startswith("/api/") and not path.startswith("/api/objects/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ArtError)
    async def art_error(request, exc):
        return JSONResponse({"error": exc.message, "code": exc.code}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Avoid echoing image bodies or accidentally entered secrets.
        details = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse({"error": "输入参数有误", "code": "validation", "details": details}, status_code=422)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"error": str(exc.detail), "code": "http_error"}, status_code=exc.status_code)

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "token_required": bool(token)}

    @app.get("/api/providers")
    def providers():
        from .providers import provider_status
        return provider_status()

    @app.get("/api/projects")
    def projects():
        return service.list_projects()

    @app.post("/api/projects", status_code=201)
    def project_create(data: ProjectInput):
        return service.create_project(data)

    @app.get("/api/projects/{project_id}")
    def project_get(project_id: str):
        return service.project_detail(project_id)

    @app.patch("/api/projects/{project_id}")
    def project_update(project_id: str, data: ProjectInput):
        return service.update_project(project_id, data)

    @app.post("/api/demo")
    def demo():
        return service.seed_demo()

    @app.post("/api/projects/{project_id}/styles", status_code=201)
    def style_publish(project_id: str, data: StyleInput):
        return service.publish_style(project_id, data)

    @app.get("/api/styles/{style_id}")
    def style_get(style_id: str):
        return service.store.required("styles", style_id)

    @app.post("/api/objects", status_code=201)
    def object_create(data: ImageInput):
        return service.store.put_base64(data.data_base64)

    @app.get("/api/objects/{object_hash}")
    def object_get(object_hash: str):
        path = service.store.object_path(object_hash)
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.post("/api/projects/{project_id}/assets", status_code=201)
    def asset_create(project_id: str, data: AssetInput):
        return service.add_asset(project_id, data)

    @app.get("/api/assets/{asset_id}")
    def asset_get(asset_id: str):
        return service.asset(asset_id)

    @app.patch("/api/assets/{asset_id}/spec")
    def asset_spec(asset_id: str, data: AssetSpec):
        return service.update_asset_spec(asset_id, data)

    @app.get("/api/assets/{asset_id}/brief")
    def asset_brief(asset_id: str):
        return service.brief(asset_id)

    @app.post("/api/assets/{asset_id}/generate", status_code=202)
    def generation(asset_id: str, data: GenerationInput):
        return service.queue_generation(asset_id, data)

    @app.get("/api/attempts/{attempt_id}")
    def attempt_get(attempt_id: str):
        return service.store.required("attempts", attempt_id)

    @app.get("/api/attempts/{attempt_id}/packet")
    def attempt_packet(attempt_id: str):
        return FileResponse(service.attempt_packet(attempt_id), media_type="application/zip",
                            filename=f"{attempt_id}-brief.zip")

    @app.post("/api/attempts/{attempt_id}/poll")
    def attempt_poll(attempt_id: str):
        return service.poll_attempt(attempt_id)

    @app.post("/api/attempts/{attempt_id}/image")
    def attempt_image(attempt_id: str, data: ImageInput):
        return service.ingest_attempt(attempt_id, data)

    @app.post("/api/attempts/{attempt_id}/resolve")
    def attempt_resolve(attempt_id: str, data: ResolveInput):
        return service.resolve_attempt(attempt_id, data)

    @app.post("/api/attempts/{attempt_id}/review", status_code=201)
    def attempt_review(attempt_id: str, data: ReviewInput):
        return service.review(attempt_id, data)

    @app.post("/api/assets/{asset_id}/rebase")
    def asset_rebase(asset_id: str, data: RebaseInput):
        return service.rebase_asset(asset_id, data.style_id)

    @app.post("/api/projects/{project_id}/exports", status_code=201)
    def export_create(project_id: str, data: ExportInput):
        return service.create_export(project_id, data)

    @app.post("/api/exports/{export_id}/validate")
    def export_validate(export_id: str):
        return service.validate_export(export_id)

    @app.get("/api/exports/{export_id}/download")
    def export_download(export_id: str):
        return FileResponse(service.export_archive(export_id), media_type="application/zip", filename=f"{export_id}.zip")

    @app.post("/api/projects/{project_id}/evaluations", status_code=201)
    def evaluation_create(project_id: str, data: EvaluationInput):
        return service.create_evaluation(project_id, data)

    @app.get("/api/evaluations/{evaluation_id}")
    def evaluation_get(evaluation_id: str):
        return service.evaluation(evaluation_id)

    @app.post("/api/evaluations/{evaluation_id}/scores")
    def evaluation_score(evaluation_id: str, data: EvaluationScores):
        return service.score_evaluation(evaluation_id, data)

    web = Path(__file__).parent / "web"
    if web.is_dir():
        app.mount("/static", StaticFiles(directory=web), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(web / "index.html")

    return app
