"""
The release gate (LAB-1): the conquered capabilities that can run offline and deterministically, run again on this
version and compared with their baselines BY CODE (SG-4's compare, no model judge); any lost case blocks.

  deterministic   the scripted cases (scripted.py): the real ChatRunner with the scripted model, SG-4's replay path
                  (replay_run.prepare / finish, policy "same as the original": the scripted calls allowed by
                  signature, irreversible actions refused), judged as a suite case (suite.judged_result: passed,
                  verified, regression). A case fails also when the engine asked the model more (or fewer) times
                  than when its baseline was recorded
  skipped         a case whose script calls a tool this install does not register, or that has no baseline yet
                  (listed, never blocking)
  needs_live_run  the pinned SG-4 cases: their result depends on the model; listed with their last suite result,
                  never blocking
  tasks           the task cases (LAB-1b, task_cases.py: real coding problems graded by their hidden tests) listed per
                  set with the pre-registered split's check; they need a model (the A/B, k = 3 runs per arm). Their
                  offline smoke (every untouched repository fails, every reference passes) runs with --task-smoke and
                  then blocks like a lost case; without it the gate stays offline and about as fast as before

Sets (EV-9, case_sets.py): the unseen cases run like the others and a lost one blocks, but the report (and so its
file, the lab's page and the script's printout) keeps only their id, set and outcome, never their title or errors.

The report ("format": 1, docs/LAB.md) is one line of <data_dir>/lab/<user>/gates.jsonl when saved. Exit codes of the
script (scripts/ci/check_lab_gate.py): 0 ok, 1 a lost case, 2 the gate could not run.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from engine.agents.lab import case_sets
from engine.agents.lab import scripted as sc
from engine.agents.replay import suite
from engine.agents.replay.compare import compare
from engine.agents.replay.permission_policy import SAME_AS_ORIGINAL
from engine.agents.replay.records import ReplayFiles
from engine.agents.replay.replay_run import FAILED, ReplayOptions, finish, prepare
from engine.agents.replay.turn_source import ReplaySource
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolJobs

logger = logging.getLogger(__name__)

GATE_FORMAT = 1
SKIP_TOOL, SKIP_BASELINE = "tool_missing", "no_baseline"
VOLATILE = ("conversation_id", "message_id", "answer_id", "timings", "tokens")   # never part of a baseline
OVERRUN_KEY = "script_overrun"
PATH_MARK = "<path>"


# --------------------------------------------------------------------------- #
# One scripted case
# --------------------------------------------------------------------------- #

def normalized(snapshot: dict[str, Any], data_dir: Any) -> dict[str, Any]:
    """The snapshot with every path under the engine's (temporary) data folder in its answer written PATH_MARK: an
    isolated engine's folder and chat ids differ at every run, the rest of the answer must not."""
    pattern = re.compile(re.escape(str(data_dir)) + r"[^\s)\]'\",;]*")
    return {**snapshot, "answer": pattern.sub(PATH_MARK, str(snapshot.get("answer") or ""))}


def baseline_of(after: dict[str, Any], overrun: int, data_dir: Any) -> dict[str, Any]:
    """A run's snapshot as a scripted case's baseline: what depends on the run (ids, times, paths) left out."""
    kept = {k: v for k, v in normalized(after, data_dir).items() if k not in VOLATILE}
    kept["files"] = [{k: f.get(k) for k in ("name", "kind", "size", "exists")} for f in after.get("files") or []]
    kept[OVERRUN_KEY] = overrun
    return kept


async def run_scripted(services: ToolJobs, runner: Any, case: dict, before: dict,
                       user_id: str | None) -> tuple[dict, int]:
    """The case's turn on the scripted model: (the replay record, the model calls past the script)."""
    model = sc.install(services, case["script"])
    source = ReplaySource.from_dict(sc.source_of(case))
    options = ReplayOptions(policy=SAME_AS_ORIGINAL, allow_irreversible=False, judge=False)
    record, request = prepare(services, runner, source, before, options, user_id=user_id, case_id=case["id"])
    return await finish(services, runner, record, request, source, options, None), model.overrun


def missing_tools(services: ToolJobs, case: dict) -> list[str]:
    return [name for name in sc.tool_names(case["script"]) if services.tools.get(name) is None]


async def record_baseline(services: ToolJobs, runner: Any, case: dict, user_id: str | None = None) -> dict[str, Any]:
    """The case run once and its result taken as its baseline (`--record`); raises when the turn failed."""
    record, overrun = await run_scripted(services, runner, case, {}, user_id)
    if record.get("status") == FAILED or not record.get("after"):
        raise RuntimeError("; ".join(record.get("errors") or ["the turn failed"]))
    return baseline_of(record["after"], overrun, services.settings.paths.data_dir)


async def run_case(services: ToolJobs, runner: Any, case: dict, run_id: str, previous: dict | None,
                   user_id: str | None = None) -> dict[str, Any]:
    """The case's result line (suite.judged_result's fields, with kind, title and skipped)."""
    head = {"kind": sc.KIND_SCRIPTED, "title": case.get("title") or case["id"], "origin": case.get("origin", ""),
            "set": case_sets.set_of(case)}
    missing = missing_tools(services, case)
    if missing or not case.get("baseline"):
        return {**head, "case_id": case["id"], "suite_run": run_id, "passed": False, "verified": False,
                "regression": False, "seconds": 0, "skipped": SKIP_TOOL if missing else SKIP_BASELINE,
                "error": ", ".join(missing)}
    started = time.monotonic()
    try:
        record, overrun = await run_scripted(services, runner, case, case["baseline"], user_id)
    except Exception as exc:                          # a case that cannot start is lost, the others still run
        logger.warning("Lab case %s not started: %s", case["id"], exc)
        record, overrun = {"status": FAILED, "errors": [str(exc)[:500]], "created_at": utc_now_iso()}, 0
    record.setdefault("seconds", round(time.monotonic() - started, 3))
    if record.get("after"):                           # compared again with the run's own paths normalized
        record["comparison"] = compare(case["baseline"], normalized(record["after"], services.settings.paths.data_dir))
    result = {**suite.judged_result(case, record, run_id, previous), **head, "skipped": ""}
    expected = int(case["baseline"].get(OVERRUN_KEY) or 0)
    if result["passed"] and overrun != expected:
        result.update(passed=False, verified=False, regression=bool(previous and previous.get("passed")),
                      error=f"the engine asked the model {overrun - expected:+d} times compared with the script")
    worse = [d for d, verdict in (result.get("dimensions") or {}).items() if verdict == "worse"]
    return {**result, "worse_dimensions": worse}


async def run_live(services: ToolJobs, runner: Any, case: dict, run_id: str, previous: dict | None, judge=None,
                   user_id: str | None = None) -> dict[str, Any]:
    """A pinned SG-4 case on its model (an idle or a live run), judged as a suite case; its results.jsonl line."""
    from engine.agents.lab.ab import seeded

    started = time.monotonic()
    options = ReplayOptions(policy=SAME_AS_ORIGINAL, allow_irreversible=False, judge=judge is not None)
    source = ReplaySource.from_dict(seeded(case))
    try:
        record, request = prepare(services, runner, source, case.get("baseline") or {}, options, user_id=user_id,
                                  case_id=case["id"])
        record = await finish(services, runner, record, request, source, options, judge)
    except Exception as exc:                          # a case that cannot start fails, the others still run
        record = {"status": FAILED, "errors": [str(exc)[:500]], "created_at": utc_now_iso(),
                  "seconds": round(time.monotonic() - started, 3)}
    return suite.judged_result(case, record, run_id, previous)


# --------------------------------------------------------------------------- #
# The gate
# --------------------------------------------------------------------------- #

def live_cases(replay_files: ReplayFiles) -> list[dict[str, Any]]:
    """The pinned SG-4 cases (model-dependent: "needs a live run"), with their last suite result."""
    latest = suite.last_results(replay_files)
    rows = []
    for case in suite.cases(replay_files):
        last = latest.get(case["id"]) or {}
        rows.append(case_sets.redacted({
            "case_id": case["id"], "kind": sc.KIND_REPLAY, "title": case.get("title") or "",
            "model": (case.get("source") or {}).get("model"), "last_passed": last.get("passed"),
            "last_verified": last.get("verified"), "last_at": last.get("started_at")}, case_sets.set_of(case)))
    return rows


def previous_results(gates: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The latest gate result of every case (the gates' per_case read in order)."""
    latest: dict[str, dict[str, Any]] = {}
    for gate in gates:
        for row in gate.get("per_case") or []:
            if row.get("case_id") and not row.get("skipped"):
                latest[row["case_id"]] = row
    return latest


async def run(services: ToolJobs, runner: Any, cases: list[dict], previous: dict[str, dict], run_id: str | None = None,
              user_id: str | None = None) -> list[dict[str, Any]]:
    """Every scripted case run and judged, one after the other."""
    run_id = run_id or new_id()
    return [await run_case(services, runner, case, run_id, previous.get(case["id"]), user_id) for case in cases]


def report(results: list[dict], live: list[dict], broken: list[dict], *, run_id: str, started_at: str,
           seconds: float, version: str = "", tasks: dict[str, Any] | None = None) -> dict[str, Any]:
    """The gate's report: ok only when no deterministic case is lost and the task smoke (when run) found nothing
    wrong (module docstring); an unseen case's content left out."""
    results = [case_sets.redacted(r) for r in results]
    ran = [r for r in results if not r.get("skipped")]
    lost = [{"case_id": r["case_id"], "title": r.get("title"), "set": r["set"], "verdict": r.get("verdict"),
             "worse": r.get("worse_dimensions") or [], "regression": bool(r.get("regression")),
             "error": r.get("error") or ""} for r in ran if not r.get("passed")]
    summary = suite.report(ran, {r["case_id"]: r.get("title") or "" for r in ran})
    smoke = (tasks or {}).get("smoke") or {}
    return {"format": GATE_FORMAT, "id": run_id, "started_at": started_at, "finished_at": utc_now_iso(),
            "seconds": round(seconds, 2), "version": version, "lost": lost,
            "ok": not lost and smoke.get("ok", True) and not (tasks or {}).get("split_problems"),
            "deterministic": {k: summary[k] for k in ("cases", "passed", "verified", "failed", "errors", "hours",
                                                       "verified_per_hour")},
            "skipped": [{"case_id": r["case_id"], "title": r.get("title"), "set": r["set"], "reason": r["skipped"],
                         "detail": r.get("error") or ""} for r in results if r.get("skipped")],
            "needs_live_run": live, "broken_files": broken, "sets": case_sets.counts(results),
            "per_case": [{k: r.get(k) for k in ("case_id", "title", "origin", "set", "passed", "verified", "regression",
                                                "verdict", "seconds", "skipped", "error", "worse_dimensions")}
                         for r in results],
            **({"tasks": tasks} if tasks is not None else {})}
