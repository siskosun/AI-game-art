import asyncio
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from gameart.errors import ArtError
from gameart.mcp_server import create_mcp
from gameart.service import ArtService
from gameart.storage import Store, restore_backup


class StorageMcpTests(unittest.TestCase):
    def test_backup_restore_reopens_evidence_and_never_replays_queued_jobs(self):
        with tempfile.TemporaryDirectory() as temp:
            service = ArtService(Path(temp) / "original")
            project = service.seed_demo()
            asset = service.project_detail(project["id"])["assets"][0]
            queued = service.queue_generation(asset["id"], {"provider": "external", "estimated_cost": 1})
            archive = Path(temp) / "backup.zip"
            service.store.backup(archive)
            destination = Path(temp) / "restored"
            restore_backup(archive, destination)
            restored = ArtService(destination)
            detail = restored.project_detail(project["id"])
            self.assertEqual(len(detail["assets"]), 6)
            self.assertEqual(restored.store.required("attempts", queued["id"])["state"], "unknown")
            self.assertIsNone(restored.worker_once())
            for record in restored.store.all("SELECT hash FROM objects"):
                self.assertTrue(restored.store.object_path(record["hash"]).exists())
            with self.assertRaises(ArtError):
                restore_backup(archive, destination)

    def test_backup_zip_slip_and_mismatched_index_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "evil.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("backup-manifest.json", json.dumps({
                    "format": "ai-game-art-workspace", "version": 1,
                    "files": {"../escape": "bad", "state.sqlite3": "bad"}}))
                output.writestr("../escape", "no")
                output.writestr("state.sqlite3", "bad")
            with self.assertRaises(ArtError):
                restore_backup(archive, Path(temp) / "restore")
            self.assertFalse((Path(temp) / "escape").exists())

    def test_mcp_exposes_same_live_state_and_real_image_content(self):
        async def scenario(root):
            mcp = create_mcp(root)
            tools = await mcp.list_tools()
            names = {tool.name for tool in tools}
            self.assertTrue({"queue_generation", "review_attempt", "read_image", "validate_handoff"} <= names)
            await mcp.call_tool("create_project", {"name": "MCP project", "budget_usd": 0})
            service = ArtService(root)
            self.assertEqual(service.list_projects()[0]["name"], "MCP project")
            project = service.seed_demo()
            asset = service.project_detail(project["id"])["assets"][0]
            attempt = service.asset(asset["id"])["attempts"][0]
            result = await mcp.call_tool("read_image", {"object_hash": attempt["output_hash"]})
            content = result[0] if isinstance(result, tuple) else result
            self.assertTrue(any(getattr(item, "type", None) == "image" for item in content))

        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(scenario(temp))


if __name__ == "__main__":
    unittest.main()
