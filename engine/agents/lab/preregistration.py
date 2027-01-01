"""
The pre-registration of an A/B (EV-9, EV26-23): what the run measures, when it stops and how its two arms are compared
are written down BEFORE the first arm starts, next to the verdict (<data>/lab/<user>/ab/plans/<id>.json, the verdict's
id), and checked AFTER the run. A run whose plan changed while it ran, whose cases changed (one added, removed or
edited: a new baseline is a new criterion), or that did not run on both arms ("incomplete") is "inconclusive".

  {"format": 1, "id", "written_at", "switch", "off", "on", "live", "seed", "case_kind",
   "cases": [{"id", "set", "fingerprint"}],   the planned cases: ids, sets and a hash of each case (never its content:
                                              an unseen case stays unseen)
   "metric", "stop_rule", "criteria", "criteria_version",
   "fingerprint"}                             sha256 of everything above but written_at: a changed file is seen

Pure functions; the files are LabFiles' (lab_files.py), the run is scripts/eval/lab_ab.py's.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from engine.agents.lab import case_sets
from engine.core.ids import utc_now_iso

PLAN_FORMAT = 1
CRITERIA_VERSION = 1
METRIC = ("per case, the SG-4 comparison of the ON arm against the OFF arm on every quality dimension (a task case: "
          "its hidden tests passed in 3 seeded runs, fewer is worse); cost apart")
STOP_RULE = ("every planned case once per arm (a task case 3 seeded times), then stop; an arm that fails or times out "
             "leaves the run incomplete")
CRITERIA = {
    "reject": "a case worse on any quality dimension, or an unseen case that ran OFF and has no result ON",
    "inconclusive": "nothing worse, but a planned case did not run on one arm, or the plan or the cases changed",
    "keep": "nothing worse, no unseen case lost, and at least one case better",
    "no_gain": "every case the same",
}
# Why a run is inconclusive (the verdict's "problems"; the page names them)
PLAN_MISSING, PLAN_CHANGED, CASES_CHANGED, INCOMPLETE = "plan_missing", "plan_changed", "cases_changed", "incomplete"
VOLATILE = ("written_at", "fingerprint")


def case_fingerprint(case: dict[str, Any]) -> str:
    """A short hash of a case as it runs (its source, script, expectation, set and baseline; not where it was loaded
    from): an edited case or a re-recorded baseline gives another one."""
    kept = {k: v for k, v in case.items() if k not in ("origin", "file", "kind")}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def fingerprint(plan: dict[str, Any]) -> str:
    kept = {k: v for k, v in plan.items() if k not in VOLATILE}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def plan(plan_id: str, switch: str, off: Any, on: Any, cases: list[dict[str, Any]], *, seed: int, live: bool,
         case_kind: str) -> dict[str, Any]:
    """The pre-registration of an A/B about to start (module docstring)."""
    made = {"format": PLAN_FORMAT, "id": plan_id, "written_at": utc_now_iso(), "switch": switch, "off": off, "on": on,
            "live": live, "seed": seed, "case_kind": case_kind,
            "cases": [{"id": c["id"], "set": case_sets.set_of(c), "fingerprint": case_fingerprint(c)} for c in cases],
            "metric": METRIC, "stop_rule": STOP_RULE, "criteria": dict(CRITERIA), "criteria_version": CRITERIA_VERSION}
    return {**made, "fingerprint": fingerprint(made)}


def planned_sets(written: dict[str, Any]) -> dict[str, str]:
    """case id -> its set, as planned."""
    return {c["id"]: c.get("set") or case_sets.DEFAULT for c in written.get("cases") or []}


def check(written: dict[str, Any], on_disk: dict[str, Any] | None, off: dict[str, dict], on: dict[str, dict],
          incomplete: bool = False) -> list[str]:
    """The reasons the run cannot be decided ([] = it ran as planned): the plan written before the run against the
    file after it, the cases each arm ran (and their fingerprints) against the planned ones."""
    problems = []
    if on_disk is None:
        problems.append(PLAN_MISSING)
    elif (on_disk.get("fingerprint") != written.get("fingerprint") or fingerprint(on_disk) != written.get("fingerprint")
          or on_disk.get("criteria_version") != CRITERIA_VERSION or on_disk.get("criteria") != CRITERIA):
        problems.append(PLAN_CHANGED)
    planned = {c["id"]: c.get("fingerprint") for c in written.get("cases") or []}
    for arm in (off, on):
        ran = {case_id: (row or {}).get("case_fingerprint") for case_id, row in arm.items()}
        extra = set(ran) - set(planned)
        edited = [i for i, f in ran.items() if i in planned and f is not None and f != planned[i]]
        if (extra or edited) and CASES_CHANGED not in problems:
            problems.append(CASES_CHANGED)
    if incomplete and INCOMPLETE not in problems:
        problems.append(INCOMPLETE)
    return problems
