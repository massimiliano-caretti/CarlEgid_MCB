"""
Propose -> A/B -> keep only if better (LAB-1). A candidate change lives behind a switch (a settings key); the same
cases run with it OFF and ON, on the same model with the same seeds, and each case's two results are compared with
SG-4's compare (OFF is "before", ON is "after"; the answer by the Arena judge only where code cannot decide and a
judge is given). The verdict:

  reject        some case is worse on ANY quality dimension (quality is never traded), or an UNSEEN case that ran OFF
                has no result ON (EV-9: a held-out case lost)
  inconclusive  nothing worse, but a case did not run on one arm (an error, a missing tool), the run is incomplete,
                or its pre-registration (preregistration.py) or its cases changed while it ran: then always
  keep          nothing worse, no unseen case lost, and at least one case better
  no_gain       every case the same: the change brings nothing measurable (not kept)

Task cases (LAB-1b, task_cases.py): a coding problem graded by its hidden tests runs task_cases.RUNS = 3 seeded times
per arm (seeds seed, seed + 1, seed + 2, the same on both arms) through the task runner the script gives (scripts/
eval/lab_tasks.py run_task); the arm that passes FEWER of the 3 is worse on the case's quality dimension
"hidden_tests", more is better, the same count is the same. Their seconds are cost, apart.

Sets (EV-9, case_sets.py): the verdict counts the cases per set (development / regression / unseen); an unseen case's
row keeps its id, set and verdicts, never its errors.

Cost (first token, total time, tokens) is reported apart and never changes the decision. Tooling only: nothing here
changes code or settings by itself; the verdict file (<data>/lab/<user>/ab/<id>.json) is for the person who decides.
"""

from __future__ import annotations

import json
from dataclasses import is_dataclass
from typing import Any, Awaitable, Callable

from engine.agents.lab import case_sets, gate, task_cases
from engine.agents.lab import preregistration as prereg
from engine.agents.lab import scripted as sc
from engine.agents.replay.compare import (BETTER, COST, QUALITY, SAME, TIME_TOLERANCE, WORSE, compare, needs_judge,
                                         overall)
from engine.agents.replay.permission_policy import SAME_AS_ORIGINAL
from engine.agents.replay.replay_run import FAILED, ReplayOptions, finish, prepare
from engine.agents.replay.turn_source import ReplaySource
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolJobs

VERDICT_FORMAT = 1
KEEP, REJECT, NO_GAIN, INCONCLUSIVE = "keep", "reject", "no_gain", "inconclusive"
DEFAULT_SEED = 42
Judge = Callable[[str | None, str, str, str], Awaitable[dict | None]]
TaskRun = Callable[[Any, Any, dict, int], Awaitable[dict]]     # (services, runner, case, seed) -> {passed, seconds..}
HIDDEN_TESTS = "hidden_tests"                                  # a task case's quality dimension


# --------------------------------------------------------------------------- #
# The switch
# --------------------------------------------------------------------------- #

def parse_value(text: str) -> Any:
    """A switch value as typed on the command line: JSON when it parses (true, 3, "x", [..]), else the text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def set_dotted(target: Any, key: str, value: Any) -> None:
    """Sets "section.name" (any depth) in a raw configuration dict or in the typed settings; KeyError when the key
    does not exist there (a switch is an existing setting, never a new one)."""
    *path, last = key.split(".")
    for part in path:
        target = target[part] if isinstance(target, dict) else getattr(target, part)
    if isinstance(target, dict):
        if last not in target:
            raise KeyError(key)
        target[last] = value
    elif is_dataclass(target) and hasattr(target, last):
        setattr(target, last, value)
    else:
        raise KeyError(key)


# --------------------------------------------------------------------------- #
# One arm: every case once
# --------------------------------------------------------------------------- #

def seeded(case: dict[str, Any], seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """The case's source with a fixed seed (its own when it has one): both arms sample the same way."""
    source = dict(case.get("source") or {})
    source["options"] = {"seed": seed, **(source.get("options") or {})}
    return source


async def run_task_case(services: ToolJobs, runner: Any, case: dict, task_run: TaskRun | None, seed: int,
                        runs: int = task_cases.RUNS) -> dict[str, Any]:
    """A task case run `runs` seeded times: its "after" holds the passes of the runs (module docstring)."""
    if task_run is None:
        return {"status": FAILED, "errors": ["no task runner"], "after": None, "seconds": 0}
    results = [await task_run(services, runner, case, seed + index) for index in range(runs)]
    passed = [bool(r.get("passed")) for r in results]
    return {"status": "done", "after": {"task": True, "passes": sum(passed), "runs": runs, "passed": passed},
            "seconds": round(sum(float(r.get("seconds") or 0) for r in results), 2),
            "errors": [r["error"] for r in results if r.get("error")][:3],
            "records": [r["record"] for r in results if r.get("record")]}     # the runs' records (lab_files runs)


async def run_arm(services: ToolJobs, runner: Any, cases: list[dict], user_id: str | None = None,
                  seed: int = DEFAULT_SEED, task_run: TaskRun | None = None) -> dict[str, dict[str, Any]]:
    """{case id: {"status", "after", "seconds", "errors", "request", "model", "set", "case_fingerprint"}} of every case
    run on this engine (scripted cases on the scripted model, pinned SG-4 cases on their model, seeded, the
    original's permissions; task cases RUNS seeded times through task_run)."""
    out = {}
    for case in cases:
        mark = {"set": case_sets.set_of(case), "case_fingerprint": prereg.case_fingerprint(case)}
        if case.get("kind") == task_cases.KIND_TASK:
            out[case["id"]] = {**await run_task_case(services, runner, case, task_run, seed),
                               "request": (case.get("source") or {}).get("request"), "model": None, **mark}
            continue
        if case.get("kind") == sc.KIND_SCRIPTED:
            if gate.missing_tools(services, case):
                out[case["id"]] = {"status": FAILED, "errors": ["tool missing"], "after": None, "seconds": 0, **mark}
                continue
            record, _ = await gate.run_scripted(services, runner, case, case.get("baseline") or {}, user_id)
        else:
            source = ReplaySource.from_dict(seeded(case, seed))
            options = ReplayOptions(policy=SAME_AS_ORIGINAL, allow_irreversible=False, judge=False)
            try:
                record, request = prepare(services, runner, source, case.get("baseline") or {}, options,
                                          user_id=user_id, case_id=case["id"])
            except Exception as exc:                  # a case that cannot start: this arm has no result for it
                out[case["id"]] = {"status": FAILED, "errors": [str(exc)[:300]], "after": None, "seconds": 0, **mark}
                continue
            record = await finish(services, runner, record, request, source, options, None)
        out[case["id"]] = {"status": record.get("status"), "after": record.get("after"), "seconds": record.get("seconds"),
                           "errors": record.get("errors") or [], "request": (case.get("source") or {}).get("request"),
                           "model": (case.get("source") or {}).get("model"), **mark}
    return out


# --------------------------------------------------------------------------- #
# The comparison and the verdict
# --------------------------------------------------------------------------- #

async def compare_arms(off: dict[str, dict], on: dict[str, dict], judge: Judge | None = None,
                       planned: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """One row per case (the planned ones, {id: set}, else the OFF arm's): its quality and cost verdicts ON against
    OFF, the dimensions worse and better, its set and which arm ran it; an unseen case's errors left out."""
    rows = []
    for case_id in planned if planned is not None else off:
        first = off.get(case_id) or {"status": FAILED, "after": None, "errors": ["not run"]}
        second = on.get(case_id) or {"status": FAILED, "after": None, "errors": ["not run"]}
        case_set = (planned or {}).get(case_id) or first.get("set") or second.get("set")
        row = {"case_id": case_id, "set": case_set if case_set in case_sets.SETS else case_sets.DEFAULT,
               "seconds_off": first.get("seconds"), "seconds_on": second.get("seconds"),
               "ran_off": first.get("after") is not None, "ran_on": second.get("after") is not None,
               "tried_on": case_id in on}
        if first.get("after") is None or second.get("after") is None:
            error = "; ".join([*(first.get("errors") or []), *(second.get("errors") or [])])[:300]
            rows.append(case_sets.redacted({**row, "verdict": None, "cost": None, "worse": [], "better": [],
                                            "error": error}))
            continue
        if first["after"].get("task") and second["after"].get("task"):
            rows.append({**row, **task_row(first["after"], second["after"], first.get("seconds"),
                                           second.get("seconds"))})
            continue
        judged = None
        if judge is not None and needs_judge(first["after"], second["after"]):
            judged = await judge(first.get("model"), first.get("request") or "", first["after"]["answer"],
                                 second["after"]["answer"])
        result = compare(first["after"], second["after"], judged)
        dims = result["dimensions"]
        rows.append({**row, "verdict": result["verdict"], "cost": result["cost"], "error": "",
                     "worse": [d["dimension"] for d in dims if d["dimension"] in QUALITY and d["verdict"] == WORSE],
                     "better": [d["dimension"] for d in dims if d["dimension"] in QUALITY and d["verdict"] == BETTER],
                     "cost_dimensions": {d["dimension"]: d["verdict"] for d in dims if d["dimension"] in COST}})
    return rows


def task_row(off: dict, on: dict, seconds_off: Any, seconds_on: Any) -> dict[str, Any]:
    """A task case's verdict: ON worse when it passed fewer of its seeded runs, better when more; cost by time."""
    passes_off, passes_on = int(off.get("passes") or 0), int(on.get("passes") or 0)
    verdict = WORSE if passes_on < passes_off else BETTER if passes_on > passes_off else SAME
    time_off, time_on = float(seconds_off or 0), float(seconds_on or 0)
    cost = (BETTER if time_on < time_off * (1 - TIME_TOLERANCE) else WORSE if time_on > time_off * (1 + TIME_TOLERANCE)
            else SAME)
    return {"verdict": verdict, "cost": cost, "error": "", "passes": {"off": passes_off, "on": passes_on,
                                                                       "runs": int(on.get("runs") or 0)},
            "worse": [HIDDEN_TESTS] if verdict == WORSE else [], "better": [HIDDEN_TESTS] if verdict == BETTER else [],
            "cost_dimensions": {"seconds": cost}}


def _by_set(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    found = {name: {"cases": 0, "worse": 0, "better": 0, "not_run": 0} for name in case_sets.SETS}
    for row in rows:
        counts = found[case_sets.set_of(row)]
        counts["cases"] += 1
        counts["worse"] += bool(row.get("worse"))
        counts["better"] += bool(row.get("better") and not row.get("worse"))
        counts["not_run"] += row.get("verdict") is None
    return found


def decide(rows: list[dict[str, Any]], problems: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """The decision of an A/B (module docstring) with the cases behind it, per set, and the cost apart. problems:
    preregistration.check's (a changed plan or cases: inconclusive whatever the cases say; incomplete: as a case not
    run)."""
    worse = [r["case_id"] for r in rows if r.get("worse")]
    better = [r["case_id"] for r in rows if r.get("better") and not r.get("worse")]
    missing = [r["case_id"] for r in rows if r.get("verdict") is None]
    unseen_lost = [r["case_id"] for r in rows if case_sets.is_unseen(r) and r.get("verdict") is None
                   and r.get("ran_off") and r.get("tried_on") and not r.get("ran_on")]
    changed = [p for p in problems if p != prereg.INCOMPLETE]
    decision = (INCONCLUSIVE if changed else REJECT if worse or unseen_lost else
                INCONCLUSIVE if missing or problems else KEEP if better else NO_GAIN)
    costs = [{"dimension": "cost", "verdict": r["cost"]} for r in rows if r.get("cost")]
    seconds = {arm: round(sum(float(r.get(f"seconds_{arm}") or 0) for r in rows), 2) for arm in ("off", "on")}
    return {"decision": decision, "worse_cases": worse, "better_cases": better, "not_run": missing,
            "unseen_lost": unseen_lost, "problems": list(problems), "sets": _by_set(rows),
            "cost": {"verdict": overall(costs, ("cost",)) if costs else None, **{f"seconds_{k}": v for k, v in seconds.items()}}}


def verdict_record(switch: str, off_value: Any, on_value: Any, rows: list[dict], *, started_at: str, seed: int,
                   live: bool, model: str | None = None, verdict_id: str | None = None,
                   plan: dict[str, Any] | None = None, problems: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """The verdict file's content (docs/LAB.md); verdict_id: its pre-registration's (plan), written before the run."""
    return {"format": VERDICT_FORMAT, "id": verdict_id or new_id(), "switch": switch, "off": off_value, "on": on_value,
            "live": live, "model": model, "seed": seed, "started_at": started_at, "finished_at": utc_now_iso(),
            "plan": {"id": plan.get("id"), "fingerprint": plan.get("fingerprint")} if plan else None,
            **decide(rows, problems), "cases": rows}
