"""Summarize recorded trials without inventing missing costs or a winning tool."""

from collections import defaultdict
import json
import math
from pathlib import Path


_REQUIRED = {"arm", "task_id", "model", "budget_usd", "run_id", "attempts", "accepted", "technical_pass", "engine_pass"}
_OPTIONAL = {"seed", "cost_usd", "review_minutes", "duration_seconds", "blind_preference"}
_UNKNOWN_MODELS = {"unknown", "unspecified", "n/a"}


def _number(value, name, nullable=False):
    if value is None and nullable:
        return None
    try:
        valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{name} must be a finite nonnegative number" + (" or null" if nullable else ""))
    return value


def _validated(trials):
    output, seen = [], set()
    for index, value in enumerate(trials, 1):
        if not isinstance(value, dict):
            raise ValueError(f"Trial {index} must be a JSON object")
        missing, extra = _REQUIRED - value.keys(), value.keys() - _REQUIRED - _OPTIONAL
        if missing or extra:
            raise ValueError(f"Trial {index}: missing fields {sorted(missing)}; unknown fields {sorted(extra)}")
        trial = dict(value)
        for name in ("arm", "task_id", "model", "run_id"):
            if not isinstance(trial[name], str) or not trial[name].strip() or len(trial[name]) > 200:
                raise ValueError(f"Trial {index}: {name} must be a nonempty string of at most 200 characters")
            trial[name] = trial[name].strip()
        key = (trial["arm"], trial["task_id"], trial["run_id"])
        if key in seen:
            raise ValueError(f"Duplicate trial (arm, task_id, run_id): {key}")
        seen.add(key)
        for name in ("accepted", "technical_pass"):
            if not isinstance(trial[name], bool):
                raise ValueError(f"Trial {index}: {name} must be boolean")
        if trial["engine_pass"] is not None and not isinstance(trial["engine_pass"], bool):
            raise ValueError(f"Trial {index}: engine_pass must be boolean or null")
        attempts = trial["attempts"]
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise ValueError(f"Trial {index}: attempts must be a nonnegative integer")
        if trial["accepted"] and not attempts:
            raise ValueError(f"Trial {index}: an accepted output must have at least one attempt")
        trial["budget_usd"] = _number(trial["budget_usd"], "budget_usd")
        for name in ("cost_usd", "review_minutes", "duration_seconds"):
            trial[name] = _number(trial.get(name), name, nullable=True)
        seed = trial.get("seed")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
            raise ValueError(f"Trial {index}: seed must be a nonnegative integer or null")
        trial["seed"] = seed
        preference = trial.get("blind_preference")
        if preference is not None and preference not in ("win", "tie", "loss"):
            raise ValueError(f"Trial {index}: blind_preference must be win, tie, loss or null")
        trial["blind_preference"] = preference
        output.append(trial)
    return output


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def load_trials(path: str | Path) -> list[dict]:
    """Read strict UTF-8 JSONL. Blank lines are ignored; failed trials are retained."""
    trials = []
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            if len(line) > 1_000_000:
                raise ValueError(f"Line {line_number} is too large")
            try:
                trial = json.loads(line, object_pairs_hook=_unique_object)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Line {line_number}: {exc}") from exc
            trials.append(trial)
    if not trials:
        raise ValueError("Benchmark file contains no trials")
    return _validated(trials)


def _sum(values):
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError("Aggregated numbers exceed the finite numeric range") from exc
    if not math.isfinite(total):
        raise ValueError("Aggregated numbers exceed the finite numeric range")
    return total


def _measurement(trials, key, accepted):
    known = [t[key] for t in trials if t[key] is not None]
    missing = len(trials) - len(known)
    total = _sum(known) if known else None
    complete = bool(trials) and missing == 0
    return {"known_trials": len(known), "missing_trials": missing, "complete": complete,
            "known_total": total, "mean_over_known_trials": total / len(known) if known else None,
            "per_accepted": total / accepted if complete and accepted else None,
            "known_total_per_accepted_lower_bound": total / accepted if missing and accepted and total is not None else None}


def _metrics(trials):
    count = len(trials)
    accepted = sum(t["accepted"] for t in trials)
    first = sum(t["accepted"] and t["attempts"] == 1 for t in trials)
    technical = sum(t["technical_pass"] for t in trials)
    checked = [t for t in trials if t["engine_pass"] is not None]
    engine = sum(t["engine_pass"] for t in checked)
    votes = {vote: sum(t["blind_preference"] == vote for t in trials) for vote in ("win", "tie", "loss")}
    return {"trials": count, "task_ids": sorted({t["task_id"] for t in trials}),
            "models": sorted({t["model"] for t in trials}), "accepted": accepted, "failed": count - accepted,
            "acceptance_rate": accepted / count if count else None,
            "first_pass_accepted": first, "first_pass_acceptance_rate": first / count if count else None,
            "attempts": sum(t["attempts"] for t in trials),
            "technical_passed": technical, "technical_pass_rate": technical / count if count else None,
            "engine": {"passed": engine, "checked": len(checked), "unverified": count - len(checked),
                       "pass_rate_among_checked": engine / len(checked) if checked else None},
            "accepted_with_failed_gates": sum(t["accepted"] and (not t["technical_pass"] or t["engine_pass"] is False) for t in trials),
            "cost_usd": _measurement(trials, "cost_usd", accepted),
            "human_review_minutes": _measurement(trials, "review_minutes", accepted),
            "duration_seconds": _measurement(trials, "duration_seconds", accepted),
            "blind_votes": {**votes, "missing": count - sum(votes.values())}}


def summarize_trials(trials: list[dict]) -> dict:
    trials = _validated(trials)
    if not trials:
        raise ValueError("No trials to summarize")
    arms, controlled = defaultdict(list), defaultdict(lambda: defaultdict(dict))
    for trial in trials:
        arms[trial["arm"]].append(trial)
        if trial["model"].casefold() not in _UNKNOWN_MODELS:
            group = (trial["model"], trial["budget_usd"])
            block = (trial["task_id"], trial["run_id"], trial["seed"])
            controlled[group][trial["arm"]][block] = trial
    comparisons = []
    for (model, budget), group in sorted(controlled.items()):
        if len(group) < 2:
            continue
        common = set.intersection(*(set(blocks) for blocks in group.values()))
        comparisons.append({"model": model, "budget_usd": budget, "arm_names": sorted(group),
                            "matched_trial_blocks": len(common),
                            "matched_task_ids": sorted({block[0] for block in common}),
                            "seed_recorded_for_all_matched_blocks": bool(common) and all(block[2] is not None for block in common),
                            "excluded_trials": sum(len(blocks) - len(common) for blocks in group.values()),
                            "arms": {arm: _metrics([trial for key, trial in group[arm].items() if key in common]) for arm in sorted(group)}})
    models = sorted({t["model"] for t in trials})
    return {"schema_version": 1, "total_trials": len(trials),
            "end_to_end": {"model_confounded": len(models) > 1 or any(m.casefold() in _UNKNOWN_MODELS for m in models),
                           "declared_budgets_usd": sorted({t["budget_usd"] for t in trials}),
                           "arms": {arm: _metrics(arms[arm]) for arm in sorted(arms)}},
            "same_model_comparisons": comparisons,
            "interpretation": [
                "All attempted and failed tasks remain in acceptance denominators; first pass means accepted with attempts == 1.",
                "Missing measurements remain null. Per-accepted totals include costs and effort of failed tasks; partial totals are labeled lower bounds.",
                "Same-model blocks match declared model, budget, task_id, run_id and seed; shared briefs, true model versions and reviewer independence still require external protocol evidence.",
                "End-to-end totals describe the supplied trial mix, not an isolated workflow effect. Duration sums are task-seconds, not parallel wall-clock time.",
                "Blind votes are raw recorded task judgments with no authenticated reviewer or opponent information; no winner or statistical significance is inferred."]}


def benchmark_file(path: str | Path) -> dict:
    return summarize_trials(load_trials(path))
