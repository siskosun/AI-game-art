"""Domain service used identically by the studio, CLI and MCP.

All state transitions are transactional. External calls happen after reservation
and a single-worker claim. An uncertain call is never automatically resubmitted.
"""

import json
import math
import os
import random
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from .errors import ArtError
from .models import (AssetInput, AssetSpec, EvaluationInput, EvaluationScores, ExportInput,
                     GenerationInput, ImageInput, ProjectInput, ResolveInput, ReviewInput, StyleInput)
from .storage import Store, canonical, digest, utcnow

ACTIVE_STATES = ("queued", "running", "pending", "awaiting_input", "unknown")
LEASE_SECONDS = 900
RUBRIC = {
    "coherence": "1: contradicts shared visual grammar; 3: mixed; 5: consistently follows frozen rules",
    "readability": "1: unreadable at target scale; 3: readable with issues; 5: immediately clear",
    "identity": "1: loses canonical identity; 3: some drift; 5: preserves distinctive identity",
}


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _check_options(value, depth=0):
    if depth > 12:
        raise ArtError("options_depth", "Options are too deeply nested")
    if isinstance(value, dict):
        for key, child in value.items():
            if re.search(r"(api.?key|authorization|password|secret|access.?token|base.?url)", key, re.I):
                raise ArtError("secret_in_options", "Configure credentials and service URLs through environment variables")
            _check_options(child, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_options(item, depth + 1)
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        raise ArtError("invalid_options", "Options must be JSON data")
    if isinstance(value, float) and not math.isfinite(value):
        raise ArtError("invalid_options", "Options must contain finite numbers")


class ArtService:
    def __init__(self, root: str | Path):
        self.store = Store(root)
        self._demo_lock = threading.Lock()

    def _budget(self, project_id, db=None):
        attempts = self.store.all(
            "SELECT t.state,t.estimated_cost,t.actual_cost FROM attempts t JOIN assets a ON a.id=t.asset_id "
            "WHERE a.project_id=?", (project_id,), db)
        reserved = spent = known = estimated = 0.0
        for a in attempts:
            if a["state"] in ACTIVE_STATES:
                reserved += max(a["estimated_cost"], a["actual_cost"] or 0)
            else:
                amount = a["actual_cost"] if a["actual_cost"] is not None else a["estimated_cost"]
                spent += amount
                if a["actual_cost"] is None:
                    estimated += amount
                else:
                    known += amount
        return {"reserved_usd": round(reserved, 6), "spent_usd": round(spent, 6),
                "known_cost_usd": round(known, 6), "estimated_spend_usd": round(estimated, 6),
                "cost_note": "Unknown billed costs remain estimates; provider invoices are authoritative."}

    def list_projects(self):
        projects = self.store.all("SELECT * FROM projects ORDER BY created_at DESC,id")
        for project in projects:
            project.update(self._budget(project["id"]))
            assets = self.store.all("SELECT * FROM assets WHERE project_id=?", (project["id"],))
            project.update(asset_count=len(assets),
                           approved_count=sum(a["status"] == "approved" and not self._is_stale(a) for a in assets))
        return projects

    def create_project(self, data: ProjectInput | dict):
        data = ProjectInput.model_validate(data) if isinstance(data, dict) else data
        project_id = new_id("project")
        with self.store.transaction() as db:
            db.execute("INSERT INTO projects(id,name,brief,target_engine,budget_usd,created_at) VALUES(?,?,?,?,?,?)",
                       (project_id, data.name, data.brief, data.target_engine, data.budget_usd, utcnow()))
            self.store.event(db, project_id, "project.created", data.model_dump())
        return self.store.required("projects", project_id)

    def update_project(self, project_id, data: ProjectInput | dict):
        data = ProjectInput.model_validate(data) if isinstance(data, dict) else data
        with self.store.transaction() as db:
            self.store.required("projects", project_id, db)
            budget = self._budget(project_id, db)
            if data.budget_usd < budget["spent_usd"] + budget["reserved_usd"]:
                raise ArtError("budget_reserved", "Budget cannot be lower than already accounted costs", 409)
            db.execute("UPDATE projects SET name=?,brief=?,target_engine=?,budget_usd=? WHERE id=?",
                       (data.name, data.brief, data.target_engine, data.budget_usd, project_id))
            self.store.event(db, project_id, "project.updated", data.model_dump())
        return self.project_detail(project_id)["project"]

    def project_detail(self, project_id):
        project = self.store.required("projects", project_id)
        project.update(self._budget(project_id))
        assets = [self._asset_view(a) for a in self.store.all(
            "SELECT * FROM assets WHERE project_id=? ORDER BY created_at,id", (project_id,))]
        project.update(asset_count=len(assets), approved_count=sum(a["status"] == "approved" for a in assets))
        return {
            "project": project,
            "styles": self.store.all("SELECT * FROM styles WHERE project_id=? ORDER BY version DESC", (project_id,)),
            "assets": assets,
            "exports": [self._export_view(e) for e in self.store.all(
                "SELECT * FROM exports WHERE project_id=? ORDER BY created_at DESC", (project_id,))],
            "events": self.store.all("SELECT * FROM events WHERE project_id=? ORDER BY id DESC LIMIT 200", (project_id,)),
            "evaluations": [self.evaluation(e["id"]) for e in self.store.all(
                "SELECT id FROM evaluations WHERE project_id=? ORDER BY created_at DESC", (project_id,))],
        }

    def publish_style(self, project_id, data: StyleInput | dict):
        data = StyleInput.model_validate(data) if isinstance(data, dict) else data
        spec = data.spec.model_dump()
        _check_options(spec["tokens"])
        if len(canonical(spec)) > 250000:
            raise ArtError("style_size", "Style specification is too large")
        for reference in spec["references"]:
            self.store.object_path(reference["object_hash"])
        style_id, fingerprint = new_id("style"), digest(canonical(spec).encode())
        with self.store.transaction() as db:
            self.store.required("projects", project_id, db)
            version = db.execute("SELECT COALESCE(max(version),0)+1 FROM styles WHERE project_id=?",
                                 (project_id,)).fetchone()[0]
            db.execute("INSERT INTO styles VALUES(?,?,?,?,?,?,?)",
                       (style_id, project_id, version, data.name, fingerprint, canonical(spec), utcnow()))
            db.execute("UPDATE projects SET active_style_id=? WHERE id=?", (style_id, project_id))
            self.store.event(db, project_id, "style.published",
                             {"style_id": style_id, "version": version, "fingerprint": fingerprint})
        return self.store.required("styles", style_id)

    def add_asset(self, project_id, data: AssetInput | dict):
        data = AssetInput.model_validate(data) if isinstance(data, dict) else data
        asset_id = new_id("asset")
        with self.store.transaction() as db:
            project = self.store.required("projects", project_id, db)
            style_id = data.style_id or project["active_style_id"]
            if not style_id:
                raise ArtError("style_required", "Publish a style before planning assets")
            style = self.store.required("styles", style_id, db)
            if style["project_id"] != project_id:
                raise ArtError("project_mismatch", "Style belongs to another project")
            if data.spec.palette_policy == "exact" and not style["spec"]["palette"]:
                raise ArtError("palette_required", "Exact palette assets require a non-empty style palette")
            dependencies = list(dict.fromkeys(data.dependencies + ([data.canonical_id] if data.canonical_id else [])))
            for item_id in dependencies:
                if self.store.required("assets", item_id, db)["project_id"] != project_id:
                    raise ArtError("project_mismatch", "Dependencies must belong to the same project")
            if db.execute("SELECT 1 FROM assets WHERE project_id=? AND slug=?", (project_id, data.slug)).fetchone():
                raise ArtError("duplicate_slug", "Asset slug already exists in this project", 409)
            db.execute(
                "INSERT INTO assets(id,project_id,slug,name,category,family,entity,style_id,spec,dependencies,"
                "canonical_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (asset_id, project_id, data.slug, data.name, data.category, data.family, data.entity, style_id,
                 canonical(data.spec.model_dump(exclude_none=True)), canonical(dependencies), data.canonical_id, utcnow()))
            self.store.event(db, project_id, "asset.created", {"asset_id": asset_id, "slug": data.slug, "style_id": style_id})
        return self.asset(asset_id)

    def _is_stale(self, asset, attempt=None, db=None, seen=None):
        if not (attempt or asset["current_attempt_id"]):
            return False
        attempt = attempt or self.store.required("attempts", asset["current_attempt_id"], db)
        if attempt["style_id"] != asset["style_id"] or attempt["asset_revision"] != asset["revision"]:
            return True
        seen = (seen or set()) | {asset["id"]}
        for dep_id, pinned in attempt["dependency_snapshot"].items():
            if dep_id in seen:
                return True
            dep = self.store.required("assets", dep_id, db)
            if not dep["approved_attempt_id"] or dep["status"] != "approved":
                return True
            current = self.store.required("attempts", dep["approved_attempt_id"], db)
            if current["output_hash"] != pinned["output_hash"] or self._is_stale(dep, current, db, seen):
                return True
        return False

    def _asset_view(self, asset):
        result = dict(asset)
        result["style_version"] = self.store.required("styles", asset["style_id"])["version"]
        result["image_url"] = None
        result["stale"] = self._is_stale(asset)
        if result["stale"]:
            result["status"] = "stale"
        if asset["current_attempt_id"]:
            attempt = self.store.required("attempts", asset["current_attempt_id"])
            result["attempt_state"] = attempt["state"]
            result["qa"] = attempt["qa"]
            if attempt["output_hash"]:
                result["image_url"] = f"/api/objects/{attempt['output_hash']}"
        return result

    def asset(self, asset_id):
        asset = self._asset_view(self.store.required("assets", asset_id))
        asset["attempts"] = self.store.all("SELECT * FROM attempts WHERE asset_id=? ORDER BY created_at DESC,id",
                                          (asset_id,))
        asset["reviews"] = self.store.all(
            "SELECT r.* FROM reviews r JOIN attempts t ON t.id=r.attempt_id WHERE t.asset_id=? ORDER BY r.created_at DESC",
            (asset_id,))
        asset["style"] = self.store.required("styles", asset["style_id"])
        return asset

    def rebase_asset(self, asset_id, style_id):
        with self.store.transaction() as db:
            asset = self.store.required("assets", asset_id, db)
            style = self.store.required("styles", style_id, db)
            if asset["project_id"] != style["project_id"]:
                raise ArtError("project_mismatch", "Style belongs to another project")
            if asset["spec"].get("palette_policy") == "exact" and not style["spec"]["palette"]:
                raise ArtError("palette_required", "Exact palette assets require a non-empty style palette")
            self._ensure_no_active(asset_id, db)
            if asset["style_id"] == style_id:
                return self._asset_view(asset)
            db.execute("UPDATE assets SET style_id=?,revision=revision+1,approved_attempt_id=NULL,status='planned' WHERE id=?",
                       (style_id, asset_id))
            self.store.event(db, asset["project_id"], "asset.rebased",
                             {"asset_id": asset_id, "from": asset["style_id"], "to": style_id})
        return self.asset(asset_id)

    def update_asset_spec(self, asset_id, spec):
        spec = AssetSpec.model_validate(spec).model_dump(exclude_none=True)
        with self.store.transaction() as db:
            asset = self.store.required("assets", asset_id, db)
            style = self.store.required("styles", asset["style_id"], db)
            if spec.get("palette_policy") == "exact" and not style["spec"]["palette"]:
                raise ArtError("palette_required", "Exact palette assets require a non-empty style palette")
            self._ensure_no_active(asset_id, db)
            db.execute("UPDATE assets SET spec=?,revision=revision+1,status='planned',approved_attempt_id=NULL WHERE id=?",
                       (canonical(spec), asset_id))
            self.store.event(db, asset["project_id"], "asset.spec_changed", {"asset_id": asset_id, "spec": spec})
        return self.asset(asset_id)

    def _ensure_no_active(self, asset_id, db):
        row = db.execute("SELECT state FROM attempts WHERE asset_id=? AND state IN (?,?,?,?,?)",
                         (asset_id, *ACTIVE_STATES)).fetchone()
        if row:
            raise ArtError("active_attempt", f"Asset has a {row[0]} attempt; finish or reconcile it before starting another", 409)

    def brief(self, asset_id, db=None):
        asset = self.store.required("assets", asset_id, db)
        style = self.store.required("styles", asset["style_id"], db)
        rules = [r for r in style["spec"]["rules"]
                 if r["scope"] == "project" or r["target"] == "*" or asset.get(r["scope"]) == r["target"]]
        references = list(style["spec"]["references"])
        snapshot = {}
        for dependency_id in asset["dependencies"]:
            dep = self.store.required("assets", dependency_id, db)
            if dep["status"] != "approved" or not dep["approved_attempt_id"] or self._is_stale(dep, db=db):
                raise ArtError("dependency_not_ready", f"Approve current canonical/dependency asset first: {dep['name']}", 409)
            attempt = self.store.required("attempts", dep["approved_attempt_id"], db)
            snapshot[dependency_id] = {"attempt_id": attempt["id"], "output_hash": attempt["output_hash"]}
            references.append({"object_hash": attempt["output_hash"],
                               "role": "identity" if dependency_id == asset["canonical_id"] else "context",
                               "label": dep["name"]})
        lines = [asset["spec"].get("prompt", ""), "ART DIRECTION", style["spec"]["summary"]]
        lines += [f"{r['strength'].upper()} [{r['id']}]: {r['instruction']}" for r in rules]
        if style["spec"]["palette"]:
            lines.append("Palette: " + ", ".join(style["spec"]["palette"]))
        lines.append(f"Target canvas {asset['spec']['width']} x {asset['spec']['height']}; "
                     f"transparent background: {asset['spec']['transparent']}.")
        return {"asset_id": asset_id, "asset_revision": asset["revision"], "style_id": style["id"],
                "style_fingerprint": style["fingerprint"], "spec": asset["spec"], "rules": rules,
                "references": references, "dependency_snapshot": snapshot, "prompt": "\n".join(lines),
                "negative_prompt": asset["spec"].get("negative_prompt", "")}

    def queue_generation(self, asset_id, data: GenerationInput | dict):
        data = GenerationInput.model_validate(data) if isinstance(data, dict) else data
        _check_options(data.options)
        if len(canonical(data.options)) > 500000:
            raise ArtError("options_size", "Generation options are too large")
        if data.provider == "openai" and data.estimated_cost <= 0:
            raise ArtError("cost_required", "Set a positive estimated cost before a paid generation")
        from .providers import provider_status
        availability = {p["id"]: p for p in provider_status()}
        provider = availability.get(data.provider)
        if not provider or not provider["available"]:
            raise ArtError("provider_unavailable", provider.get("reason", "Provider unavailable") if provider else "Unknown provider")
        input_hash = digest(canonical(data.model_dump(exclude={"idempotency_key"})).encode())
        with self.store.transaction() as db:
            asset = self.store.required("assets", asset_id, db)
            if data.idempotency_key:
                existing = self.store.one("SELECT * FROM attempts WHERE asset_id=? AND idempotency_key=?",
                                          (asset_id, data.idempotency_key), db)
                if existing:
                    if existing["input_fingerprint"] != input_hash:
                        raise ArtError("idempotency_conflict", "Idempotency key was already used for different parameters", 409)
                    return existing
            self._ensure_no_active(asset_id, db)
            project = self.store.required("projects", asset["project_id"], db)
            budget = self._budget(project["id"], db)
            if budget["spent_usd"] + budget["reserved_usd"] + data.estimated_cost > project["budget_usd"] + 1e-9:
                raise ArtError("budget_exceeded", "Project budget would be exceeded; no generation was submitted", 409)
            brief = self.brief(asset_id, db)
            options = dict(data.options)
            options.setdefault("recipe", asset["spec"].get("recipe", "potion"))
            options["palette"] = self.store.required("styles", asset["style_id"], db)["spec"]["palette"]
            options["transparent"] = asset["spec"]["transparent"]
            options["pixel_art"] = asset["spec"].get("pixel_art", False)
            request = {**brief, "options": options, "model": data.model}
            attempt_id, now = new_id("attempt"), utcnow()
            db.execute(
                "INSERT INTO attempts(id,asset_id,provider,model,actor,state,estimated_cost,idempotency_key,input_fingerprint,"
                "request,dependency_snapshot,style_id,asset_revision,created_at,updated_at) VALUES(?,?,?,?,?,'queued',?,?,?,?,?,?,?,?,?)",
                (attempt_id, asset_id, data.provider, data.model, data.actor, data.estimated_cost, data.idempotency_key,
                 input_hash, canonical(request), canonical(brief["dependency_snapshot"]), asset["style_id"], asset["revision"], now, now))
            db.execute("UPDATE assets SET current_attempt_id=?,approved_attempt_id=NULL,status='generating' WHERE id=?",
                       (attempt_id, asset_id))
            self.store.event(db, project["id"], "attempt.queued",
                             {"attempt_id": attempt_id, "provider": data.provider, "reserved_usd": data.estimated_cost})
        return self.store.required("attempts", attempt_id)

    def _provider_request(self, attempt):
        from .providers import GenerationRequest, ReferenceImage
        request = attempt["request"]
        workdir = self.store.root / "work" / attempt["id"]
        workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        refs = [ReferenceImage(path=self.store.object_path(r["object_hash"]), role=r["role"],
                               label=r.get("label", ""), sha256=r["object_hash"]) for r in request["references"]]
        return GenerationRequest(attempt_id=attempt["id"], prompt=request["prompt"],
                                 negative_prompt=request["negative_prompt"],
                                 width=request["spec"]["width"], height=request["spec"]["height"],
                                 output_dir=workdir, references=refs, model=attempt["model"],
                                 seed=request["options"].get("seed"), options=request["options"])

    def run_attempt(self, attempt_id):
        owner = new_id("worker")
        with self.store.transaction() as db:
            attempt = self.store.required("attempts", attempt_id, db)
            if attempt["state"] != "queued":
                return attempt
            asset = self.store.required("assets", attempt["asset_id"], db)
            if self._is_stale(asset, attempt, db):
                db.execute("UPDATE attempts SET state='failed',actual_cost=0,error=?,updated_at=? WHERE id=?",
                           ("Inputs changed before execution; no provider call was made", utcnow(), attempt_id))
                db.execute("UPDATE assets SET status='failed' WHERE id=? AND current_attempt_id=?", (asset["id"], attempt_id))
                self.store.event(db, asset["project_id"], "attempt.stale_before_execution", {"attempt_id": attempt_id})
                return self.store.required("attempts", attempt_id, db)
            db.execute("UPDATE attempts SET state='running',lease_owner=?,lease_until=?,updated_at=? WHERE id=?",
                       (owner, time.time() + LEASE_SECONDS, utcnow(), attempt_id))
        from .providers import GenerationResult, get_provider
        try:
            request = self._provider_request(attempt)
        except Exception as exc:
            result = GenerationResult(status="failed", error=f"Unable to prepare generation: {type(exc).__name__}", actual_cost=0)
        else:
            try:
                result = get_provider(attempt["provider"]).generate(request)
            except Exception:
                # An unexpected provider failure might happen after the request was accepted.
                result = GenerationResult(status="unknown",
                                          error="Provider call failed unexpectedly; reconcile its outcome before retrying")
        return self._finish_result(attempt_id, owner, result)

    def _ingest_result(self, attempt, source_path):
        from .imaging import inspect_image, normalize_image
        source_path = Path(source_path)
        if source_path.is_symlink() or not source_path.is_file():
            raise ArtError("invalid_output", "Provider output is missing or unsafe")
        if source_path.stat().st_size > 32 * 1024**2:
            raise ArtError("image_size", "Provider output exceeds 32 MiB")
        source = self.store.put_image(source_path.read_bytes())
        target = self.store.root / "work" / attempt["id"] / f"normalized-{uuid.uuid4().hex}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        transform = normalize_image(source_path, target, attempt["request"]["spec"])
        output = self.store.put_image(target.read_bytes())
        style = self.store.required("styles", attempt["style_id"])
        qa = inspect_image(target, attempt["request"]["spec"], style["spec"]["palette"])
        return source["object_hash"], output["object_hash"], qa, transform

    def _finish_result(self, attempt_id, owner, result):
        attempt = self.store.required("attempts", attempt_id)
        source_hash = output_hash = qa = None
        metadata = {**attempt["metadata"], **dict(result.metadata or {})}
        state = {"succeeded": "ready", "pending": "pending", "awaiting_input": "awaiting_input",
                 "failed": "failed", "unknown": "unknown"}.get(result.status, "unknown")
        error = result.error
        if state == "pending" and not result.job_id:
            state, error = "unknown", "Provider returned pending without a job ID; reconcile before retry"
        if state == "ready":
            try:
                source_hash, output_hash, qa, transform = self._ingest_result(attempt, result.output_path)
                metadata["transform"] = transform
            except Exception as exc:
                # Keep paid generation distinct from a local image-processing failure.
                state, error = "unknown", f"Output could not be ingested ({type(exc).__name__}); original work files retained"
        cost = result.actual_cost
        if cost is not None and (not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0):
            cost = None
        if cost is None:
            cost = attempt["actual_cost"]
        with self.store.transaction() as db:
            current = self.store.required("attempts", attempt_id, db)
            if current["lease_owner"] != owner:
                return current
            db.execute(
                "UPDATE attempts SET state=?,job_id=COALESCE(?,job_id),source_hash=?,output_hash=?,qa=?,metadata=?,error=?,"
                "actual_cost=?,lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                (state, result.job_id, source_hash, output_hash, canonical(qa) if qa is not None else None,
                 canonical(metadata), error, cost, utcnow(), attempt_id))
            asset = self.store.required("assets", attempt["asset_id"], db)
            status = "needs_review" if state == "ready" else "failed" if state == "failed" else "generating"
            if asset["current_attempt_id"] == attempt_id:
                db.execute("UPDATE assets SET status=? WHERE id=?", (status, asset["id"]))
            self.store.event(db, asset["project_id"], f"attempt.{state}",
                             {"attempt_id": attempt_id, "job_id": result.job_id, "error": error,
                              "output_hash": output_hash, "technical_pass": qa.get("passed") if qa else None})
        return self.store.required("attempts", attempt_id)

    def poll_attempt(self, attempt_id):
        owner = new_id("poller")
        with self.store.transaction() as db:
            attempt = self.store.required("attempts", attempt_id, db)
            if attempt["state"] not in ("pending", "unknown") or not attempt["job_id"]:
                return attempt
            if attempt["lease_owner"] and (attempt["lease_until"] or 0) > time.time():
                return attempt
            db.execute("UPDATE attempts SET lease_owner=?,lease_until=? WHERE id=?",
                       (owner, time.time() + LEASE_SECONDS, attempt_id))
        from .providers import GenerationResult, get_provider
        try:
            result = get_provider(attempt["provider"]).poll(attempt["job_id"], self._provider_request(attempt))
        except Exception:
            result = GenerationResult(status="unknown", job_id=attempt["job_id"],
                                      error="Unable to query provider; job has not been resubmitted")
        return self._finish_result(attempt_id, owner, result)

    def ingest_attempt(self, attempt_id, data: ImageInput | dict):
        data = ImageInput.model_validate(data) if isinstance(data, dict) else data
        owner = new_id("importer")
        image = self.store.put_base64(data.data_base64)
        with self.store.transaction() as db:
            attempt = self.store.required("attempts", attempt_id, db)
            if attempt["state"] not in ("awaiting_input", "unknown"):
                raise ArtError("attempt_state", "Image import requires an external or uncertain attempt", 409)
            if attempt["lease_owner"] and (attempt["lease_until"] or 0) > time.time():
                raise ArtError("attempt_busy", "Attempt is being reconciled; try again after it finishes", 409)
            db.execute("UPDATE attempts SET lease_owner=?,lease_until=? WHERE id=?",
                       (owner, time.time() + LEASE_SECONDS, attempt_id))
        from .providers import GenerationResult
        result = GenerationResult(status="succeeded", output_path=self.store.object_path(image["object_hash"]),
                                  actual_cost=data.actual_cost,
                                  metadata={**attempt["metadata"], "imported_by": data.actor,
                                            "filename": Path(data.filename).name,
                                            "provenance_note": "User-supplied pixels; generator and reference use not independently verified"})
        return self._finish_result(attempt_id, owner, result)

    def resolve_attempt(self, attempt_id, data: ResolveInput | dict):
        data = ResolveInput.model_validate(data) if isinstance(data, dict) else data
        with self.store.transaction() as db:
            attempt = self.store.required("attempts", attempt_id, db)
            if attempt["state"] not in ("unknown", "awaiting_input", "pending"):
                raise ArtError("attempt_state", "Only uncertain, pending or external attempts can be reconciled", 409)
            if attempt["lease_owner"] and (attempt["lease_until"] or 0) > time.time():
                raise ArtError("attempt_busy", "Attempt is being queried; wait before reconciling", 409)
            db.execute("UPDATE attempts SET state='failed',actual_cost=COALESCE(?,actual_cost),error=?,lease_owner=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       (data.actual_cost, data.note, utcnow(), attempt_id))
            asset = self.store.required("assets", attempt["asset_id"], db)
            db.execute("UPDATE assets SET status='failed' WHERE id=? AND current_attempt_id=?", (asset["id"], attempt_id))
            self.store.event(db, asset["project_id"], "attempt.reconciled",
                             {"attempt_id": attempt_id, "note": data.note, "actual_cost": data.actual_cost})
        return self.store.required("attempts", attempt_id)

    def recover_expired(self):
        with self.store.transaction() as db:
            rows = self.store.all("SELECT t.*,a.project_id FROM attempts t JOIN assets a ON a.id=t.asset_id "
                                  "WHERE t.state='running' AND t.lease_until<?", (time.time(),), db)
            for attempt in rows:
                db.execute("UPDATE attempts SET state='unknown',lease_owner=NULL,lease_until=NULL,error=?,updated_at=? WHERE id=?",
                           ("Worker stopped before confirming outcome; reconcile before retry", utcnow(), attempt["id"]))
                self.store.event(db, attempt["project_id"], "attempt.lease_expired", {"attempt_id": attempt["id"]})
        return len(rows)

    def worker_once(self):
        self.recover_expired()
        attempt = self.store.one("SELECT id FROM attempts WHERE state='queued' ORDER BY created_at LIMIT 1")
        if attempt:
            return self.run_attempt(attempt["id"])
        pending = self.store.one("SELECT id FROM attempts WHERE state='pending' "
                                 "AND (lease_until IS NULL OR lease_until<?) ORDER BY updated_at LIMIT 1", (time.time(),))
        if pending:
            return self.poll_attempt(pending["id"])
        return None

    def review(self, attempt_id, data: ReviewInput | dict):
        data = ReviewInput.model_validate(data) if isinstance(data, dict) else data
        review_id = new_id("review")
        with self.store.transaction() as db:
            attempt = self.store.required("attempts", attempt_id, db)
            asset = self.store.required("assets", attempt["asset_id"], db)
            if attempt["state"] != "ready" or asset["current_attempt_id"] != attempt_id:
                raise ArtError("attempt_state", "Only the current completed attempt can be reviewed", 409)
            if data.actor_type == "agent" and data.actor.casefold() == attempt["actor"].casefold():
                raise ArtError("self_review", "An agent cannot approve or critique its own output as an independent reviewer", 409)
            if data.decision == "approve":
                if not attempt["qa"] or not attempt["qa"].get("passed"):
                    raise ArtError("technical_gate", "Fix failed technical checks before approving this asset", 409)
                if self._is_stale(asset, attempt, db):
                    raise ArtError("stale", "Asset inputs have changed; generate a new attempt before approval", 409)
                self.store.object_path(attempt["output_hash"])
            db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?)",
                       (review_id, attempt_id, data.decision, data.actor, data.actor_type, data.note,
                        canonical(data.dimensions), utcnow()))
            db.execute("UPDATE assets SET status=?,approved_attempt_id=? WHERE id=?",
                       ("approved" if data.decision == "approve" else "changes_requested",
                        attempt_id if data.decision == "approve" else None, asset["id"]))
            self.store.event(db, asset["project_id"], "asset.reviewed",
                             {"asset_id": asset["id"], "attempt_id": attempt_id, "decision": data.decision,
                              "actor": data.actor, "actor_type": data.actor_type, "note": data.note,
                              "identity_assurance": "self_declared_local_operator"})
        return self.store.one("SELECT * FROM reviews WHERE id=?", (review_id,))

    def create_evaluation(self, project_id, data: EvaluationInput | dict):
        data = EvaluationInput.model_validate(data) if isinstance(data, dict) else data
        evaluation_id = new_id("eval")
        with self.store.transaction() as db:
            self.store.required("projects", project_id, db)
            attempts = []
            for attempt_id in data.attempt_ids:
                attempt = self.store.required("attempts", attempt_id, db)
                asset = self.store.required("assets", attempt["asset_id"], db)
                if asset["project_id"] != project_id or attempt["state"] != "ready" or not attempt["output_hash"]:
                    raise ArtError("candidate_invalid", "Candidates must be completed images in this project")
                attempts.append(attempt)
            if len({a["output_hash"] for a in attempts}) != len(attempts):
                raise ArtError("duplicate_candidate", "Blind comparison requires distinct images")
            for subject in data.holdout_subjects:
                if db.execute("SELECT 1 FROM holdouts WHERE project_id=? AND subject=?", (project_id, subject)).fetchone():
                    raise ArtError("holdout_reused", f"Holdout subject has already been exposed: {subject}", 409)
            random.SystemRandom().shuffle(attempts)
            candidates = [{"label": chr(65 + i), "attempt_id": a["id"], "object_hash": a["output_hash"],
                           "creator": a["actor"], "style_id": a["style_id"],
                           "style_fingerprint": self.store.required("styles", a["style_id"], db)["fingerprint"]}
                          for i, a in enumerate(attempts)]
            db.execute("INSERT INTO evaluations(id,project_id,name,actor,candidates,holdout_subjects,created_at) VALUES(?,?,?,?,?,?,?)",
                       (evaluation_id, project_id, data.name, data.actor, canonical(candidates),
                        canonical(data.holdout_subjects), utcnow()))
            for subject in data.holdout_subjects:
                db.execute("INSERT INTO holdouts VALUES(?,?,?)", (project_id, subject, evaluation_id))
            self.store.event(db, project_id, "evaluation.created",
                             {"evaluation_id": evaluation_id, "candidate_count": len(candidates),
                              "holdout_subjects": data.holdout_subjects})
        return self.evaluation(evaluation_id)

    def evaluation(self, evaluation_id):
        evaluation = self.store.required("evaluations", evaluation_id)
        evaluation["rubric"] = RUBRIC
        evaluation["limits"] = ("Blinded candidate presentation, not authenticated reviewer identity or proof of "
                                "human preference. Holdouts are registered by name; unseen exposure cannot be independently verified.")
        if evaluation["status"] == "open":
            evaluation["candidates"] = [
                {"label": c["label"], "image_url": f"/api/objects/{c['object_hash']}"}
                for c in evaluation["candidates"]]
        else:
            evaluation["candidates"] = [{**c, "image_url": f"/api/objects/{c['object_hash']}"}
                                         for c in evaluation["candidates"]]
        return evaluation

    def score_evaluation(self, evaluation_id, data: EvaluationScores | dict):
        data = EvaluationScores.model_validate(data) if isinstance(data, dict) else data
        with self.store.transaction() as db:
            evaluation = self.store.required("evaluations", evaluation_id, db)
            if evaluation["status"] != "open":
                raise ArtError("evaluation_complete", "Evaluation is already finalized; create a new comparison", 409)
            creators = {c["creator"].casefold() for c in evaluation["candidates"]}
            if data.actor.casefold() in creators:
                raise ArtError("self_review", "A candidate creator cannot be its blind evaluator", 409)
            expected = {c["label"] for c in evaluation["candidates"]}
            labels = [s.label for s in data.scores]
            if len(labels) != len(expected) or set(labels) != expected:
                raise ArtError("score_labels", "Score every candidate exactly once")
            db.execute("UPDATE evaluations SET status='completed',scores=?,reviewer=?,reviewer_type=?,notes=?,completed_at=? WHERE id=?",
                       (canonical([s.model_dump() for s in data.scores]), data.actor, data.actor_type,
                        data.notes, utcnow(), evaluation_id))
            self.store.event(db, evaluation["project_id"], "evaluation.completed",
                             {"evaluation_id": evaluation_id, "reviewer": data.actor, "reviewer_type": data.actor_type})
        return self.evaluation(evaluation_id)

    def _export_view(self, export):
        result = dict(export)
        result.pop("path", None)
        result["download_url"] = f"/api/exports/{export['id']}/download" if export["status"] != "historical" else None
        return result

    def create_export(self, project_id, data: ExportInput | dict):
        data = ExportInput.model_validate(data) if isinstance(data, dict) else data
        from .exporters import export_bundle
        with self.store.transaction() as db:
            project = self.store.required("projects", project_id, db)
            all_assets = self.store.all("SELECT * FROM assets WHERE project_id=? ORDER BY slug", (project_id,), db)
            requested = set(data.asset_ids)
            if requested - {a["id"] for a in all_assets}:
                raise ArtError("asset_not_found", "Requested export asset is not in this project", 404)
            selected = [a for a in all_assets if a["id"] in requested] if requested else [
                a for a in all_assets if a["status"] == "approved" and not self._is_stale(a, db=db)]
            if not selected:
                raise ArtError("no_approved_assets", "Approve at least one current asset before exporting", 409)
            assets = []
            for asset in selected:
                if not asset["approved_attempt_id"] or asset["status"] != "approved" or self._is_stale(asset, db=db):
                    raise ArtError("not_exportable", f"Asset is not approved or its dependencies changed: {asset['name']}", 409)
                attempt = self.store.required("attempts", asset["approved_attempt_id"], db)
                style = self.store.required("styles", attempt["style_id"], db)
                reviews = self.store.all("SELECT * FROM reviews WHERE attempt_id=? ORDER BY created_at,id", (attempt["id"],), db)
                assets.append({**asset, "path": self.store.object_path(attempt["output_hash"]), "sha256": attempt["output_hash"],
                               "provenance": {"attempt": attempt, "style": style, "reviews": reviews,
                                              "identity_assurance": "self_declared_local_operator",
                                              "technical_pass": bool(attempt["qa"] and attempt["qa"].get("passed"))}})
        export_id = new_id("export")
        destination = self.store.root / "exports" / export_id
        try:
            manifest = export_bundle(destination, project, assets, data.target)
        except (ValueError, OSError) as exc:
            raise ArtError("export_failed", f"Unable to build handoff: {exc}", 409) from exc
        with self.store.transaction() as db:
            # The manifest is a frozen approved snapshot at export start. Later review
            # changes do not rewrite history and are recorded by events.
            db.execute("INSERT INTO exports VALUES(?,?,?,?,?,?,?,?)",
                       (export_id, project_id, data.target, "built", str(destination), canonical(manifest),
                        canonical({"status": "not_run", "note": "Engine validation has not run"}), utcnow()))
            self.store.event(db, project_id, "export.created",
                             {"export_id": export_id, "target": data.target, "asset_ids": [a["id"] for a in assets]})
        return self._export_view(self.store.required("exports", export_id))

    def validate_export(self, export_id):
        from .exporters import validate_export
        export = self.store.required("exports", export_id)
        if not export["path"] or export["status"] == "historical":
            raise ArtError("historical_export", "This restored export is historical; rebuild it from approved assets", 409)
        result = validate_export(Path(export["path"]), export["target"])
        with self.store.transaction() as db:
            db.execute("UPDATE exports SET validation=? WHERE id=?", (canonical(result), export_id))
            self.store.event(db, export["project_id"], "export.validated",
                             {"export_id": export_id, "validation": result})
        return self._export_view(self.store.required("exports", export_id))

    def export_archive(self, export_id):
        export = self.store.required("exports", export_id)
        if not export["path"] or export["status"] == "historical":
            raise ArtError("historical_export", "Rebuild historical exports after restoring a workspace", 409)
        directory = Path(export["path"]).resolve()
        expected = (self.store.root / "exports" / export_id).resolve()
        if directory != expected or not directory.is_dir():
            raise ArtError("export_missing", "Export files are missing", 404)
        # Download the frozen release, never arbitrary newly added workspace files.
        from .exporters import verify_export_integrity
        try:
            on_disk = verify_export_integrity(directory, export["target"])
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise ArtError("integrity", f"Export integrity check failed: {exc}", 409) from exc
        if canonical(on_disk) != canonical(export["manifest"]):
            raise ArtError("integrity", "Export manifest no longer matches the frozen release", 409)
        import zipfile
        archive = directory.parent / f"{export_id}.zip"
        temporary = directory.parent / f".{export_id}-{uuid.uuid4().hex}.zip"
        try:
            with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as output:
                for entry in on_disk["files"]:
                    path = directory / entry["path"]
                    content = path.read_bytes()
                    if digest(content) != entry["sha256"]:
                        raise ArtError("integrity", "Export file changed while preparing the download", 409)
                    output.writestr(entry["path"], content)
                output.writestr("manifest.json", canonical(export["manifest"]))
            os.replace(temporary, archive)
        finally:
            temporary.unlink(missing_ok=True)
        return archive

    def attempt_packet(self, attempt_id):
        """Portable frozen brief and actual reference bytes for any external maker."""
        import zipfile
        attempt = self.store.required("attempts", attempt_id)
        directory = self.store.root / "work" / attempt_id
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / "generation-packet.zip"
        temporary = directory / f".packet-{uuid.uuid4().hex}.zip"
        brief = dict(attempt["request"])
        references = []
        try:
            with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED) as output:
                for i, reference in enumerate(brief["references"]):
                    path = self.store.object_path(reference["object_hash"])
                    name = f"references/{i + 1:02d}-{reference['role']}{path.suffix}"
                    output.write(path, name)
                    references.append({**reference, "file": name})
                brief["references"] = references
                brief["attempt_id"] = attempt_id
                brief["instructions"] = (
                    "Use the frozen visual rules and attach actual reference images in their declared roles. "
                    "Return the real output image for this attempt. Record the actual generator/model separately. "
                    "This brief does not grant visual approval."
                )
                output.writestr("brief.json", json.dumps(brief, ensure_ascii=False, indent=2))
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination

    def seed_demo(self):
        """Create real local recipe outputs, explicitly without simulated AI results."""
        with self._demo_lock:
            existing = self.store.one("SELECT * FROM projects WHERE demo_key='woodland-post'")
            if existing:
                return existing
            project = self.create_project({"name": "林间邮局", "brief": "温暖、清晰的林间邮递游戏。道具在 96 像素时仍可辨认；轮廓圆润，深色描边，苔绿和蜂蜜金作为主色。",
                                           "target_engine": "godot", "budget_usd": 20})
            self.publish_style(project["id"], {
                "name": "林间邮局 · 暖色道具",
                "spec": {"summary": "圆润剪影、简洁结构、温暖配色。优先保证小尺寸的辨识度。",
                         "palette": ["#273d3b", "#d9a441", "#7da08a", "#f4e7cb", "#c96b53"],
                         "rules": [
                             {"id": "silhouette", "instruction": "保持完整、易辨认的轮廓；不要裁掉主体。",
                              "reason": "玩家在小尺寸下识别物品"},
                             {"id": "light", "instruction": "光线来自左上方，使用少量色块表达体积。", "strength": "should"},
                             {"id": "canvas", "instruction": "每个道具保持独立透明背景，与其他道具使用一致视角。"}]}})
            for slug, name, recipe in [("forest-tonic", "林间药剂", "potion"), ("sun-gem", "日光晶石", "gem"),
                                       ("post-token", "邮局徽币", "coin"), ("oak-shield", "橡木盾牌", "shield"),
                                       ("guiding-star", "引路星", "star"), ("trail-lantern", "小径提灯", "lantern")]:
                asset = self.add_asset(project["id"], {"slug": slug, "name": name, "family": "woodland-kit",
                    "spec": {"width": 128, "height": 128, "transparent": True, "recipe": recipe,
                             "prompt": f"{name}，林间邮局中的单个游戏道具，完整主体，透明背景。"}})
                attempt = self.queue_generation(asset["id"], {"provider": "procedural", "actor": "demo-recipe",
                                                              "idempotency_key": f"demo-{slug}"})
                self.run_attempt(attempt["id"])
            with self.store.transaction() as db:
                db.execute("UPDATE projects SET demo_key='woodland-post' WHERE id=?", (project["id"],))
                self.store.event(db, project["id"], "demo.seeded",
                                 {"provider": "procedural", "visual_approval": False,
                                  "note": "Original deterministic recipe illustrations; not model-generated or human-approved"})
            return self.store.required("projects", project["id"])
