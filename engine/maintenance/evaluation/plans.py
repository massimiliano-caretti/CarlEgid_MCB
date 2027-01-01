"""
Pre-registered experiment plans (TODO.md LAUNCH PLAN rule R1, L0.1): an experiment runs only with its plan, written
and committed BEFORE the run, in eval/plans/<id>.yaml. A changed number after the data were seen is a NEW plan (a new
id and fixed_at), never an edit: plan_digest() is stored with every result (ledger.py), so an edited plan no longer
matches the results recorded under it.

A plan (every key required unless marked optional):
    id            == the file name without .yaml
    item          the launch plan item it serves (L1.3, L3.4...)
    fixed_at      ISO time it was written
    hypothesis    one sentence, falsifiable
    metrics       [{name, direction: higher | lower}]
    conditions    the conditions compared (names), and baseline: one of them
    sample        {n: int, rationale: how n was chosen (power analysis, pilot)}
    analysis      {test: paired | mcnemar | factorial | agreement | descriptive, confidence,
                  correction: holm | bonferroni | none}
    thresholds    {name: number} the acceptance criteria
    sets          {test: the evaluation set, tuning: the set used to tune, or "none"} (disjoint: rule R3)
    frozen        optional {models: [...], other pins}
    design        optional, only with analysis.test factorial: several settings in one run, read and checked by the
                  harness that runs it (scripts/bench/coding_vs_openhands_design.py)
    stopping      optional, a sequential stopping rule (PC-1): {rule: interval_excludes_zero, looks: [sizes],
                  confidence_per_look}. Each comparison is analysed at each look (a planned sample size, the last
                  one = sample.n) and stops as soon as its interval of the difference excludes 0; each look's
                  interval is taken at 1 - (1 - confidence) / looks (Bonferroni over the looks), so stopping early
                  does not raise the plan's error rate. A run stopped by its rule holds its whole sample.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PLANS = ROOT / "eval" / "plans"
REQUIRED = ("id", "item", "fixed_at", "hypothesis", "metrics", "conditions", "baseline", "sample", "analysis",
            "thresholds", "sets")
TESTS = ("paired", "mcnemar", "factorial", "agreement", "descriptive")
CORRECTIONS = ("holm", "bonferroni", "none")
STOP_RULES = ("interval_excludes_zero",)


class PlanError(ValueError):
    pass


def problems(plan: Any, name: str = "") -> list[str]:
    """What is wrong with a plan ([] = valid)."""
    if not isinstance(plan, dict):
        return ["a plan is a mapping"]
    found = [f"missing {key}" for key in REQUIRED if key not in plan]
    if found:
        return found
    if name and plan["id"] != name:
        found.append(f"id {plan['id']!r} differs from the file name {name!r}")
    if not isinstance(plan["metrics"], list) or not plan["metrics"] or not all(
            isinstance(item, dict) and item.get("name") and item.get("direction") in ("higher", "lower")
            for item in plan["metrics"]):
        found.append("metrics: a list of {name, direction: higher | lower}")
    if not isinstance(plan["conditions"], list) or len(plan["conditions"]) < 1:
        found.append("conditions: a non-empty list")
    elif plan["baseline"] not in plan["conditions"]:
        found.append("baseline: one of the conditions")
    sample = plan["sample"]
    if not isinstance(sample, dict) or not isinstance(sample.get("n"), int) or sample["n"] < 1 or \
            not str(sample.get("rationale") or "").strip():
        found.append("sample: {n: a positive integer, rationale: how it was chosen}")
    analysis = plan["analysis"]
    if not isinstance(analysis, dict) or analysis.get("test") not in TESTS or \
            analysis.get("correction", "holm") not in CORRECTIONS or \
            not 0.5 < float(analysis.get("confidence") or 0) < 1:
        found.append(f"analysis: test in {TESTS}, confidence in (0.5, 1), correction in {CORRECTIONS}")
    if not isinstance(plan["thresholds"], dict) or not plan["thresholds"] or not all(
            isinstance(value, (int, float)) for value in plan["thresholds"].values()):
        found.append("thresholds: a non-empty mapping of numbers")
    sets = plan["sets"]
    if not isinstance(sets, dict) or not sets.get("test") or "tuning" not in sets:
        found.append("sets: {test, tuning} (tuning may be 'none')")
    elif sets["tuning"] not in (None, "none") and sets["tuning"] == sets["test"]:
        found.append("sets: the tuning set is the test set (rule R3)")
    if "stopping" in plan and not found:
        found += stopping_problems(plan)
    return found


def stopping_problems(plan: dict) -> list[str]:
    """What is wrong with a plan's sequential stopping rule ([] = valid)."""
    rule = plan.get("stopping")
    looks = rule.get("looks") if isinstance(rule, dict) else None
    if not isinstance(rule, dict) or rule.get("rule") not in STOP_RULES or not isinstance(looks, list) or not looks \
            or not all(isinstance(size, int) and size > 0 for size in looks) or looks != sorted(set(looks)):
        return [f"stopping: {{rule: one of {STOP_RULES}, looks: increasing positive integers}}"]
    if looks[-1] != plan["sample"]["n"]:
        return ["stopping: the last look is the whole sample (sample.n)"]
    if float(rule.get("confidence_per_look") or 0) < look_confidence(plan) - 1e-9:
        return [f"stopping: confidence_per_look at least {look_confidence(plan):.4f} (Bonferroni over the looks)"]
    return []


def look_confidence(plan: dict) -> float:
    """The confidence of each look's interval: the plan's own, split over its looks (no stopping rule: unchanged)."""
    looks = (plan.get("stopping") or {}).get("looks") or [1]
    return 1 - (1 - float(plan["analysis"]["confidence"])) / len(looks)


def excludes_zero(interval) -> bool:
    """The stopping rule's test: the interval of a difference lies wholly above or wholly below 0."""
    low, high = interval
    return low > 0 or high < 0


def load(plan_id: str, folder: Path = PLANS) -> dict:
    """The plan, validated; PlanError when it is missing or invalid (the experiment does not run)."""
    import yaml

    path = folder / f"{plan_id}.yaml"
    if not path.is_file():
        raise PlanError(f"no pre-registered plan {path}: write and commit it before the run (rule R1)")
    plan = yaml.safe_load(path.read_text(encoding="utf-8"))
    found = problems(plan, plan_id)
    if found:
        raise PlanError(f"plan {plan_id}: " + "; ".join(found))
    return plan


def digest(plan: dict) -> str:
    """A short fingerprint of the plan's content (stored with every result: an edited plan no longer matches)."""
    return hashlib.sha256(json.dumps(plan, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def all_problems(folder: Path = PLANS) -> dict[str, list[str]]:
    """Every plan file's problems (CI: must be empty)."""
    import yaml

    found: dict[str, list[str]] = {}
    for path in sorted(folder.glob("*.yaml")):
        try:
            plan = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            found[path.name] = [f"not YAML: {exc}"]
            continue
        issues = problems(plan, path.stem)
        if issues:
            found[path.name] = issues
    return found
