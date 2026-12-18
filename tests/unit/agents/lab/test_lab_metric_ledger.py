"""
The evaluation lab's metric and ledger (LAB-1): verified correct solutions per hour per run and model, regressions,
the conquered cases, and the offers of a better replay (pinned only by the user's click, dismissed for good).
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner
from engine.agents.lab import gate, ledger, metric
from engine.agents.lab.lab_files import LabFiles
from engine.agents.replay import suite
from engine.agents.replay.records import ReplayFiles, append_line
from tests.unit.agents.lab.lab_cases import TEXT_CASE, WRITE_CASE, recorded


def line(run, case_id, seconds, passed=True, verified=True, regression=False, at="2026-12-18T01:00:00"):
    return {"suite_run": run, "case_id": case_id, "seconds": seconds, "passed": passed, "verified": verified,
            "regression": regression, "started_at": at}


# --------------------------------------------------------------------------- #
# The metric
# --------------------------------------------------------------------------- #

def test_verified_per_hour_counts_only_verified_passes_per_run_and_model():
    results = [line("r1", "a", 600), line("r1", "b", 600, verified=False), line("r1", "c", 1200, passed=False, verified=False),
               line("r1", "d", 1800),
               line("r2", "a", 300, at="2026-12-19T01:00:00"), line("r2", "b", 300, at="2026-12-19T01:00:00"),
               line("r2", "c", 600, passed=False, verified=False, regression=True, at="2026-12-19T01:00:00")]
    points = metric.series(results, {"a": "m1", "b": "m1", "c": "m1", "d": "m2"})
    by = {(p["run"], p["model"]): p for p in points}
    # r1, model m1: 1 verified in (600 + 600 + 1200) s = 2/3 h -> 1.5 per hour; the unverified pass never counts
    assert by[("r1", "m1")]["verified"] == 1 and by[("r1", "m1")]["verified_per_hour"] == 1.5
    assert by[("r1", "m2")]["verified_per_hour"] == 2.0                  # its own point: models never mixed
    assert by[("r2", "m1")]["verified"] == 2 and by[("r2", "m1")]["verified_per_hour"] == 6.0
    assert by[("r2", "m1")]["regressions"] == 1
    assert by[("r1", "m1")]["task_set"] == by[("r2", "m1")]["task_set"] != by[("r1", "m2")]["task_set"]
    head = metric.headline(points)
    assert head["run"] == "r2" and head["delta"] == 4.5                  # 6.0 against r1's 1.5 (same model and set)
    assert metric.headline([]) is None
    assert metric.series([line("r", "x", 0)], {})[0]["verified_per_hour"] is None   # no second run: no rate


def test_a_regression_is_a_case_that_passed_and_now_fails():
    case = {"id": "c", "expect": "not_worse"}
    worse = {"status": "done", "comparison": {"verdict": "worse", "dimensions": []}}
    same = {"status": "done", "comparison": {"verdict": "same", "dimensions": [{"dimension": "answer", "verdict": "same"}]}}
    assert suite.judged_result(case, worse, "r", {"passed": True})["regression"]
    assert not suite.judged_result(case, worse, "r", {"passed": False})["regression"]
    assert not suite.judged_result(case, worse, "r", None)["regression"]
    assert suite.judged_result(case, same, "r", {"passed": True})["verified"]


# --------------------------------------------------------------------------- #
# The ledger and the offers
# --------------------------------------------------------------------------- #

def _replay_record(conversation_id, message_id, replay_id, verdict="better", before_status="failed"):
    return {"format": 1, "id": replay_id, "user_id": None, "status": "done", "conversation_id": conversation_id,
            "finished_at": "2026-12-18T02:00:00", "source": {"request": "Write notes.txt", "model": "m"},
            "before": {"status": before_status, "problems": {"tool_errors": 1}},
            "after": {"status": "finished", "message_id": message_id, "problems": {}},
            "comparison": {"verdict": verdict, "dimensions": [{"dimension": "status", "verdict": verdict}]}}


def test_the_ledger_lists_deterministic_and_model_dependent_cases(services):
    (text,) = recorded(services, TEXT_CASE)
    files = ReplayFiles(services.settings.paths.data_dir, None)
    append_line(files.cases_file, {"format": 1, "id": "live1", "user_id": None, "title": "Draw a goldfish",
                                   "source": {"request": "Draw a goldfish", "model": "m9"}, "baseline": {}})
    gates = {"started_at": "now", "per_case": [{"case_id": "text-answer", "passed": True}]}
    rows = ledger.entries([{**text, "origin": "repository"}], files, gates)
    assert [(r["id"], r["kind"], r["deterministic"]) for r in rows] == [("text-answer", "scripted", True),
                                                                         ("live1", "replay", False)]
    assert rows[0]["last"]["passed"] and rows[1]["last"] is None and rows[1]["model"] == "m9"


def test_a_better_replay_is_offered_pinned_only_by_a_click_and_a_dismissed_one_never_again(services):
    (write,) = recorded(services, WRITE_CASE)
    runner = ChatRunner(services)
    record, _ = asyncio.run(gate.run_scripted(services, runner, write, write["baseline"], None))
    conversation, message = record["conversation_id"], record["after"]["message_id"]
    replays, lab = ReplayFiles(services.settings.paths.data_dir, None), LabFiles(services.settings.paths.data_dir, None)
    for path in replays.runs_dir.glob("*.json"):           # the scripted runs' own records: only the fixtures below
        path.unlink()
    replays.write_run(_replay_record(conversation, message, "rp1"))
    replays.write_run(_replay_record(conversation, "other", "rp2", verdict="same"))
    replays.write_run(_replay_record(conversation, "third", "rp3"))
    offers = ledger.offers(replays, lab)
    assert {o["replay_id"] for o in offers} == {"rp1", "rp3"}             # "same" is no offer
    assert all(o["fixed_failure"] for o in offers) and offers[0]["better"] == ["status"]
    assert suite.cases(replays) == []                                     # offered, never pinned by itself
    case = ledger.pin_offer(services, replays, "rp1")
    assert case and case["source"]["message_id"] == message and "replay rp1" in case["note"]
    assert {o["replay_id"] for o in ledger.offers(replays, lab)} == {"rp3"}   # pinned: no longer offered
    lab.dismiss("rp3")
    assert ledger.offers(replays, lab) == [] and lab.dismissed() == ["rp3"]
    assert ledger.pin_offer(services, replays, "rp2") is None              # not better: nothing to pin
    assert ledger.pin_offer(services, replays, "missing") is None
    other = ReplayFiles(services.settings.paths.data_dir, "someone-else")
    assert ledger.offers(other, LabFiles(services.settings.paths.data_dir, "someone-else")) == []
