import json
from pathlib import Path
import tempfile
import unittest

from gameart.benchmark import benchmark_file, load_trials, summarize_trials


def trial(arm="combined", task="prop", run="replicate-1", **changes):
    value = {"arm": arm, "task_id": task, "model": "recorded-image-model-version", "seed": 42,
             "budget_usd": 5, "run_id": run, "attempts": 1, "accepted": True,
             "technical_pass": True, "engine_pass": True, "cost_usd": 2,
             "review_minutes": 3, "duration_seconds": 20}
    value.update(changes)
    return value


class BenchmarkTests(unittest.TestCase):
    def test_failures_stay_in_denominators_and_first_pass_means_one_attempt(self):
        report = summarize_trials([trial(), trial(task="character", attempts=3, accepted=False, technical_pass=False,
                                                  engine_pass=False, cost_usd=4, review_minutes=5)])
        arm = report["end_to_end"]["arms"]["combined"]
        self.assertEqual(arm["trials"], 2)
        self.assertEqual(arm["first_pass_acceptance_rate"], .5)
        self.assertEqual(arm["acceptance_rate"], .5)
        self.assertEqual(arm["cost_usd"]["per_accepted"], 6)
        self.assertEqual(arm["human_review_minutes"]["per_accepted"], 8)
        self.assertEqual(arm["engine"]["pass_rate_among_checked"], .5)

    def test_unknown_cost_and_effort_do_not_become_zero_or_complete_estimates(self):
        report = summarize_trials([trial(cost_usd=3), trial(task="character", attempts=2, cost_usd=None,
                                                          review_minutes=None, duration_seconds=None, engine_pass=None)])
        arm = report["end_to_end"]["arms"]["combined"]
        self.assertEqual(arm["first_pass_acceptance_rate"], .5)
        self.assertEqual(arm["cost_usd"]["known_total"], 3)
        self.assertEqual(arm["cost_usd"]["missing_trials"], 1)
        self.assertFalse(arm["cost_usd"]["complete"])
        self.assertIsNone(arm["cost_usd"]["per_accepted"])
        self.assertEqual(arm["cost_usd"]["known_total_per_accepted_lower_bound"], 1.5)
        self.assertEqual(arm["human_review_minutes"]["mean_over_known_trials"], 3)
        self.assertEqual(arm["engine"]["unverified"], 1)
        unknown = summarize_trials([trial(cost_usd=None)])["end_to_end"]["arms"]["combined"]["cost_usd"]
        self.assertIsNone(unknown["known_total"])
        self.assertIsNone(unknown["known_total_per_accepted_lower_bound"])

    def test_no_acceptances_keeps_cost_per_accepted_undefined(self):
        report = summarize_trials([trial(accepted=False, attempts=0, cost_usd=0)])
        arm = report["end_to_end"]["arms"]["combined"]
        self.assertEqual(arm["first_pass_acceptance_rate"], 0)
        self.assertIsNone(arm["cost_usd"]["per_accepted"])
        self.assertEqual(arm["cost_usd"]["known_total"], 0)

    def test_comparable_groups_use_matching_tasks_replicates_seed_and_budget(self):
        data = [trial("combined"), trial("original"),
                trial("combined", "different-task"),
                trial("original", "different-task", seed=43),
                trial("combined", "budget-test", budget_usd=3),
                trial("original", "budget-test", budget_usd=4),
                trial("commercial", model="other-model")]
        report = summarize_trials(data)
        self.assertTrue(report["end_to_end"]["model_confounded"])
        group = report["same_model_comparisons"][0]
        self.assertEqual(group["matched_trial_blocks"], 1)
        self.assertEqual(group["matched_task_ids"], ["prop"])
        self.assertEqual(group["excluded_trials"], 2)
        self.assertEqual(group["arm_names"], ["combined", "original"])
        self.assertEqual(group["arms"]["combined"]["trials"], 1)

    def test_missing_seed_and_unknown_models_are_disclosed(self):
        report = summarize_trials([trial("combined", seed=None), trial("original", seed=None),
                                   trial("unknown-a", model="unknown"), trial("unknown-b", model="unknown")])
        self.assertEqual(len(report["same_model_comparisons"]), 1)
        self.assertFalse(report["same_model_comparisons"][0]["seed_recorded_for_all_matched_blocks"])
        self.assertTrue(report["end_to_end"]["model_confounded"])

    def test_duplicate_and_invalid_values_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate trial"):
            summarize_trials([trial(), trial(model="different-version")])
        for changes in ({"cost_usd": float("nan")}, {"cost_usd": float("inf")}, {"cost_usd": 10 ** 1000}, {"budget_usd": -1},
                        {"attempts": True}, {"attempts": 1.5}, {"accepted": 1}, {"engine_pass": "true"},
                        {"seed": -1}, {"review_minutes": False}, {"duration_seconds": -2},
                        {"model": " "}, {"attempts": 0}, {"blind_preference": "winner"}, {"extra": "field"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                summarize_trials([trial(**changes)])
        with self.assertRaises(ValueError):
            summarize_trials([trial(cost_usd=1e308), trial(task="second", cost_usd=1e308)])

    def test_blind_votes_are_counts_and_contradictory_acceptance_remains_visible(self):
        report = summarize_trials([trial(blind_preference="win"), trial(task="second", blind_preference="tie"),
                                   trial(task="third", accepted=True, technical_pass=False)])
        arm = report["end_to_end"]["arms"]["combined"]
        self.assertEqual(arm["blind_votes"], {"win": 1, "tie": 1, "loss": 0, "missing": 1})
        self.assertEqual(arm["accepted_with_failed_gates"], 1)
        self.assertNotIn("winner", report)

    def test_jsonl_loader_reads_records_and_refuses_duplicate_keys_and_empty_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trials.jsonl"
            path.write_text(json.dumps(trial()) + "\n\n" + json.dumps(trial(task="second", accepted=False)) + "\n")
            self.assertEqual(len(load_trials(path)), 2)
            self.assertEqual(benchmark_file(path)["total_trials"], 2)
            path.write_text('{"arm":"a","arm":"b"}\n')
            with self.assertRaisesRegex(ValueError, "Duplicate JSON field"):
                load_trials(path)
            path.write_text("\n")
            with self.assertRaisesRegex(ValueError, "no trials"):
                load_trials(path)


if __name__ == "__main__":
    unittest.main()
