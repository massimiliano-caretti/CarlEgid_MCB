"""
The impasse rule of a work turn (engine/agents/strategy/impasse.py, engine/agents/loop/impasse_hooks.py; R20.13 / I212,
agent.impasse_rule, off by default):
  - the rule: failed commands, red test runs, rejected edits (tool error or refused), undone edits (back and forth,
    undo_changes); three IDENTICAL failures (same arguments, same normalised outcome) = one note; the same failure again
    after the note = the stop text; a success of the same command clears it; reads never count;
  - off: no ImpasseLog, the module is not even imported;
  - ChatRunner, multi-turn: a model that keeps sending the same rejected edit gets the note appended after the last
    message at the third one (the cached prefix untouched) and the turn ends with a question at the fourth; off = every
    scripted step runs; a normal turn with the rule on sends byte-identical requests to the same turn with it off.
"""

from __future__ import annotations

import asyncio
import re
import sys
from types import SimpleNamespace

from engine.agents.strategy import impasse as I
from engine.tools.framework.base import ToolResult

RED = "Tests (pytest): FAILED - 1 passed, 1 failed, 0 errors, 0 skipped\n[1] tests/test_calc.py::test_empty\n" \
      "ZeroDivisionError: division by zero"
GREEN = "Tests (pytest): ALL PASSED - 2 passed, 0 failed, 0 errors, 0 skipped"


def call(name, **arguments):
    return {"id": name, "name": name, "arguments": arguments}


def failed(text):
    return ToolResult.failure(text)


def edited(path, before, after):
    result = ToolResult(f"Replaced in {path}")
    result.edit_texts = (path, before, after)
    return result


def test_three_identical_failed_commands_are_an_impasse_then_a_stop():
    log = I.ImpasseLog()
    shell = call("run_shell", command="make build")
    log.observe(shell, failed("make: *** No rule to make target 'build'.  Stop. (exit 2, 0.13 s)"))
    log.observe(shell, failed("make: *** No rule to make target 'build'.  Stop. (exit 2, 0.21 s)"))   # numbers differ
    assert log.take_note() == "" and not log.stop_text
    log.observe(call("read_file", path="Makefile"), ToolResult("all:\n\techo hi"))                 # reads never count
    log.observe(shell, failed("make: *** No rule to make target 'build'.  Stop. (exit 2, 0.09 s)"))
    note = log.take_note()
    assert note.startswith("[Impasse: the same attempt failed the same way 3 times") and "run_shell make build" in note
    assert "ask_user" in note and log.take_note() == "" and log.impasses == 1 and not log.stop_text
    log.observe(shell, failed("make: *** No rule to make target 'build'.  Stop. (exit 2, 0.11 s)"))
    assert log.stop_text.startswith("I stopped: I reached an impasse") and "4 times" in log.stop_text


def test_different_arguments_or_outcomes_are_not_identical_and_a_success_clears():
    log = I.ImpasseLog()
    for command in ("pytest -q", "pytest -x", "pytest tests"):
        log.observe(call("run_shell", command=command), failed("ImportError: no module named calc"))
    assert log.take_note() == ""                                                   # three different attempts
    tests = call("run_tests", target="tests/test_calc.py")
    log.observe(tests, failed(RED))
    log.observe(tests, failed(RED.replace("ZeroDivisionError: division by zero", "AssertionError: assert 1 == 0")))
    log.observe(tests, failed(RED))
    assert log.take_note() == ""                                                   # the outcome changed in between: 2 + 1
    log.observe(tests, ToolResult(GREEN))                                          # it works now: the count is cleared
    log.observe(tests, failed(RED))
    log.observe(tests, failed(RED))
    assert log.take_note() == ""
    log.observe(tests, failed(RED))
    note = log.take_note()
    assert "red test run run_tests tests/test_calc.py" in note and "ZeroDivisionError" in note


def test_red_runs_reported_as_ok_with_failures_count():
    log = I.ImpasseLog()
    red_ok = ToolResult(RED)                                                       # a tool that reports red with ok=True
    for _ in range(3):
        log.observe(call("run_tests"), red_ok)
    assert "red test run" in log.take_note()


def test_rejected_edits_by_the_tool_or_refused_count():
    log = I.ImpasseLog()
    edit = call("edit_file", path="calc.py", old_text="return x", new_text="return 0.0")
    for _ in range(2):
        log.observe(edit, failed("old_text not found in calc.py (line 12 is the closest match)"))
    log.observe(edit, failed("old_text not found in calc.py (line 14 is the closest match)"))
    note = log.take_note()
    assert "rejected edit edit_file calc.py" in note and "old_text not found" in note
    refused = I.ImpasseLog()
    write = call("write_file", path="setup.py", content="x = 1\n")
    for _ in range(3):
        refused.observe(write, failed("The user denied the permission"), denied=True)
    assert "-> refused" in refused.take_note()


def test_undone_edits_back_and_forth_and_undo_changes():
    log = I.ImpasseLog()
    a, b = "def f():\n    return 1\n", "def f():\n    return 2\n"
    log.observe(call("edit_file", path="m.py", old_text=a, new_text=b), edited("m.py", a, b))
    for step in range(3):                                                          # B -> A, A -> B, B -> A
        old, new = (b, a) if step % 2 == 0 else (a, b)
        log.observe(call("edit_file", path="m.py", old_text=old, new_text=new), edited("m.py", old, new))
    assert "undone edit m.py -> put back an earlier text" in log.take_note()
    undo = I.ImpasseLog()
    back = call("undo_changes", action="undo")
    undo.observe(call("undo_changes"), ToolResult("Restore points: ..."))         # a list is not an undo
    for _ in range(3):                                                             # rolling back earlier turns: no edit
        undo.observe(back, ToolResult("Changes undone. Files restored:\n- m.py"))   # of this turn in between
    assert undo.take_note() == "" and not undo.records
    edit = call("edit_file", path="m.py", old_text=a, new_text=b)
    for _ in range(3):                                                             # the same edit made and undone 3x
        undo.observe(edit, edited("m.py", a, b))
        undo.observe(back, ToolResult("Changes undone. Files restored:\n- m.py"))
    assert "undone edit undo_changes of the edits to m.py" in undo.take_note()


def test_a_red_run_after_a_new_edit_is_a_new_attempt():
    log = I.ImpasseLog()
    tests = call("run_tests", target="tests/test_calc.py")
    for fix in ("return 0", "return 0.0", "return None"):                         # fix, red, fix, red, fix, red
        log.observe(call("edit_file", path="calc.py", old_text="return x", new_text=fix),
                    edited("calc.py", "return x", fix))
        log.observe(tests, failed(RED))
    assert log.take_note() == ""                                                   # debugging, not a repeat
    log.observe(tests, failed(RED))
    log.observe(tests, failed(RED))                                                # 3 runs with nothing changed
    assert "red test run run_tests tests/test_calc.py" in log.take_note()


def test_no_stop_before_the_note_was_read_and_no_note_lost():
    log = I.ImpasseLog()
    shell, py = call("run_shell", command="make"), call("run_python", filename="x.py")
    for _ in range(4):                                                             # one step: 4 parallel identical calls
        log.observe(shell, failed("make: *** No targets.  Stop."))
    for _ in range(3):                                                             # and a second impasse, same step
        log.observe(py, failed("ModuleNotFoundError: No module named 'numpy'"))
    assert not log.stop_text                                                       # the model never saw a note
    assert "run_shell make" in log.take_note() and log.impasses == 1
    log.observe(py, failed("ModuleNotFoundError: No module named 'numpy'"))       # its own note now, not a stop
    assert "run_python x.py" in log.take_note() and not log.stop_text and log.impasses == 2
    log.observe(shell, failed("make: *** No targets.  Stop."))                    # after its note: the stop
    assert log.stop_text.startswith("I stopped") and "run_shell make" in log.stop_text


def test_off_creates_nothing_and_imports_nothing(monkeypatch):
    from engine.agents.loop import impasse_hooks

    monkeypatch.delitem(sys.modules, "engine.agents.strategy.impasse", raising=False)
    off = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(impasse_rule=False))))
    assert impasse_hooks.create(off) is None and "engine.agents.strategy.impasse" not in sys.modules
    on = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(impasse_rule=True))))
    assert type(impasse_hooks.create(on)).__name__ == "ImpasseLog"                  # imported now (a fresh module)
    impasse_hooks.observe(SimpleNamespace(), call("run_shell", command="x"), failed("e"), False)   # no rule: nothing
    assert asyncio.run(impasse_hooks.after_step(SimpleNamespace())) == ""


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, on):
    from tests.unit.agents.loop.test_finish_rules import setup as finish_setup

    project, runner, fake = finish_setup(services, tmp_path, finish=False)
    services.settings.agent.impasse_rule = on
    return project, runner, fake


def stuck_script():
    from tests.unit.agents.chat.test_workflow_examples import call as model_call

    wrong = model_call("edit_file", path="calc.py", old_text="return total / count", new_text="return 0.0")
    return [model_call("read_file", path="calc.py"), wrong, wrong, wrong, wrong, wrong,
            {"message": {"content": "Fixed."}, "done": True}]


def test_chat_same_rejected_edit_gets_the_note_then_a_question(services, tmp_path):
    from engine.agents.strategy.impasse import IMPASSE_STOP
    from tests.unit.agents.loop.test_finish_rules import chat, decisions, turn

    project, runner, fake = setup(services, tmp_path, on=True)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, "Fix average() in calc.py for an empty list", stuck_script())
    assert len(calls) == 5 and len(fake.scripts) == 2                  # read + 4 rejected edits, then the stop
    notes = [i for i, messages in enumerate(calls) if any(str(m.get("content")).startswith("[Impasse:") for m in messages)]
    assert notes == [4]                                                # appended once, before the request after the 3rd
    assert str(calls[4][-1]["content"]).startswith("[Impasse:")        # after the last message: the prefix is untouched
    for before, after in zip(calls, calls[1:]):
        assert after[:len(before)] == before
    messages = services.conversations.list_messages(conversation["id"])
    last = [m for m in messages if m["role"] == "assistant"][-1]["content"]
    assert last.startswith(IMPASSE_STOP.split(".")[0]) and "rejected edit edit_file calc.py" in last
    assert decisions(runner, conversation["id"], "strategy_reset") and decisions(runner, conversation["id"], "strategy_stop")
    # The next turn of the chat starts with a fresh log: one rejected edit is just a failure
    calls2 = turn(runner, fake, conversation, "Try once more", stuck_script()[1:2] + [
        {"message": {"content": "It did not apply."}, "done": True}])
    impasse_notes = [m for m in calls2[-1] if str(m.get("content")).startswith("[Impasse:")]
    assert len(calls2) == 2 and len(impasse_notes) <= 1                # at most the past turn's note, never a new one


def test_chat_off_runs_every_step(services, tmp_path):
    from engine.coding.verification.no_change import FINDING
    from tests.unit.agents.loop.test_finish_rules import chat, turn

    project, runner, fake = setup(services, tmp_path, on=False)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, "Fix average() in calc.py for an empty list", stuck_script())
    # 8: the rejected edits change nothing, so "Fixed." gets the final gate's no-change note once (no_change.py)
    assert len(calls) == 8 and fake.scripts == []
    assert any(FINDING in str(m.get("content")) for m in calls[-1])
    assert not any(str(m.get("content")).startswith("[Impasse:") for messages in calls for m in messages)


def test_chat_normal_turn_is_byte_identical_on_and_off(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call as model_call
    from tests.unit.agents.loop.test_finish_rules import chat, turn

    def normal(on, folder):
        project, runner, fake = setup(services, tmp_path / folder, on=on)
        conversation = chat(services, project)
        calls = turn(runner, fake, conversation, "Fix average() in calc.py for an empty list", [
            model_call("read_file", path="calc.py"),
            model_call("run_tests"),                                    # one red run: a failure, not an impasse
            model_call("write_file", path="calc.py", content=FIXED),
            model_call("run_tests"),
            {"message": {"content": "Fixed: average([]) returns 0.0."}, "done": True}])
        replace = ((str(tmp_path / folder), "ROOT"), (conversation["id"], "CHAT"))
        return [[{**m, "content": _replaced(str(m.get("content")), replace)} for m in messages] for messages in calls]

    off, on = normal(False, "off"), normal(True, "on")
    assert len(on) == len(off) == 5 and on == off, _first_difference(off, on)   # every request, byte for byte


def _replaced(text, pairs):
    for old, new in pairs:
        text = text.replace(old, new)
    # The two turns run moments apart: the time stamp of the user message and of the time orientation may cross a
    # minute (or a part of the day) under load; that is the clock, not the rule
    return CLOCK.sub("HH:MM", DAY_PART.sub("(PART)", text))


CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")
DAY_PART = re.compile(r"\((?:morning|lunchtime|afternoon|evening|night)\)")   # time_awareness.part_of_day


def _first_difference(off, on):
    import difflib

    for index, (before, after) in enumerate(zip(off, on)):
        for position, (left, right) in enumerate(zip(before, after)):
            if left != right:
                lines = difflib.unified_diff(str(left).splitlines(), str(right).splitlines(), lineterm="", n=0)
                return f"request {index}, message {position}:\n" + "\n".join(list(lines)[:40])
        if len(before) != len(after):
            return f"request {index}: {len(before)} messages off, {len(after)} on"
    return f"{len(off)} requests off, {len(on)} on"
