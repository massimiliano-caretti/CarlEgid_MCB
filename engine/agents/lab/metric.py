"""
The lab's headline metric over time (LAB-1): VERIFIED CORRECT SOLUTIONS PER HOUR of the same model on a fixed task
set, and the regressions. Pure functions over SG-4's results (data/replay/<user>/results.jsonl, one line per case per
suite run) and the gate runs; the definitions are SG-4's (engine/agents/replay/suite.py):

  verified           a case passed (its quality verdict meets its expectation) with its answer decided by code or by
                     the judge's agreeing votes; an unverified pass never counts
  verified_per_hour  verified cases / (the cases' wall seconds / 3600), null before a second has run
  regression         a case that passed at its previous run and does not pass now

One point per (run, model): a suite run that replays cases of two models gives two points, so a series never mixes
models. `cases` fingerprints the task set: two points are comparable only with the same fingerprint.
"""

from __future__ import annotations

import hashlib
from typing import Any

from engine.agents.replay import suite

MAX_POINTS = 60


def task_set(case_ids: list[str]) -> str:
    """A short fingerprint of a set of case ids (order aside)."""
    return hashlib.sha256("\n".join(sorted(set(case_ids))).encode("utf-8")).hexdigest()[:10]


def series(results: list[dict[str, Any]], models: dict[str, str | None], limit: int = MAX_POINTS) -> list[dict]:
    """The suite runs as points, oldest first: {run, at, model, cases, task_set, verified, passed, seconds,
    verified_per_hour, regressions}. models: case id -> the case's model (None: the case is gone)."""
    runs: dict[tuple[str, str], list[dict]] = {}
    for line in results:
        run = str(line.get("suite_run") or "")
        if run and line.get("case_id"):
            runs.setdefault((run, models.get(line["case_id"]) or "unknown"), []).append(line)
    points = []
    for (run, model), lines in runs.items():
        summary = suite.report(lines)
        points.append({"run": run, "at": min(str(r.get("started_at") or "") for r in lines), "model": model,
                       "cases": summary["cases"], "task_set": task_set([r["case_id"] for r in lines]),
                       "verified": summary["verified"], "passed": summary["passed"], "seconds": summary["seconds"],
                       "verified_per_hour": summary["verified_per_hour"],
                       "regressions": len(summary["regressions"])})
    points.sort(key=lambda p: p["at"])
    return points[-limit:]


def headline(points: list[dict]) -> dict[str, Any] | None:
    """The latest point and how it compares with the previous one of the same model and task set (delta: null when
    none is comparable)."""
    if not points:
        return None
    last = points[-1]
    earlier = [p for p in points[:-1] if p["model"] == last["model"] and p["task_set"] == last["task_set"]]
    delta = None
    if earlier and earlier[-1]["verified_per_hour"] is not None and last["verified_per_hour"] is not None:
        delta = round(last["verified_per_hour"] - earlier[-1]["verified_per_hour"], 2)
    return {**last, "delta": delta}
