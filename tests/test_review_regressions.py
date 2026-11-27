"""Regression cases from an independent lifecycle and evidence review."""

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from gameart.errors import ArtError
from gameart.providers import GenerationResult
from gameart.providers.procedural import render_recipe
from gameart.service import ArtService
from gameart.storage import canonical, restore_backup


class LifecycleReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = ArtService(self.root / "workspace")
        self.project = self.service.create_project({"name": "Review fixture", "budget_usd": 2})
        self.service.publish_style(self.project["id"], {"name": "Pinned style", "spec": {}})
        self.asset = self.make_asset("first")

    def make_asset(self, slug):
        return self.service.add_asset(self.project["id"], {
            "slug": slug, "name": slug,
            "spec": {"width": 128, "height": 128, "recipe": "potion", "prompt": "A potion"},
        })

    def make_approved(self):
        attempt = self.service.queue_generation(self.asset["id"], {"provider": "procedural", "actor": "maker"})
        ready = self.service.run_attempt(attempt["id"])
        self.assertEqual(ready["state"], "ready")
        self.service.review(attempt["id"], {"decision": "approve", "actor": "reviewer", "actor_type": "human", "note": "Review fixture passes local checks."})
        return ready

    def test_poll_preserves_submission_provenance(self):
        attempt = self.service.queue_generation(self.asset["id"], {"provider": "procedural"})
        source = self.root / "source.png"
        source.write_bytes(render_recipe("potion", 128, 128))
        class Adapter:
            def generate(self, request):
                return GenerationResult("pending", job_id="remote-job", metadata={
                    "workflow_sha256": "f" * 64, "seed": 314, "references": [{"sha256": "e" * 64}]})
            def poll(self, job_id, request):
                return GenerationResult("succeeded", job_id=job_id, output_path=source,
                                        metadata={"output_node": "8"})
        with patch("gameart.providers.get_provider", return_value=Adapter()):
            self.service.run_attempt(attempt["id"])
            result = self.service.poll_attempt(attempt["id"])
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["metadata"].get("workflow_sha256"), "f" * 64)
        self.assertEqual(result["metadata"].get("seed"), 314)
        self.assertEqual(result["metadata"].get("references"), [{"sha256": "e" * 64}])
        self.assertEqual(result["metadata"]["output_node"], "8")

    def test_known_incurred_cost_cannot_be_hidden_by_an_unknown_local_result(self):
        attempt = self.service.queue_generation(self.asset["id"], {"provider": "procedural", "estimated_cost": 1})
        source = self.root / "source.png"
        source.write_bytes(render_recipe("potion", 128, 128))
        class Adapter:
            def generate(self, request):
                return GenerationResult("succeeded", output_path=source, actual_cost=3)
        with patch("gameart.providers.get_provider", return_value=Adapter()), patch.object(self.service, "_ingest_result", side_effect=OSError("disk temporarily unavailable")):
            result = self.service.run_attempt(attempt["id"])
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["actual_cost"], 3)
        budget = self.service.project_detail(self.project["id"])["project"]
        self.assertGreaterEqual(budget["spent_usd"] + budget["reserved_usd"], 3)
        other = self.make_asset("second")
        with self.assertRaises(ArtError):
            self.service.queue_generation(other["id"], {"provider": "procedural", "estimated_cost": 1})

    def test_poll_without_cost_does_not_erase_a_previously_known_cost(self):
        attempt = self.service.queue_generation(self.asset["id"], {"provider": "procedural", "estimated_cost": 1})
        source = self.root / "source.png"
        source.write_bytes(render_recipe("potion", 128, 128))
        class Adapter:
            def generate(self, request):
                return GenerationResult("pending", job_id="remote-job", actual_cost=1.5)
            def poll(self, job_id, request):
                return GenerationResult("succeeded", job_id=job_id, output_path=source, actual_cost=None)
        with patch("gameart.providers.get_provider", return_value=Adapter()):
            self.service.run_attempt(attempt["id"])
            result = self.service.poll_attempt(attempt["id"])
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["actual_cost"], 1.5)

    def test_export_download_does_not_include_unreleased_files(self):
        self.make_approved()
        export = self.service.create_export(self.project["id"], {"target": "generic"})
        directory = self.service.store.root / "exports" / export["id"]
        (directory / "local-debug.txt").write_text("This file was never released.")
        try:
            archive = self.service.export_archive(export["id"])
        except ArtError:
            return  # Refusing an altered directory is also a valid boundary.
        with zipfile.ZipFile(archive) as saved:
            self.assertNotIn("local-debug.txt", saved.namelist())

    def test_export_download_rejects_mutated_approved_pixels(self):
        self.make_approved()
        export = self.service.create_export(self.project["id"], {"target": "generic"})
        directory = self.service.store.root / "exports" / export["id"]
        (directory / "assets/first.png").write_bytes(render_recipe("gem", 128, 128))
        with self.assertRaises(ArtError):
            self.service.export_archive(export["id"])

    def test_export_download_uses_frozen_database_manifest(self):
        self.make_approved()
        export = self.service.create_export(self.project["id"], {"target": "generic"})
        manifest_path = self.service.store.root / "exports" / export["id"] / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["project"]["name"] = "Changed release attribution"
        manifest_path.write_text(canonical(manifest))
        with self.assertRaises(ArtError):
            self.service.export_archive(export["id"])

    def test_restore_verifies_object_content_address_not_only_zip_manifest(self):
        self.make_approved()
        source = self.root / "backup.zip"
        self.service.store.backup(source)
        with zipfile.ZipFile(source) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries["backup-manifest.json"])
        image_name = next(name for name in entries if name.startswith("objects/"))
        entries[image_name] = render_recipe("shield", 128, 128)
        # Outer hashes are internally consistent, but the immutable object name no
        # longer describes its content. A restore should reject this before publishing.
        manifest["files"][image_name] = hashlib.sha256(entries[image_name]).hexdigest()
        entries["backup-manifest.json"] = canonical(manifest).encode()
        altered = self.root / "altered.zip"
        with zipfile.ZipFile(altered, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        with self.assertRaises(ArtError):
            restore_backup(altered, self.root / "restored")


if __name__ == "__main__":
    unittest.main()
