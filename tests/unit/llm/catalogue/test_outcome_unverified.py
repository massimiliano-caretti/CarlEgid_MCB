"""
"Unverified" turns (engine/llm/catalogue/model_tasks.py turn_result; audit 2026-10-29, I220 P0 c):

  - a finished turn with no test evidence that changed files, or a coding turn (or one of unknown kind) that called
    no tool, is UNVERIFIED: not a success, not a failure (the audit probe: finished, last_test_ok None, no tool call
    used to be a success);
  - a pure chat turn (not coding, no tool, no file changed) that finished cleanly is a SUCCESS (owner 2026-10-29);
  - tests that passed after the last change make it a success; a pass before a later edit does not;
  - the stores keep unverified turns apart, outside every rate (model card, route cost, harness choice); an
    amendment turns an unverified turn into "rejected", never into a failure; old records and files still read.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from engine.agents.strategy import harness_choice as C
from engine.llm.catalogue import model_tasks as mt
from engine.llm.catalogue.route_cost import success_rate


def loop(*, tools=(), last_test_ok=None, after=True, modified=(), coding=True):
    return SimpleNamespace(_config=SimpleNamespace(model=SimpleNamespace(name="m"), coding=coding),
                           tool_log=list(tools), stop_reason="finished", last_test_ok=last_test_ok,
                           tests_after_last_edit=after, modified_files=list(modified), invalid_tool_calls=0,
                           unrecovered_tool_calls=0)


def test_the_audit_probe_is_unverified():
    probe = SimpleNamespace(last_test_ok=None, tool_log=[], stop_reason="finished", invalid_tool_calls=0,
                            unrecovered_tool_calls=0)
    assert mt.turn_result("finished", probe) == mt.UNVERIFIED
    assert mt.turn_success("finished", probe) is None                      # was True
    probe._config = SimpleNamespace(coding=True)                           # ...and as a coding turn
    assert mt.turn_result("finished", probe) == mt.UNVERIFIED


def test_a_clean_pure_chat_turn_is_a_success():
    assert mt.turn_result("finished", loop(coding=False)) == mt.SUCCESS     # owner 2026-10-29
    assert mt.turn_result("finished", loop(coding=True)) == mt.UNVERIFIED
    assert mt.turn_result("finished", loop(coding=False, modified=["a.md"])) == mt.UNVERIFIED  # it changed a file
    assert mt.turn_result("error", SimpleNamespace(**{**vars(loop(coding=False)), "stop_reason": "error"})) \
        == mt.FAILURE
    assert mt.turn_result("user_stop", loop(coding=False)) is None        # interrupted: not counted


def test_outcomes_by_evidence():
    assert mt.turn_result("finished", loop(modified=["a.py"], tools=[("edit_file", True)])) == mt.UNVERIFIED
    assert mt.turn_result("finished", loop(modified=["a.py"], tools=[("edit_file", True)], last_test_ok=True)) \
        == mt.SUCCESS
    stale = loop(modified=["a.py"], tools=[("run_tests", True), ("edit_file", True)], last_test_ok=True, after=False)
    assert mt.turn_result("finished", stale) == mt.UNVERIFIED              # edited after the passing run
    assert mt.turn_result("finished", loop(tools=[("read_file", True)])) == mt.SUCCESS     # an explanation
    assert mt.turn_result("finished", loop()) == mt.UNVERIFIED                              # coding, no tool
    assert mt.turn_result("finished", loop(modified=["a.py"], last_test_ok=False)) == mt.FAILURE


def test_task_store_keeps_unverified_apart(tmp_path):
    store = mt.TaskStatsStore(tmp_path / "model_tasks.json")
    store.record("m", "gpu8", mt.CODING, True)
    store.record("m", "gpu8", mt.CODING, False)
    store.record("m", "gpu8", mt.CODING, None)
    store.record("m", "gpu8", mt.CODING, None)
    store.amend("m", "gpu8", mt.CODING, unverified=True)
    row = store.table("m", "gpu8", min_samples=2)["kinds"][mt.CODING]
    assert row == {"turns": 2, "ok": 1, "failed": 1, "measured": True, "success_rate": 0.5,
                   "unverified": 1, "rejected": 1}
    assert success_rate(store.table("m", "gpu8", 2)) == 0.5
    assert json.loads((tmp_path / "model_tasks.json").read_text())["version"] == mt.STORE_VERSION


def test_a_version_1_file_still_reads(tmp_path):
    path = tmp_path / "model_tasks.json"
    path.write_text(json.dumps({"version": 1, "entries": {"m|gpu8": {"model": "m", "machine": "gpu8", "kinds": {
        "coding": {"ok": 3, "failed": 1}}}}}))
    row = mt.TaskStatsStore(path).table("m", "gpu8", 2)["kinds"][mt.CODING]
    assert row == {"turns": 4, "ok": 3, "failed": 1, "measured": True, "success_rate": 0.75}


class FakeTaskStore:
    def __init__(self):
        self.parts = {}

    def state(self, run_id):
        return dict(self.parts.get(run_id) or {})

    def write(self, run_id, parts=None, **_):
        self.parts.setdefault(run_id, {}).update(parts or {})


def test_amend_run_rejects_an_unverified_turn_once(tmp_path):
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path))))
    mt.forget_stores()
    store, runs = mt.store_for(services), FakeTaskStore()
    store.record("m", "gpu8", mt.CHAT, None)
    runs.write("r1", parts={mt.PART: {"model": "m", "machine": "gpu8", "kind": mt.CHAT, "success": False,
                                      "outcome": mt.UNVERIFIED, "amended": ""}})
    runs.write("old", parts={mt.PART: {"model": "m", "machine": "gpu8", "kind": mt.CHAT, "success": False,
                                       "amended": ""}})                    # a record written before "outcome"
    assert mt.amend_run(services, runs, "r1", "regenerated") is True
    assert mt.amend_run(services, runs, "r1", "again") is False
    assert mt.amend_run(services, runs, "old", "regenerated") is False     # a failure stays a failure
    row = store.table("m", "gpu8", 1)["kinds"][mt.CHAT]
    assert (row["ok"], row["failed"], row.get("unverified", 0), row["rejected"]) == (0, 0, 0, 1)
    mt.forget_stores()


def test_harness_store_and_choice_ignore_unverified(tmp_path):
    store = C.HarnessStatsStore(tmp_path / "h.json")
    for _ in range(8):
        store.record("m", "gpu8", "bug", "full", True, 30)
        store.record("m", "gpu8", "bug", "lean", None)                    # unverified: no pass, no failure
    store.amend("m", "gpu8", "bug", "lean", unverified=True)
    lean = store.buckets("m", "gpu8")["bug"]["lean"]
    assert (lean["ok"], lean["failed"], lean["unverified"], lean["rejected"]) == (0, 0, 7, 1)
    choice = C.decide(store.buckets("m", "gpu8"), "bug", 8)
    assert choice.profile == C.FULL and "not enough samples" in choice.text
    assert C.score_of(C.LEAN, lean).line() == "lean: no turns measured, 8 unverified"


def test_only_turns_that_worked_on_code_count_as_coding(tmp_path):
    # task_runs of October: "ciao" and the weather flagged coding as a follow-up; 7 of 57 flagged runs changed files
    def kind(**fields):
        import asyncio
        counted = {}

        async def machine(_):
            return "m"
        from unittest import mock
        with mock.patch("engine.agents.strategy.strategy_budget.current_machine", machine), \
                mock.patch.object(mt, "store_for", lambda _: SimpleNamespace(record=lambda *a, **_: counted.update(k=a[2]))):
            asyncio.run(mt.record_turn(None, None, None, loop(**fields), "finished"))
        return counted["k"]
    assert kind() == mt.CHAT                                                    # "ciao"
    assert kind(tools=[("web_search", True)]) == mt.RESEARCH                    # the weather
    assert kind(tools=[("edit_file", True)], modified=["a.py"]) == mt.CODING
    assert kind(tools=[("run_tests", True)]) == mt.CODING
