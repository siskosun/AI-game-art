"""Behavioral integration tests using real local pixels and the public domain service.

No paid model is invoked. Reviewer identities are declared test actors; these tests
verify workflow controls, not artistic quality or authenticated human approval.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

from PIL import Image, ImageDraw

from gameart.errors import ArtError
from gameart.service import ArtService


class PipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "workspace"
        self.service = ArtService(self.root)
        self.project = self.service.create_project({"name": "Forest delivery", "brief": "Readable woodland inventory props", "budget_usd": 5})
        self.style = self.publish("Warm woodland", ["#243a32", "#80ac7e", "#e8bb61", "#f7edce"])

    def tearDown(self):
        self.temporary.cleanup()

    def publish(self, name, palette):
        return self.service.publish_style(self.project["id"], {
            "name": name,
            "spec": {"summary": "Full silhouettes, common lighting, transparent canvas", "palette": palette,
                     "rules": [
                         {"id": "project-silhouette", "instruction": "Keep the entire silhouette visible"},
                         {"id": "tonic-family", "scope": "family", "target": "tonics", "instruction": "Use a single rounded vial"},
                         {"id": "gems-family", "scope": "family", "target": "gems", "instruction": "Use faceted mineral planes"}]}})

    def plan(self, slug="tonic", recipe="potion", **changes):
        data = {"slug": slug, "name": slug, "category": "prop", "family": "tonics",
                "spec": {"width": 96, "height": 96, "transparent": True, "recipe": recipe,
                         "prompt": "A single readable woodland game prop", "pivot": [.5, 1]}}
        data.update(changes)
        return self.service.add_asset(self.project["id"], data)

    def produce(self, asset, actor="maker", **options):
        queued = self.service.queue_generation(asset["id"], {"provider": "procedural", "actor": actor, "options": options})
        result = self.service.run_attempt(queued["id"])
        self.assertEqual(result["state"], "ready", result)
        self.assertTrue(result["qa"]["passed"], result["qa"])
        return result

    def approve(self, attempt, actor="reviewer", actor_type="agent"):
        return self.service.review(attempt["id"], {"decision": "approve", "actor": actor, "actor_type": actor_type,
                                                   "note": "Declared test reviewer accepted this candidate for workflow verification"})

    def assert_domain_error(self, code, function, *args, **kwargs):
        with self.assertRaises(ArtError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def import_variant(self, attempt, base_attempt, accent="#e86a55"):
        with Image.open(self.service.store.object_path(base_attempt["output_hash"])) as original:
            image = original.convert("RGBA")
        ImageDraw.Draw(image).ellipse((38, 38, 56, 56), fill=accent)
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        content = stream.getvalue()
        result = self.service.ingest_attempt(attempt["id"], {
            "filename": "manually-edited-canonical.png", "data_base64": base64.b64encode(content).decode(),
            "actor": "external-tool-operator", "actual_cost": 0})
        self.assertEqual(result["source_hash"], hashlib.sha256(content).hexdigest())
        self.assertEqual(result["state"], "ready", result)
        self.assertTrue(result["qa"]["passed"], result["qa"])
        return result

    def test_real_generation_requires_review_then_survives_reopen_and_portable_export(self):
        first = self.produce(self.plan("tonic"), actor="maker-a")
        second = self.produce(self.plan("coin", "coin"), actor="maker-b")
        self.assert_domain_error("no_approved_assets", self.service.create_export, self.project["id"], {"target": "generic"})
        self.assert_domain_error("self_review", self.approve, first, "MAKER-A", "agent")
        self.approve(first, "independent-agent", "agent")
        self.approve(second, "local-human-declaration", "human")

        # A new service instance must observe durable approval/evidence, not in-memory mocks.
        self.service = ArtService(self.root)
        detail = self.service.project_detail(self.project["id"])
        self.assertEqual(detail["project"]["approved_count"], 2)
        self.assertEqual(detail["project"]["known_cost_usd"], 0)
        self.assertTrue(all(asset["status"] == "approved" for asset in detail["assets"]))
        export = self.service.create_export(self.project["id"], {"target": "generic"})
        validated = self.service.validate_export(export["id"])
        self.assertEqual(validated["validation"]["status"], "passed", validated)
        self.assertEqual(validated["validation"]["engine_execution"], "not_applicable")
        self.assertEqual(validated["validation"]["visual_review"], "not_performed")
        archive = self.service.export_archive(export["id"])
        with zipfile.ZipFile(archive) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))
            self.assertEqual({a["sha256"] for a in manifest["assets"]}, {first["output_hash"], second["output_hash"]})
            self.assertEqual({a["provenance"]["reviews"][0]["actor_type"] for a in manifest["assets"]}, {"agent", "human"})
            self.assertTrue(all(a["provenance"]["identity_assurance"] == "self_declared_local_operator" for a in manifest["assets"]))
            for file in manifest["files"]:
                self.assertEqual(hashlib.sha256(bundle.read(file["path"])).hexdigest(), file["sha256"])
        events = [event["kind"] for event in detail["events"]]
        self.assertIn("asset.reviewed", events)
        self.assertIn("attempt.ready", events)

    def test_publish_keeps_existing_style_pin_and_rebase_requires_new_output(self):
        asset = self.plan()
        original = self.produce(asset)
        self.approve(original)
        original_export = self.service.create_export(self.project["id"], {"target": "generic", "asset_ids": [asset["id"]]})
        original_manifest = original_export["manifest"]
        newer = self.publish("Moonlight woodland", ["#1d2445", "#735ca1", "#a3c7ed", "#e4e3f5"])
        frozen = self.service.asset(asset["id"])
        self.assertEqual(frozen["style_id"], self.style["id"])
        self.assertEqual(frozen["status"], "approved")
        self.assertFalse(frozen["stale"])
        self.assertEqual(self.plan("new-style-asset")["style_id"], newer["id"])
        request_before = self.service.store.required("attempts", original["id"])["request"]

        rebased = self.service.rebase_asset(asset["id"], newer["id"])
        self.assertTrue(rebased["stale"])
        self.assertIsNone(rebased["approved_attempt_id"])
        self.assert_domain_error("stale", self.approve, original)
        self.assert_domain_error("not_exportable", self.service.create_export, self.project["id"], {"target": "generic", "asset_ids": [asset["id"]]})
        replacement = self.produce(asset, actor="maker-v2")
        self.approve(replacement)
        self.assertEqual(replacement["request"]["style_id"], newer["id"])
        self.assertNotEqual(replacement["output_hash"], original["output_hash"])
        self.assertEqual(self.service.store.required("attempts", original["id"])["request"], request_before)
        old_export = self.service.validate_export(original_export["id"])
        self.assertEqual(old_export["manifest"], original_manifest)
        self.assertEqual(old_export["validation"]["status"], "passed")
        self.assertEqual(old_export["manifest"]["assets"][0]["provenance"]["style"]["id"], self.style["id"])

    def test_canonical_bytes_are_handed_to_external_production_and_changes_invalidate_dependents(self):
        base = self.plan("canonical-vial")
        child = self.plan("healing-vial", canonical_id=base["id"])
        self.assert_domain_error("dependency_not_ready", self.service.queue_generation, child["id"], {"provider": "external"})
        baseline = self.produce(base)
        self.approve(baseline)
        queued = self.service.queue_generation(child["id"], {"provider": "external", "actor": "external-maker"})
        external = self.service.run_attempt(queued["id"])
        self.assertEqual(external["state"], "awaiting_input")
        self.assertFalse(external["metadata"]["model_called"])
        self.assertEqual(external["request"]["dependency_snapshot"][base["id"]]["output_hash"], baseline["output_hash"])
        identity = next(r for r in external["request"]["references"] if r["role"] == "identity")
        self.assertEqual(identity["object_hash"], baseline["output_hash"])
        brief_path = self.root / "work" / queued["id"] / "generation-brief.json"
        brief = json.loads(brief_path.read_text())
        self.assertEqual(len(brief["references"]), 1)
        reference_file = brief_path.parent / brief["references"][0]["file"]
        self.assertEqual(hashlib.sha256(reference_file.read_bytes()).hexdigest(), baseline["output_hash"])
        self.assertEqual({r["id"] for r in external["request"]["rules"]}, {"project-silhouette", "tonic-family"})
        derivative = self.import_variant(external, baseline)
        self.approve(derivative, "local-human", "human")
        before = self.service.create_export(self.project["id"], {"target": "generic", "asset_ids": [child["id"]]})
        self.assertEqual(before["manifest"]["assets"][0]["provenance"]["attempt"]["dependency_snapshot"][base["id"]]["output_hash"], baseline["output_hash"])

        # Replacing a canonical output cannot silently keep old derivatives current.
        updated_base = self.produce(base, recipe="gem")
        self.approve(updated_base)
        self.assertNotEqual(updated_base["output_hash"], baseline["output_hash"])
        self.assertTrue(self.service.asset(child["id"])["stale"])
        self.assert_domain_error("stale", self.approve, derivative)
        self.assert_domain_error("not_exportable", self.service.create_export, self.project["id"], {"target": "generic", "asset_ids": [child["id"]]})
        queued_again = self.service.queue_generation(child["id"], {"provider": "external", "actor": "external-maker"})
        pending = self.service.run_attempt(queued_again["id"])
        current = self.import_variant(pending, updated_base, accent="#d8c66d")
        self.approve(current, "local-human", "human")
        self.assertFalse(self.service.asset(child["id"])["stale"])
        after = self.service.create_export(self.project["id"], {"target": "generic", "asset_ids": [child["id"]]})
        self.assertNotEqual(after["manifest"]["assets"][0]["sha256"], before["manifest"]["assets"][0]["sha256"])
        self.assertEqual(self.service.validate_export(before["id"])["validation"]["status"], "passed")

    def test_failed_technical_output_can_be_revised_but_not_approved_or_exported(self):
        asset = self.plan("opaque-mistake")
        queued = self.service.queue_generation(asset["id"], {"provider": "external", "actor": "outside-tool"})
        self.service.run_attempt(queued["id"])
        stream = io.BytesIO()
        Image.new("RGB", (96, 96), "red").save(stream, format="PNG")
        imported = self.service.ingest_attempt(queued["id"], {"data_base64": base64.b64encode(stream.getvalue()).decode(), "actor": "uploader"})
        self.assertEqual(imported["state"], "ready")
        self.assertFalse(imported["qa"]["passed"])
        self.assert_domain_error("technical_gate", self.approve, imported)
        self.assert_domain_error("not_exportable", self.service.create_export, self.project["id"], {"target": "generic", "asset_ids": [asset["id"]]})
        self.service.review(imported["id"], {"decision": "revise", "actor": "reviewer", "actor_type": "agent", "note": "Remove the opaque background"})
        repaired = self.produce(asset, actor="repair-maker")
        self.approve(repaired)
        self.assertEqual(self.service.asset(asset["id"])["status"], "approved")
        self.assertEqual(self.service.store.required("attempts", imported["id"])["qa"]["passed"], False)

    def test_blind_comparison_hides_creators_until_finalized_and_records_holdout_exposure(self):
        first = self.produce(self.plan("candidate-one", "potion"), actor="maker-one")
        second = self.produce(self.plan("candidate-two", "gem"), actor="maker-two")
        evaluation = self.service.create_evaluation(self.project["id"], {"name": "Frozen-brief comparison", "attempt_ids": [first["id"], second["id"]],
                                                                           "holdout_subjects": ["Snow Fox"], "actor": "coordinator"})
        self.assertEqual(evaluation["status"], "open")
        self.assertEqual(evaluation["holdout_subjects"], ["snow fox"])
        for candidate in evaluation["candidates"]:
            self.assertEqual(set(candidate), {"label", "image_url"})
        public = json.dumps(self.service.project_detail(self.project["id"])["evaluations"])
        self.assertNotIn(first["id"], public)
        self.assertNotIn("maker-one", public)
        scores = [{"label": c["label"], "coherence": 4, "readability": 4, "identity": 3,
                   "note": "Declared test scores; no claim of calibrated human preference"} for c in evaluation["candidates"]]
        self.assert_domain_error("self_review", self.service.score_evaluation, evaluation["id"], {"actor": "MAKER-ONE", "actor_type": "human", "scores": scores})
        duplicated = [dict(scores[0]), dict(scores[0])]
        self.assert_domain_error("score_labels", self.service.score_evaluation, evaluation["id"], {"actor": "fresh-reviewer", "scores": duplicated})
        complete = self.service.score_evaluation(evaluation["id"], {"actor": "fresh-reviewer", "actor_type": "agent", "scores": scores})
        self.assertEqual(complete["status"], "completed")
        self.assertEqual({c["attempt_id"] for c in complete["candidates"]}, {first["id"], second["id"]})
        self.assertTrue(all(c["style_fingerprint"] == self.style["fingerprint"] for c in complete["candidates"]))
        self.assert_domain_error("evaluation_complete", self.service.score_evaluation, evaluation["id"], {"actor": "fresh-reviewer", "scores": scores})
        self.assert_domain_error("holdout_reused", self.service.create_evaluation, self.project["id"], {"name": "Cannot reuse unseen subject", "attempt_ids": [first["id"], second["id"]], "holdout_subjects": [" SNOW FOX "], "actor": "coordinator"})

    def test_duplicate_command_and_concurrent_workers_do_not_create_extra_attempts(self):
        asset = self.plan()
        command = {"provider": "procedural", "actor": "maker", "idempotency_key": "stable-request"}
        with ThreadPoolExecutor(max_workers=2) as workers:
            queued = list(workers.map(lambda _: self.service.queue_generation(asset["id"], command), range(2)))
        self.assertEqual(queued[0]["id"], queued[1]["id"])
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _: self.service.run_attempt(queued[0]["id"]), range(2)))
        completed = self.service.asset(asset["id"])
        self.assertEqual(len(completed["attempts"]), 1)
        self.assertEqual(completed["attempts"][0]["state"], "ready")
        self.assertEqual(self.service.queue_generation(asset["id"], command)["id"], queued[0]["id"])
        self.assert_domain_error("idempotency_conflict", self.service.queue_generation, asset["id"], dict(command, options={"recipe": "gem"}))

    @unittest.skipUnless(shutil.which("godot") or shutil.which("godot4") or os.environ.get("AIGA_GODOT_BIN"), "Godot editor not installed")
    def test_approved_real_pixels_reach_actual_godot_import_and_scene_execution(self):
        attempt = self.produce(self.plan("engine-ready"))
        self.approve(attempt, "declared-art-director", "human")
        export = self.service.create_export(self.project["id"], {"target": "godot"})
        validated = self.service.validate_export(export["id"])
        result = validated["validation"]
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["structural"], "passed")
        self.assertEqual(result["engine_execution"], "passed")
        self.assertEqual(result["visual_review"], "not_performed")
        self.assertEqual(validated["manifest"]["assets"][0]["sha256"], attempt["output_hash"])
        self.assertTrue(any(c["name"] == "native_import" and c["passed"] for c in result["checks"]))
        self.assertTrue(any(c["name"] == "native_scene" and c["passed"] for c in result["checks"]))


if __name__ == "__main__":
    unittest.main()
