"""
Termination rules of coding turns (engine/agents/loop/finish_rules.py; coding review 2026-10-12 item 4a-b):
  - completion markers (English and Italian headings and sentences), read-only shell commands, non-mutating calls;
  - the "done with a tool call" streak: two consecutive summaries with harmless calls only -> final answer; an edit
    restarts the streak;
  - test re-runs with no change in between are not progress (ProgressMixin), the third adds one note, each counts
    towards no_progress_limit;
  - ChatRunner, multi-turn: with agent.finish_on_repeated_summary on, a model that keeps writing "## Summary" with a
    run_tests attached is stopped at the second one (the call is dropped, the text is the answer, the run page records
    the decision) and the next turn starts clean; off = the turn goes on as before; a summary step with an edit is never
    cut. The re-run note is appended after the last message (every request extends the previous one).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.loop import finish_rules as fr
from engine.agents.loop.progress import ProgressMixin
from engine.coding.verification.no_change import FINDING
from engine.tools.framework.base import ToolResult

SUMMARY_1 = ("## Summary\n\nI refactored the shapes module:\n- `Shape` base class with `require_positive`\n"
             "- `Circle`, `Square` and `Triangle` inherit from it\n\nAll requirements met. ✅")
SUMMARY_2 = ("## Final Summary\n\nThe shapes module was refactored:\n- `Shape` base class with `require_positive`\n"
             "- `Circle`, `Square` and `Triangle` inherit from it\n\nThe task is complete.")
ITALIAN = "## Riepilogo\n\nHo corretto l'arrotondamento in invoice.py. Tutti i requisiti sono soddisfatti."
WORKING = "Now I read the tests to see which cases fail, then I fix the rounding of line_net."


class _Tool:
    def __init__(self, read_only=False):
        self.read_only = read_only


TOOLS = {"read_file": _Tool(True), "search_code": _Tool(True), "edit_file": _Tool(), "write_file": _Tool(),
         "run_python": _Tool(), "run_shell": _Tool(), "run_tests": _Tool(), "update_working_memory": _Tool()}


def call(name, **arguments):
    return {"id": name, "name": name, "arguments": arguments}


def test_completion_markers_in_english_and_italian():
    assert fr.has_completion_markers(SUMMARY_1) and fr.has_completion_markers(SUMMARY_2) and fr.has_completion_markers(ITALIAN)
    assert fr.has_completion_markers("## Refactoring Complete ✅\nEverything passes.")
    assert fr.has_completion_markers("**Implementation complete**: the new parser handles ISO dates.")
    assert fr.has_completion_markers("Running the FINAL VERIFICATION script now.")
    assert fr.has_completion_markers("Il lavoro è completato, verifica finale eseguita.")
    assert not fr.has_completion_markers(WORKING)
    assert not fr.has_completion_markers("Let me summarize what the failing test expects before editing.")
    assert not fr.has_completion_markers("")


def test_read_only_shell_commands():
    for command in ("cat shapes.py", "ls -la tests/", "grep -rn require_positive shapes/ | head", "git status && git diff",
                    "python -m pytest tests/test_shapes.py -q", "timeout 60 pytest -q", "cd proj && pytest tests",
                    "PYTHONPATH=. python3 -m pytest -q 2>&1 | tail -20", "uv run pytest", "ruff check .",
                    "black --check shapes.py", "cat a.py > /dev/null", "git log --oneline -5; git show HEAD"):
        assert fr.read_only_command(command), command
    for command in ("sed -i 's/a/b/' shapes.py", "python verify.py", "python -c 'print(1)'", "echo x > out.txt",
                    "rm -rf build", "git checkout -- shapes.py", "cat a.py >> b.py", "black shapes.py", "ruff format .",
                    "make test", "npm run build", "cargo build", "", "pytest && python fix.py", "touch x"):
        assert not fr.read_only_command(command), command


def test_reading_commands_that_write_or_run_are_not_read_only():
    """Review 2026-10-29: such a call was dropped unexecuted by the finish rule as if it changed nothing."""
    for command in ('find . -name "*.pyc" -delete', "find . -exec rm {} ;", "find . -execdir mv {} x ;",
                    'awk -i inplace "{print}" f', "awk 'BEGIN{system(\"rm x\")}'", "git branch -D main",
                    "git branch new-feature", "git branch -m old new", "echo $(rm -rf build)", "cat `ls`",
                    "sort -o out.txt in.txt", "git diff --output=patch.diff", "fd -x rm", "cat <(rm x)"):
        assert not fr.read_only_command(command), command
    for command in ("find . -name '*.py' -type f", "find . -executable", "awk -F: '{print $1}' f", "git branch",
                    "git branch -a", "git branch --show-current", "sort -r f", "fd test_"):
        assert fr.read_only_command(command), command


def test_non_mutating_calls():
    assert fr.non_mutating_call(call("run_tests"), TOOLS)
    assert fr.non_mutating_call(call("update_working_memory", content="x"), TOOLS)
    assert fr.non_mutating_call(call("read_file", path="a.py"), TOOLS)
    assert fr.non_mutating_call(call("run_shell", command="git diff"), TOOLS)
    assert fr.non_mutating_call(call("shell_session", action="run", command="pytest -q"), TOOLS)
    assert not fr.non_mutating_call(call("shell_session", action="run", command="python final_check.py"), TOOLS)
    assert not fr.non_mutating_call(call("edit_file", path="a.py", old_text="a", new_text="b"), TOOLS)
    assert not fr.non_mutating_call(call("run_python", code="print(1)"), TOOLS)
    assert not fr.non_mutating_call(call("unknown_tool"), TOOLS)
    assert fr.is_test_command("run_tests", {}) and fr.is_test_command("run_shell", {"command": "python -m pytest -q"})
    assert not fr.is_test_command("run_shell", {"command": "grep -rn pytest ."})
    assert not fr.is_test_command("read_file", {"path": "tests/test_a.py"})


def test_finish_streak_cuts_the_second_summary_but_never_an_edit():
    rule = fr.FinishRule()
    assert not rule.observe(SUMMARY_1, [call("run_tests")], TOOLS)                   # first "done": streak 1
    assert rule.observe(SUMMARY_2, [call("update_working_memory", content="done")], TOOLS)   # second: cut
    assert rule.cuts == 1 and rule.streak == 0
    assert not rule.observe(SUMMARY_1, [call("run_tests")], TOOLS)
    assert not rule.observe(SUMMARY_2, [call("edit_file", path="a.py", old_text="a", new_text="b")], TOOLS)   # edit: restart
    assert not rule.observe(SUMMARY_1, [call("run_tests")], TOOLS)                   # streak 1 again
    assert not rule.observe(WORKING, [call("read_file", path="a.py")], TOOLS)        # no marker: restart
    assert not rule.observe(SUMMARY_1, [], TOOLS)                                     # no call: nothing to cut
    assert not rule.observe(SUMMARY_1, [call("run_tests"), call("run_python", code="print(2)")], TOOLS)
    assert not rule.observe(SUMMARY_2, [call("run_tests")], TOOLS) and rule.streak == 1


def test_test_reruns_count_only_without_a_change():
    reruns = fr.TestReruns()
    assert not reruns.observe_test("run_tests:{}", same_target_needed=False)          # first run
    assert reruns.observe_test("run_tests:{\"target\": \"tests/a.py\"}", same_target_needed=False)   # any target: re-run
    reruns.changed()
    assert not reruns.observe_test("run_tests:{}", same_target_needed=False)          # after an edit: real again
    assert reruns.observe_test("run_shell:pytest -q", same_target_needed=True) is False   # another command: not the same
    assert reruns.observe_test("run_shell:pytest -q", same_target_needed=True)
    assert reruns.observe_test("run_shell:pytest -q", same_target_needed=True)
    assert reruns.reruns == 3 and reruns.note().startswith("[The tests were run 4 times with no change")
    assert reruns.note() == ""                                                         # once per turn


class FakeLoop(ProgressMixin):
    def __init__(self, reruns=True, limit=6):
        self._last_signature = ""
        self._seen_calls = set()
        self._step_progress = False
        self._steps_without_progress = 0
        self.recent_errors = []
        self.narration = None
        self.attempts = None
        self.notes = []
        self.test_reruns = fr.TestReruns() if reruns else None
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(no_progress_limit=limit)))
        self._trace = SimpleNamespace(event=lambda *a, **k: None)

    def add_note(self, text):
        self.notes.append(text)

    def step(self, *calls):
        self._step_progress = False
        for name, arguments in calls:
            self._record_progress({"id": "c", "name": name, "arguments": arguments}, ToolResult("ok", ok=True))
        return self._step_progress


def test_progress_mixin_counts_reruns_towards_the_limit():
    loop = FakeLoop(limit=4)
    assert loop.step(("edit_file", {"path": "a.py", "old_text": "a", "new_text": "b"}))
    assert loop.step(("run_tests", {}))                                   # the first run after the edit: progress
    assert not loop.step(("run_tests", {"target": "tests/test_a.py"}))     # nothing changed: not progress (new signature)
    assert not loop._check_stuck()
    assert not loop.step(("run_tests", {"target": "tests/test_b.py"})) and not loop._check_stuck()
    assert not loop.step(("run_tests", {"target": "tests/test_c.py"}))     # the third re-run: one note
    rerun_notes = [n for n in loop.notes if n.startswith("[The tests were run 4 times with no change")]
    assert len(rerun_notes) == 1 and any(n.startswith("[WARNING: in the last 2 steps") for n in loop.notes)
    assert not loop._check_stuck() and loop._steps_without_progress == 3
    assert not loop.step(("run_tests", {})) and loop._check_stuck()        # the limit (4) counts the re-runs
    assert len([n for n in loop.notes if n.startswith("[The tests were run")]) == 1
    assert loop.step(("edit_file", {"path": "a.py", "old_text": "b", "new_text": "c"}))
    assert loop.step(("run_tests", {"target": "tests/test_d.py"}))         # after a change: progress again
    # Off (test_rerun_no_progress false): every new signature is progress, as before
    plain = FakeLoop(reruns=False)
    assert plain.step(("run_tests", {})) and plain.step(("run_tests", {"target": "x"})) and plain.notes == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def setup(services, tmp_path, finish=True):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.finish_on_repeated_summary = finish
    services.settings.agent.no_progress_limit = 50
    return project, runner, fake


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return conversation


def step(text, name, **arguments):
    return {"message": {"content": text, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def turn(runner, fake, conversation, message, script):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                                  model=MODEL, language="en", verification="off"))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    return fake.calls[start:]


FIX = "Fix the bug in calc.py: average() crashes on an empty list, it should return 0.0 instead"
SUMMARY_A = "## Summary\n\nFixed average() in calc.py: an empty list returns 0.0. All requirements met."
SUMMARY_B = "## Final Summary ✅\n\nThe fix in calc.py is complete: average() returns 0.0 for an empty list."
SUMMARY_C = "## Task Complete\n\naverage() in calc.py returns 0.0 for an empty list; all requirements met."


def repeating_summaries():
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call as model_call

    return [model_call("read_file", path="calc.py"),
            model_call("write_file", path="calc.py", content=FIXED),
            step(SUMMARY_A, "run_tests"),
            step(SUMMARY_B, "run_tests"),
            step(SUMMARY_C, "update_working_memory", content="done"),      # never reached when the rule is on
            {"message": {"content": "Really done now."}, "done": True}]


def decisions(runner, conversation_id, kind):
    run = runner.task_store.latest_run(conversation_id)
    return [e for e in runner.task_store.events(run["id"]) if e["kind"] == "decision" and e.get("type") == kind]


def test_chat_second_summary_with_a_test_call_is_the_final_answer(services, tmp_path):
    project, runner, fake = setup(services, tmp_path)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, FIX, repeating_summaries())
    assert len(calls) == 4                                           # read, write, summary + tests, summary + tests (cut)
    assert len(fake.scripts) == 2                                    # the rest of the script was never asked for
    assert "if not values" in (project / "calc.py").read_text()      # the edit was done
    messages = services.conversations.list_messages(conversation["id"])
    last = [m for m in messages if m["role"] == "assistant"][-1]
    assert last["content"].startswith("## Final Summary") and not last.get("tool_calls")
    assert sum(1 for m in messages if m["role"] == "tool") == 3        # read, write and the first run_tests ran
    assert decisions(runner, conversation["id"], "finish_on_summary")
    # The next turn of the chat starts with a fresh streak: one summary + call is not cut
    calls2 = turn(runner, fake, conversation, "Now add a docstring to average() in calc.py",
                  [step(SUMMARY_A, "run_tests"), {"message": {"content": "Docstring added."}, "done": True}])
    # 3: "Docstring added." with no file changed gets the final gate's no-change note once (no_change.py)
    assert len(calls2) == 3 and any(FINDING in str(m.get("content")) for m in calls2[-1])
    for before, after in zip(calls, calls[1:]):                      # each request extends the previous one
        assert after[:len(before)] == before


def test_chat_off_keeps_going_and_an_edit_is_never_cut(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call as model_call

    project, runner, fake = setup(services, tmp_path, finish=False)
    conversation = chat(services, project)
    calls = turn(runner, fake, conversation, FIX, repeating_summaries())
    assert len(calls) == 6 and fake.scripts == []                    # every scripted step ran
    assert not decisions(runner, conversation["id"], "finish_on_summary")
    services.settings.agent.finish_on_repeated_summary = True
    other = chat(services, project)
    calls = turn(runner, fake, other, FIX, [
        model_call("read_file", path="calc.py"),
        step(SUMMARY_A, "run_tests"),
        step(SUMMARY_B, "write_file", path="calc.py", content=FIXED),      # a summary WITH an edit: the streak restarts
        step(SUMMARY_C, "run_tests"),
        {"message": {"content": "Done."}, "done": True}])
    assert len(calls) == 5 and fake.scripts == []


def test_chat_test_reruns_get_one_note_appended(services, tmp_path):
    from engine.agents.loop.finish_rules import RERUN_NOTE
    from tests.unit.agents.chat.test_workflow_examples import FIXED, call as model_call

    project, runner, fake = setup(services, tmp_path, finish=False)
    conversation = chat(services, project)
    # Four runs with different targets and nothing changed in between (the same call twice is already caught by the
    # repeated-call note and the repetition guard): the third re-run adds the note
    calls = turn(runner, fake, conversation, FIX, [
        model_call("read_file", path="calc.py"),
        model_call("write_file", path="calc.py", content=FIXED),
        model_call("run_tests", target="tests/test_calc.py::test_average"),
        model_call("run_tests", target="tests/test_calc.py::test_empty"),
        model_call("run_tests", target="tests/test_calc.py"),
        model_call("run_tests"),
        {"message": {"content": "Fixed; the tests pass."}, "done": True}])
    assert len(calls) == 7
    expected = RERUN_NOTE.format(count=4)
    notes = [i for i, messages in enumerate(calls) if any(m.get("content") == expected for m in messages)]
    assert notes == [6]                                              # once, before the request after the 4th run
    assert calls[6][-1]["content"] == expected                       # appended after the last message
    for before, after in zip(calls, calls[1:]):
        assert after[:len(before)] == before
    stored = json.dumps(services.conversations.list_messages(conversation["id"]))
    assert "unchanged since the last run" not in stored              # different targets: real runs (no cache hit)


def test_a_stall_after_a_passing_fix_asks_for_the_answer_not_a_strategy_reset():
    """P2-10 (2026-10-25): re-runs of passing tests after a fix fired "the same problem keeps coming back"."""
    flagged = []
    loop = FakeLoop(limit=4)
    loop.attempts = SimpleNamespace(flag_stuck=lambda: flagged.append(True))
    loop._services.settings.agent.finish_when_green = True
    loop._config = SimpleNamespace(coding=True)
    loop.modified_files, loop.last_test_ok = {"billing/due.py"}, True
    for target in ("", "tests/a.py", "tests/b.py"):                      # the first run is progress, then re-runs
        loop.step(("run_tests", {"target": target} if target else {}))
        loop._check_stuck()
    assert fr.GREEN_NOTE in loop.notes and not flagged
    loop.last_test_ok = False                                            # failing tests: the strategy check as before
    loop._steps_without_progress = 1
    loop.step(("run_tests", {}))
    loop._check_stuck()
    assert flagged == [True] and loop.notes.count(fr.GREEN_NOTE) == 1
