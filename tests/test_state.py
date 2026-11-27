import base64
import io
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pydantic import ValidationError

from gameart.errors import ArtError
from gameart.service import ArtService


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = ArtService(self.tmp.name)
        self.project = self.service.create_project({"name": "State test", "budget_usd": 3})
        self.style = self.service.publish_style(self.project["id"], {"name": "v1", "spec": {"summary": "Clear silhouettes"}})

    def asset(self, slug="potion", **kwargs):
        return self.service.add_asset(self.project["id"], {
            "slug": slug, "name": slug, "spec": {"width": 64, "height": 64}, **kwargs})

    def test_concurrent_reservations_cannot_exceed_budget(self):
        assets = [self.asset("one"), self.asset("two")]

        def queue(asset):
            try:
                return self.service.queue_generation(asset["id"], {"provider": "external", "estimated_cost": 2})
            except ArtError as error:
                return error.code

        with ThreadPoolExecutor(2) as executor:
            outcomes = list(executor.map(queue, assets))
        self.assertEqual(sum(isinstance(outcome, dict) for outcome in outcomes), 1)
        self.assertIn("budget_exceeded", outcomes)
        totals = self.service.project_detail(self.project["id"])["project"]
        self.assertEqual(totals["reserved_usd"], 2)

    def test_idempotency_is_atomic_and_rejects_changed_request(self):
        asset = self.asset()
        request = {"provider": "procedural", "idempotency_key": "same-request"}
        with ThreadPoolExecutor(6) as executor:
            attempts = list(executor.map(lambda _: self.service.queue_generation(asset["id"], request), range(6)))
        self.assertEqual(len({a["id"] for a in attempts}), 1)
        with self.assertRaises(ArtError) as error:
            self.service.queue_generation(asset["id"], {**request, "actor": "different"})
        self.assertEqual(error.exception.code, "idempotency_conflict")

    def test_expired_execution_is_uncertain_and_never_replayed(self):
        asset = self.asset()
        attempt = self.service.queue_generation(asset["id"], {"provider": "external", "estimated_cost": 2})
        with self.service.store.transaction() as db:
            db.execute("UPDATE attempts SET state='running',lease_owner='crashed',lease_until=? WHERE id=?",
                       (time.time() - 10, attempt["id"]))
        self.assertEqual(self.service.recover_expired(), 1)
        with patch("gameart.providers.get_provider") as provider:
            self.service.run_attempt(attempt["id"])
            self.service.worker_once()
            provider.assert_not_called()
        with self.assertRaises(ArtError) as error:
            self.service.queue_generation(asset["id"], {"provider": "procedural"})
        self.assertEqual(error.exception.code, "active_attempt")
        self.assertEqual(self.service.project_detail(self.project["id"])["project"]["reserved_usd"], 2)
        self.service.resolve_attempt(attempt["id"], {"note": "Checked provider: request did not run", "actual_cost": 0})
        self.assertEqual(self.service.project_detail(self.project["id"])["project"]["spent_usd"], 0)

    def test_pending_canonical_change_blocks_execution_before_provider(self):
        canonical = self.asset("canonical")
        attempt = self.service.queue_generation(canonical["id"], {"provider": "procedural", "actor": "maker"})
        self.service.run_attempt(attempt["id"])
        self.service.review(attempt["id"], {"decision": "approve", "actor": "reviewer", "actor_type": "agent",
                                           "note": "Inspected canonical in this test"})
        dependent = self.asset("variant", canonical_id=canonical["id"])
        pending = self.service.queue_generation(dependent["id"], {"provider": "external", "estimated_cost": 2})
        self.service.review(attempt["id"], {"decision": "revise", "actor": "reviewer", "actor_type": "agent",
                                           "note": "Canonical requires a new silhouette"})
        with patch("gameart.providers.get_provider") as provider:
            result = self.service.run_attempt(pending["id"])
            provider.assert_not_called()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["actual_cost"], 0)

    def test_secret_options_and_paid_zero_estimate_are_rejected(self):
        asset = self.asset()
        for options in ({"api_key": "not-a-real-key"}, {"nested": {"authorization": "fake"}}):
            with self.assertRaises(ArtError) as error:
                self.service.queue_generation(asset["id"], {"provider": "external", "options": options})
            self.assertEqual(error.exception.code, "secret_in_options")
        with self.assertRaises(ArtError) as error:
            self.service.queue_generation(asset["id"], {"provider": "openai", "estimated_cost": 0})
        self.assertEqual(error.exception.code, "cost_required")

    def test_cannot_lower_budget_below_reservation(self):
        asset = self.asset()
        self.service.queue_generation(asset["id"], {"provider": "external", "estimated_cost": 2})
        with self.assertRaises(ArtError):
            self.service.update_project(self.project["id"], {"name": "lower", "budget_usd": 1})
        updated = self.service.update_project(self.project["id"], {"name": "higher", "budget_usd": 5})
        self.assertEqual(updated["budget_usd"], 5)

    def test_feedback_does_not_mutate_frozen_style(self):
        asset = self.asset()
        attempt = self.service.queue_generation(asset["id"], {"provider": "procedural", "actor": "maker"})
        self.service.run_attempt(attempt["id"])
        original = self.service.store.required("styles", self.style["id"])
        self.service.review(attempt["id"], {"decision": "revise", "actor": "reviewer",
            "actor_type": "agent", "note": "Make this potion warmer; this is asset feedback, not a new global rule"})
        self.assertEqual(self.service.store.required("styles", self.style["id"]), original)
        self.assertEqual(len(self.service.project_detail(self.project["id"])["styles"]), 1)

    def test_invalid_animation_and_missing_exact_palette_fail_before_planning(self):
        with self.assertRaises(ValidationError):
            self.asset(spec={"width": 128, "height": 128, "animation": {"columns": 3, "rows": 1}})
        with self.assertRaises(ArtError) as error:
            self.asset(spec={"width": 128, "height": 128, "palette_policy": "exact"})
        self.assertEqual(error.exception.code, "palette_required")
        self.assertEqual(self.service.project_detail(self.project["id"])["assets"], [])


if __name__ == "__main__":
    unittest.main()
