"""
The personal regression suite (SG-4, the ground of LAB-1): past requests the user pinned as "conquered cases", run
again together, with the headline metric "verified correct solutions per hour" (same model, no regressions).

  pin        a turn of the user's own chat becomes a case: its ReplaySource (what to run) and its snapshot (the
             baseline the replays are compared with), so a case still runs and compares after its chat is gone
  run        every case replayed one after the other (replay_run.prepare / finish; the policy "same as the original
             turn" by default: nobody answers dialogs during a suite), each compared with its baseline
  result     PASSED: the comparison's quality verdict meets the case's expectation (not_worse: same or better;
             same; better). VERIFIED: passed with the answer decided (by code, or by the model judge's agreeing
             votes); a passed case whose answer nobody could decide is "unverified" and never counted as a solution.
             REGRESSION: the case passed at its previous run and does not pass now
  metric     verified_per_hour = verified cases / (the cases' wall seconds / 3600); null before any second is run

Sets (EV-9, engine/agents/lab/case_sets.py): a case pinned "unseen" is a held-out case of the lab: its content is
left out of the case lists and the suite run skips it (only the lab's gate and A/B run it).

The files (records.py; formats in docs/REPLAY.md): cases.jsonl (one case per line), results.jsonl (one line per case
run, appended), suite/<run id>.json (a run's progress and report). One suite run at a time per user.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from engine.agents.lab import case_sets
from engine.agents.replay import permission_policy
from engine.agents.replay.compare import BETTER, NOT_COMPARABLE, SAME, WORSE
from engine.agents.replay.records import ReplayFiles, append_line, read_lines, rewrite_lines, user_key
from engine.agents.replay.replay_run import FAILED, ReplayOptions, finish, prepare
from engine.agents.replay.snapshot import snapshot
from engine.agents.replay.turn_source import ReplaySource, find_turn, source_of, turn_store
from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolJobs

logger = logging.getLogger(__name__)

CASE_FORMAT = RESULT_FORMAT = SUITE_FORMAT = 1
NOT_WORSE = "not_worse"
EXPECTATIONS = (NOT_WORSE, SAME, BETTER)
ACCEPTED = {NOT_WORSE: (SAME, BETTER), SAME: (SAME,), BETTER: (BETTER,)}
RUNNING, DONE = "running", "done"
_running: set[str] = set()            # the users with a suite run in progress in this engine


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def pin(services: ToolJobs, conversation_id: str, message_id: str, user_id: str | None, expect: str = NOT_WORSE,
        note: str = "", case_set: str = case_sets.DEFAULT) -> dict[str, Any] | None:
    """The turn holding this message, pinned as a case of a set (a case of the same turn is replaced); None: no such
    turn."""
    if expect not in EXPECTATIONS:
        raise ValueError(f"expect: one of {', '.join(EXPECTATIONS)}")
    if case_set not in case_sets.SETS:
        raise ValueError(f"set: one of {', '.join(case_sets.SETS)}")
    turn = find_turn(services, conversation_id, message_id, user_id, turn_store(services))
    if turn is None:
        return None
    source = source_of(turn)
    case = {"format": CASE_FORMAT, "id": new_id(), "user_id": user_id, "created_at": utc_now_iso(),
            "title": (source.request.strip().splitlines() or [""])[0][:120], "expect": expect,
            "note": str(note or "")[:500], "set": case_set, "source": source.to_dict(), "baseline": snapshot(turn)}
    files = ReplayFiles(services.settings.paths.data_dir, user_id)
    rewrite_lines(files.cases_file, lambda item: (item.get("source") or {}).get("message_id") != source.message_id)
    append_line(files.cases_file, case)
    return case


def cases(files: ReplayFiles) -> list[dict[str, Any]]:
    return [case for case in read_lines(files.cases_file) if case.get("user_id") == files.user_id and case.get("id")]


def unpin(files: ReplayFiles, case_id: str) -> bool:
    return rewrite_lines(files.cases_file, lambda item: item.get("id") != case_id) > 0


def suite_cases(files: ReplayFiles) -> list[dict[str, Any]]:
    """The cases a suite run replays: every case but the unseen ones (only the lab's gate and A/B run those)."""
    return [case for case in cases(files) if not case_sets.is_unseen(case)]


def case_view(case: dict[str, Any]) -> dict[str, Any]:
    """A case as the lists show it (the baseline's answer and the source's history left out; an unseen case's
    content too)."""
    source = case.get("source") or {}
    return case_sets.redacted({
        "id": case["id"], "title": case.get("title") or "", "expect": case.get("expect") or NOT_WORSE,
        "note": case.get("note") or "", "created_at": case.get("created_at"), "model": source.get("model"),
        "conversation_id": source.get("conversation_id"), "message_id": source.get("message_id")}, case_sets.set_of(case))


# --------------------------------------------------------------------------- #
# Results, regressions and the metric
# --------------------------------------------------------------------------- #

def judged_result(case: dict[str, Any], record: dict[str, Any], suite_run: str, previous: dict | None) -> dict:
    """The results.jsonl line of one case run (module docstring: passed, verified, regression)."""
    comparison = record.get("comparison") or {}
    verdict = comparison.get("verdict") if record.get("status") != FAILED else None
    dimensions = {d["dimension"]: d["verdict"] for d in comparison.get("dimensions") or []}
    passed = verdict in ACCEPTED.get(case.get("expect") or NOT_WORSE, ())
    return {"format": RESULT_FORMAT, "suite_run": suite_run, "case_id": case["id"], "started_at": record.get("created_at"),
            "seconds": record.get("seconds") or 0, "passed": passed,
            "verified": passed and dimensions.get("answer") not in (None, NOT_COMPARABLE),
            "regression": bool(previous and previous.get("passed")) and not passed,
            "verdict": verdict, "cost": comparison.get("cost"), "replay_id": record.get("id"),
            "conversation_id": record.get("conversation_id"), "dimensions": dimensions,
            "error": "; ".join(record.get("errors") or [])[:500] if record.get("status") == FAILED else ""}


def report(results: list[dict[str, Any]], titles: dict[str, str] | None = None) -> dict[str, Any]:
    """The report of a suite run's results: counts, regressions, time per case and verified solutions per hour."""
    seconds = sum(float(r.get("seconds") or 0) for r in results)
    verified = sum(1 for r in results if r.get("verified"))
    hours = seconds / 3600
    return {"cases": len(results), "passed": sum(1 for r in results if r.get("passed")), "verified": verified,
            "unverified": sum(1 for r in results if r.get("passed") and not r.get("verified")),
            "failed": sum(1 for r in results if not r.get("passed")),
            "errors": sum(1 for r in results if r.get("error")),
            "regressions": [r["case_id"] for r in results if r.get("regression")],
            "worse": [r["case_id"] for r in results if r.get("verdict") == WORSE],
            "seconds": round(seconds, 1), "hours": round(hours, 4),
            "verified_per_hour": round(verified / hours, 2) if hours > 0 else None,
            "per_case": [{"case_id": r["case_id"], "title": (titles or {}).get(r["case_id"], ""),
                          "seconds": r.get("seconds"), "passed": r.get("passed"), "verified": r.get("verified"),
                          "regression": r.get("regression"), "verdict": r.get("verdict"), "cost": r.get("cost"),
                          "replay_id": r.get("replay_id"), "error": r.get("error") or ""} for r in results]}


def last_results(files: ReplayFiles) -> dict[str, dict[str, Any]]:
    """The latest result of every case (results.jsonl read in order)."""
    latest: dict[str, dict[str, Any]] = {}
    for item in read_lines(files.results_file):
        if item.get("case_id"):
            latest[item["case_id"]] = item
    return latest


# --------------------------------------------------------------------------- #
# A suite run
# --------------------------------------------------------------------------- #

def begin(services: ToolJobs, user_id: str | None, options: ReplayOptions) -> dict[str, Any] | None:
    """The state of a new suite run of the user's cases; None while one is already running in this engine."""
    key = user_key(user_id)
    if key in _running:
        return None
    files = ReplayFiles(services.settings.paths.data_dir, user_id)
    state = {"format": SUITE_FORMAT, "id": new_id(), "user_id": user_id, "status": RUNNING,
             "started_at": utc_now_iso(), "finished_at": None, "options": {"policy": options.policy,
             "allow_irreversible": options.allow_irreversible, "judge": options.judge},
             "total": len(suite_cases(files)), "done": 0, "current": None, "report": None}
    files.write_suite(state)
    _running.add(key)
    return state


async def run(services: ToolJobs, runner: Any, state: dict[str, Any], options: ReplayOptions, judge=None, *,
              display_name: str | None = None, restricted: bool = False, remote: bool = False) -> dict[str, Any]:
    """Every case of the user replayed and compared with its baseline; the state with its report. Never raises (but a
    cancellation); the user's slot is freed at the end."""
    user_id = state["user_id"]
    files = ReplayFiles(services.settings.paths.data_dir, user_id)
    previous, results, titles = last_results(files), [], {}
    try:
        for case in suite_cases(files):
            titles[case["id"]] = case.get("title") or ""
            state["current"] = case["id"]
            files.write_suite(state)
            result = await _case(services, runner, case, state["id"], previous.get(case["id"]), options, judge,
                                 display_name=display_name, restricted=restricted, remote=remote)
            append_line(files.results_file, result)
            results.append(result)
            state["done"] += 1
        state.update(status=DONE, current=None, report=report(results, titles))
    finally:
        state["finished_at"] = utc_now_iso()
        if state["status"] == RUNNING:                # cancelled: what ran is reported
            state.update(status="stopped", report=report(results, titles))
        files.write_suite(state)
        _running.discard(user_key(user_id))
    return state


async def _case(services: ToolJobs, runner: Any, case: dict, suite_run: str, previous: dict | None,
                options: ReplayOptions, judge, **who: Any) -> dict[str, Any]:
    started = time.monotonic()
    try:
        source = ReplaySource.from_dict(case.get("source") or {})
        record, request = prepare(services, runner, source, case.get("baseline") or {}, options,
                                  user_id=case.get("user_id"), case_id=case["id"], **who)
    except Exception as exc:                          # a case that cannot start fails, the others still run
        logger.warning("Suite case %s not started: %s", case.get("id"), exc)
        record = {"status": FAILED, "errors": [str(getattr(exc, "message", exc))[:500]],
                  "seconds": round(time.monotonic() - started, 3), "created_at": utc_now_iso()}
        return judged_result(case, record, suite_run, previous)
    record = await finish(services, runner, record, request, source, options, judge)
    return judged_result(case, record, suite_run, previous)


def default_options(judge: bool = True) -> ReplayOptions:
    """A suite run's options: nobody answers dialogs, so the original turn's outcomes are re-applied."""
    return ReplayOptions(policy=permission_policy.SAME_AS_ORIGINAL, allow_irreversible=False, judge=judge)
