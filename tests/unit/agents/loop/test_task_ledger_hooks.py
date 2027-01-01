"""
TODO I220 P1 g: the loop feeds the task ledger from what it observes (engine/agents/loop/task_ledger_hooks.py) and
writes it back to the working memory; off by default (create returns None). Fakes only.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from engine.agents.loop import task_ledger_hooks as hooks
from engine.agents.modes.requirements import Requirement, RequirementSet
from engine.coding.turn.task_ledger import SECTION_TITLE, TaskLedger, split_ledger


def _loop(services, conversation_id, coding=True):
    return SimpleNamespace(
        _services=services, _config=SimpleNamespace(coding=coding, lean=False, stream_to_user=True),
        _ctx=SimpleNamespace(conversation_id=conversation_id, project_root=None, plan_mode=False),
        requirements=RequirementSet([Requirement(1, "add a --json flag"),
                                     Requirement(2, "do not touch engine/core", kind="protected")]),
        intent=SimpleNamespace(unknowns=["which JSON schema the consumer expects"], assumptions=[]),
        attempts=None, debug_board=None, modified_files=[], _analysis="")


def test_off_by_default(services):
    conversation = services.conversations.create_conversation()["id"]
    assert services.settings.agent.task_ledger is False
    assert hooks.create(_loop(services, conversation)) is None


def test_observe_fills_the_ledger_from_the_turn_and_persist_writes_it(services):
    services.settings.agent.task_ledger = True
    conversation = services.conversations.create_conversation()["id"]
    loop = _loop(services, conversation)
    assert hooks.create(_loop(services, conversation, coding=False)) is None
    loop.task_ledger = hooks.create(loop)
    hooks.observe(loop, {"name": "run_tests", "arguments": {"target": "tests/test_export.py"}},
                  SimpleNamespace(ok=True, output="Tests (pytest): ALL PASSED - 3 passed, 0 failed, 0 errors"))
    hooks.observe(loop, {"name": "run_shell", "arguments": {"command": "pytest -q tests"}},
                  SimpleNamespace(ok=False, output="FAILED tests/test_x.py::test_a - AssertionError"))
    hooks.observe(loop, {"name": "update_working_memory", "arguments": {
        "section": "Task ledger", "content": "### Decisions\n- write JSON with the stdlib; discarded: orjson (new dep)\n"
                                             "- [R1] (met) add a --json flag"}}, SimpleNamespace(ok=True, output=""))
    ledger = loop.task_ledger
    assert [(e.id, e.status) for e in ledger.must_keep()] == [("R1", "met"), ("I1", "pending"), ("A1", "to verify")]
    evidence = {e.text: e.status for e in ledger.of("E")}
    assert evidence["run_tests tests/test_export.py"] == "passed"
    assert evidence["run_shell pytest -q tests"].startswith("FAILED")
    assert ledger.of("D")[0].text.startswith("write JSON with the stdlib")
    loop.requirements.items[0].status = "unmet"            # the loop's verdict wins over a model "met"
    hooks.persist(services, conversation, loop)
    memory = services.working_memory.get(conversation)
    stored = TaskLedger.parse(split_ledger(memory)[1])
    assert SECTION_TITLE in memory and stored.get("R1").status == "unmet" and stored.get("I1") is not None
    # the next turn starts from it
    again = _loop(services, conversation)
    assert [e.text for e in hooks.create(again).must_keep()] == [e.text for e in ledger.must_keep()]


def test_a_run_that_executed_no_test_is_not_passed_evidence():
    """(merge review 2026-10-29) the ledger's evidence follows the one "no tests ran" rule (run_counts.py): a clean
    exit with no test executed is not "passed", pytest's exit code 5 is not a failure, a real run keeps its verdict."""
    outcome = hooks._outcome
    assert outcome(SimpleNamespace(ok=True, output="?   \tpkg\t[no test files]\nExit code: 0")) == hooks.NO_TESTS
    assert outcome(SimpleNamespace(ok=True, output="?   \ta\t[no test files]\nok  \tb\t0.01s")) == "passed"   # go: b ran
    assert outcome(SimpleNamespace(ok=False, output="no tests ran in 0.01s\nExit code: 5")) == hooks.NO_TESTS
    assert outcome(SimpleNamespace(ok=True, output="Ran 0 tests in 0.000s\n\nOK")) == hooks.NO_TESTS
    assert outcome(SimpleNamespace(ok=True, output="0 passed, 0 failed, 0 errors")) == hooks.NO_TESTS
    assert outcome(SimpleNamespace(ok=True, output="===== 3 passed in 0.10s =====")) == "passed"
    assert outcome(SimpleNamespace(ok=False, output="== 1 failed, 2 passed in 0.1s ==")).startswith("FAILED")
    assert outcome(SimpleNamespace(ok=True, output="All checks passed!")) == "passed"            # ruff: no counts


def test_preserve_appends_the_must_keep_block_once(services):
    loop = SimpleNamespace(task_ledger=TaskLedger(), requirements=None)
    loop.task_ledger.add("R", "keep the CLI flags")
    once = hooks.preserve(loop, "summary")
    assert once.endswith("keep the CLI flags") and hooks.preserve(loop, once).count(hooks.MUST_KEEP_HEADER) == 1
    assert hooks.preserve(SimpleNamespace(task_ledger=None), "summary") == "summary"


def test_observe_cost_per_tool_call_is_small(services):
    """Measured cost of the hook on a full ledger (the per-turn CPU added when the setting is on)."""
    services.settings.agent.task_ledger = True
    conversation = services.conversations.create_conversation()["id"]
    loop = _loop(services, conversation)
    loop.task_ledger = hooks.create(loop)
    for n in range(12):
        loop.task_ledger.add("E", f"run_tests tests/test_{n}.py", "passed")
    call = {"name": "read_file", "arguments": {"path": "engine/a.py"}}
    result = SimpleNamespace(ok=True, output="x = 1\n" * 200)
    started = time.perf_counter()
    for _ in range(200):
        hooks.observe(loop, call, result)
    per_call_ms = (time.perf_counter() - started) / 200 * 1000
    assert per_call_ms < 2.0, per_call_ms


def test_the_turns_own_value_wins_over_the_setting(services):
    """The coding bench's paired arms set the ledger per request (engine/core/settings/agent_coding.turn_setting)."""
    conversation = services.conversations.create_conversation()["id"]
    loop = _loop(services, conversation)
    loop._config.agent_overrides = {"task_ledger": True}
    assert services.settings.agent.task_ledger is False and hooks.create(loop) is not None
    services.settings.agent.task_ledger = True
    loop._config.agent_overrides = {"task_ledger": False}
    assert hooks.create(loop) is None
