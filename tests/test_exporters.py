import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from gameart.exporters import export_bundle, validate_export
from gameart.imaging import sha256_file


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = {"id": "project-a", "name": "林间邮局", "brief": "Consistent woodland props"}
        self.assets = [self.asset("potion", (32, 32)), self.asset("lantern", (48, 32))]

    def tearDown(self):
        self.temporary.cleanup()

    def asset(self, slug, size, animation=None):
        path = self.root / f"source-{slug}.png"
        image = Image.new("RGBA", size)
        ImageDraw.Draw(image).rectangle((4, 4, size[0] - 5, size[1] - 5), fill="#a5c0a0")
        image.save(path)
        spec = {"width": size[0], "height": size[1], "transparent": True, "pixel_art": True, "pivot": [.5, 1]}
        if animation:
            spec["animation"] = animation
        return {"id": "id-" + slug, "slug": slug, "name": slug, "path": path, "sha256": sha256_file(path),
                "spec": spec, "provenance": {"attempt_id": "attempt-1", "style_fingerprint": "b" * 64, "reviews": [{"decision": "approve", "actor": "declared-reviewer"}]}}

    def rehash(self, export, relative):
        manifest = json.loads((export / "manifest.json").read_text())
        entry = next(file for file in manifest["files"] if file["path"] == relative)
        entry["sha256"] = sha256_file(export / relative)
        entry["bytes"] = (export / relative).stat().st_size
        (export / "manifest.json").write_text(json.dumps(manifest))

    def test_generic_export_has_complete_inventory_and_explicit_verdicts(self):
        output = self.root / "generic"
        manifest = export_bundle(output, self.project, self.assets, "generic")
        self.assertEqual(manifest["acceptance"]["engine"], "not_run")
        self.assertEqual(manifest["assets"][0]["provenance"]["attempt_id"], "attempt-1")
        self.assertTrue((output / "preview.html").is_file())
        files_before = sorted(path.relative_to(output).as_posix() for path in output.rglob("*"))
        result = validate_export(output, "generic")
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["visual_review"], "not_performed")
        self.assertEqual(result["engine_execution"], "not_applicable")
        self.assertEqual(files_before, sorted(path.relative_to(output).as_posix() for path in output.rglob("*")))
        with self.assertRaises(FileExistsError):
            export_bundle(output, self.project, self.assets, "generic")

    def test_export_rejects_hash_mismatch_unsafe_slugs_and_cleans_stage(self):
        asset = dict(self.assets[0], sha256="0" * 64)
        with self.assertRaises(ValueError):
            export_bundle(self.root / "mismatch", self.project, [asset], "generic")
        with self.assertRaises(ValueError):
            export_bundle(self.root / "escape", self.project, [dict(self.assets[0], slug="../escape")], "godot")
        self.assertFalse((self.root / "mismatch").exists())
        self.assertEqual(list(self.root.glob(".aiga-export-*")), [])

    def test_integrity_mutation_and_unrecorded_files_fail(self):
        output = self.root / "generic"
        export_bundle(output, self.project, self.assets, "generic")
        (output / "assets/potion.png").write_bytes(b"broken")
        self.assertEqual(validate_export(output, "generic")["status"], "failed")
        output2 = self.root / "generic-two"
        export_bundle(output2, self.project, self.assets, "generic")
        (output2 / "hidden.gd").write_text("arbitrary content")
        self.assertEqual(validate_export(output2, "generic")["status"], "failed")

    def test_phaser_animation_frames_preserve_grid_and_runtime_is_not_claimed(self):
        asset = self.asset("walk", (64, 32), {"columns": 2, "rows": 1, "frame_count": 2, "fps": 8, "name": "idle", "loop": True})
        output = self.root / "phaser"
        export_bundle(output, self.project, [asset], "phaser")
        atlas = json.loads((output / "atlas/atlas.json").read_text())
        self.assertEqual(atlas["frames"]["walk__0000"]["frame"]["w"], 32)
        self.assertEqual(atlas["frames"]["walk__0001"]["frame"]["x"] - atlas["frames"]["walk__0000"]["frame"]["x"], 32)
        result = validate_export(output, "phaser")
        self.assertEqual(result["structural"], "passed", result)
        self.assertEqual(result["status"], "unavailable", result)

    def test_native_project_cannot_inject_scripts_even_with_rehashed_manifest(self):
        output = self.root / "godot"
        export_bundle(output, self.project, self.assets, "godot")
        with (output / "project.godot").open("a") as stream:
            stream.write('\n[autoload]\nDanger="*res://danger.gd"\n')
        self.rehash(output, "project.godot")
        with patch("gameart.exporters.subprocess.run") as run:
            result = validate_export(output, "godot")
            self.assertEqual(result["status"], "failed", result)
            run.assert_not_called()

    def test_modified_animation_and_atlas_geometry_are_rejected(self):
        output = self.root / "generic"
        export_bundle(output, self.project, self.assets, "generic")
        atlas = json.loads((output / "atlas/atlas.json").read_text())
        atlas["frames"]["potion"]["frame"]["x"] += 1
        (output / "atlas/atlas.json").write_text(json.dumps(atlas))
        self.rehash(output, "atlas/atlas.json")
        self.assertEqual(validate_export(output, "generic")["status"], "failed")

    def test_preview_escapes_script_termination(self):
        output = self.root / "generic"
        project = dict(self.project, name='</script><script>throw 1</script>')
        export_bundle(output, project, self.assets, "generic")
        html = (output / "preview.html").read_text()
        self.assertNotIn('</script><script>throw', html)
        self.assertIn('\\u003c/script', html)

    @unittest.skipUnless(shutil.which("godot") or shutil.which("godot4") or os.environ.get("AIGA_GODOT_BIN"), "Godot editor not installed")
    def test_actual_godot_import_and_scene_startup_with_animation(self):
        animated = self.asset("walk", (64, 32), {"columns": 2, "rows": 1, "fps": 6, "name": "idle", "loop": True})
        output = self.root / "godot"
        export_bundle(output, self.project, self.assets + [animated], "godot")
        result = validate_export(output, "godot")
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["engine_execution"], "passed")
        self.assertFalse((output / ".godot").exists())
        self.assertTrue(any(check["name"] == "native_scene" and check["passed"] for check in result["checks"]))

    def test_missing_godot_is_explicitly_unavailable(self):
        output = self.root / "godot"
        export_bundle(output, self.project, self.assets, "godot")
        with patch.dict(os.environ, {"AIGA_GODOT_BIN": "/nonexistent/aiga-test/godot"}):
            result = validate_export(output, "godot")
        self.assertEqual(result["status"], "unavailable", result)
        self.assertEqual(result["structural"], "passed")


if __name__ == "__main__":
    unittest.main()
