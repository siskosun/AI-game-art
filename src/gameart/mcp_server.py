"""MCP adapter over the same domain service; no second task database."""

import base64
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Image

from .service import ArtService


def create_mcp(data_dir):
    service = ArtService(data_dir)
    mcp = FastMCP(
        "AI Game Art",
        instructions=(
            "Plan assets against a published frozen style. Read asset briefs and actual reference images before generation. "
            "Use queue_generation with stable idempotency keys, then run_attempt once or use the worker. "
            "Never resubmit an unknown result. Keep technical QA, declared visual review and engine validation separate. "
            "An agent cannot present its own review as independent. Do not claim human approval. "
            "Only export approved, current assets. Credentials belong to environment variables, never tool arguments."
        ),
    )

    @mcp.tool()
    def list_projects() -> list[dict]:
        """List projects, asset counts and declared budget accounting."""
        return service.list_projects()

    @mcp.tool()
    def get_project(project_id: str) -> dict:
        """Read project state, frozen styles, assets, audit events and exports."""
        return service.project_detail(project_id)

    @mcp.tool()
    def create_project(name: str, brief: str = "", target_engine: str = "godot", budget_usd: float = 20) -> dict:
        """Create a game art workspace project. Does not generate images or incur cost."""
        return service.create_project(dict(name=name, brief=brief, target_engine=target_engine, budget_usd=budget_usd))

    @mcp.tool()
    def publish_style(project_id: str, name: str, spec: dict) -> dict:
        """Publish an immutable version of rules, palette and image references. Existing assets retain their version."""
        return service.publish_style(project_id, {"name": name, "spec": spec})

    @mcp.tool()
    def import_reference(image_path: str) -> dict:
        """Import a local PNG/JPEG/WebP reference as immutable image evidence."""
        path = Path(image_path).expanduser()
        if path.stat().st_size > 32 * 1024**2:
            raise ValueError("Image exceeds 32 MiB")
        return service.store.put_image(path.read_bytes())

    @mcp.tool()
    def read_image(object_hash: str) -> Image:
        """Return the actual reference or output image so a vision-capable agent can inspect it."""
        return Image(path=str(service.store.object_path(object_hash)))

    @mcp.tool()
    def plan_asset(project_id: str, asset: dict) -> dict:
        """Plan one asset. Asset fields include slug/name/category/family/entity/spec/canonical_id/dependencies."""
        return service.add_asset(project_id, asset)

    @mcp.tool()
    def get_asset(asset_id: str) -> dict:
        """Read an asset, its generation attempts, technical reports and declared reviews."""
        return service.asset(asset_id)

    @mcp.tool()
    def get_generation_brief(asset_id: str) -> dict:
        """Resolve applicable rules and canonical reference hashes; fails if dependencies are not approved."""
        return service.brief(asset_id)

    @mcp.tool()
    def list_providers() -> list[dict]:
        """List configured providers and capabilities without exposing credentials."""
        from .providers import provider_status
        return provider_status()

    @mcp.tool()
    def queue_generation(asset_id: str, request: dict) -> dict:
        """Reserve budget and queue one generation. Supply provider/model/actor/estimated_cost/options/idempotency_key."""
        return service.queue_generation(asset_id, request)

    @mcp.tool()
    def run_attempt(attempt_id: str) -> dict:
        """Claim a queued attempt and call its provider once. May incur the already reserved provider cost."""
        return service.run_attempt(attempt_id)

    @mcp.tool()
    def get_attempt(attempt_id: str) -> dict:
        """Read generation status without submitting or polling a remote service."""
        return service.store.required("attempts", attempt_id)

    @mcp.tool()
    def poll_attempt(attempt_id: str) -> dict:
        """Query an existing known remote job ID; never submit a duplicate generation."""
        return service.poll_attempt(attempt_id)

    @mcp.tool()
    def import_attempt_image(attempt_id: str, image_path: str, actor: str, actual_cost: float | None = None) -> dict:
        """Attach real local pixels to an external/uncertain attempt. Preserve source and normalize separately."""
        path = Path(image_path).expanduser()
        if path.stat().st_size > 32 * 1024**2:
            raise ValueError("Image exceeds 32 MiB")
        return service.ingest_attempt(attempt_id, {
            "filename": path.name, "data_base64": base64.b64encode(path.read_bytes()).decode(),
            "actor": actor, "actual_cost": actual_cost})

    @mcp.tool()
    def reconcile_failed_attempt(attempt_id: str, note: str, actual_cost: float | None = None) -> dict:
        """Record an explicitly investigated failed outcome; unknown billed costs remain estimated."""
        return service.resolve_attempt(attempt_id, {"note": note, "actual_cost": actual_cost})

    @mcp.tool()
    def review_attempt(attempt_id: str, decision: str, actor: str, note: str,
                       actor_type: str = "agent", dimensions: dict | None = None) -> dict:
        """Record visual approve/revise. Inspect images first. Actor type is self-declared, not verified identity."""
        return service.review(attempt_id, {"decision": decision, "actor": actor, "actor_type": actor_type,
                                          "note": note, "dimensions": dimensions or {}})

    @mcp.tool()
    def rebase_asset(asset_id: str, style_id: str) -> dict:
        """Explicitly migrate an asset to another frozen style; invalidates its prior approval."""
        return service.rebase_asset(asset_id, style_id)

    @mcp.tool()
    def update_asset_spec(asset_id: str, spec: dict) -> dict:
        """Revise an asset brief or technical specification; preserve old attempts and invalidate approval."""
        return service.update_asset_spec(asset_id, spec)

    @mcp.tool()
    def create_blind_evaluation(project_id: str, name: str, attempt_ids: list[str],
                                actor: str, holdout_subjects: list[str] | None = None) -> dict:
        """Randomize neutral candidate labels and reserve named holdouts. Do not give judge maker commentary."""
        return service.create_evaluation(project_id, {
            "name": name, "attempt_ids": attempt_ids, "actor": actor, "holdout_subjects": holdout_subjects or []})

    @mcp.tool()
    def get_evaluation(evaluation_id: str) -> dict:
        """Read neutral images/rubric; candidate identities are revealed only after final scoring."""
        return service.evaluation(evaluation_id)

    @mcp.tool()
    def score_evaluation(evaluation_id: str, actor: str, scores: list[dict],
                         notes: str = "", actor_type: str = "agent") -> dict:
        """Finalize all candidate scores once with evidence notes. No arbitrary pass threshold or winner claim."""
        return service.score_evaluation(evaluation_id, {
            "actor": actor, "actor_type": actor_type, "scores": scores, "notes": notes})

    @mcp.tool()
    def export_project(project_id: str, target: str = "godot", asset_ids: list[str] | None = None) -> dict:
        """Build a frozen approved asset handoff for Godot/Phaser/generic. Does not assert engine or human acceptance."""
        return service.create_export(project_id, {"target": target, "asset_ids": asset_ids or []})

    @mcp.tool()
    def validate_handoff(export_id: str) -> dict:
        """Verify artifact integrity and run available actual engine checks; report unavailable runtime honestly."""
        return service.validate_export(export_id)

    @mcp.resource("gameart://project/{project_id}")
    def project_resource(project_id: str) -> dict:
        return service.project_detail(project_id)

    @mcp.resource("gameart://style/{style_id}")
    def style_resource(style_id: str) -> dict:
        return service.store.required("styles", style_id)

    return mcp
