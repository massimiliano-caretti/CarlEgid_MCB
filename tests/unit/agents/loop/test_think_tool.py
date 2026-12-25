"""
think(thought) scratchpad tool for models without native thinking (engine/tools/orchestration/turn_control.py ThinkTool,
offered per turn by engine/agents/loop/turn_tools.py behind agent.think_tool):

  - auto: offered in coding turns of a model WITHOUT the thinking capability, of size class small / medium, not lean;
    a thinking model, a large model, a lean turn, or off: absent, and the requests are byte-identical to a loop without
    the hook (prompt-cache contract);
  - offered from the FIRST request of the turn with a fixed schema; THINK_NOTE once per chat; the result is "Noted."
    and never a card;
  - a model looping on it is stopped: a thought is not progress (the stuck limit applies), repeated thoughts are a
    repetition for the narration guard (note, then the turn ends), the same thought twice gets the repeated-call note.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.loop import narration_repeats, turn_tools
from engine.agents.loop.turn_tools import THINK_NOTE, THINK_TOOL, think_tool_wanted
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import ToolResult
from engine.tools.orchestration.turn_control import THINK_RESULT, ThinkTool
from tests.unit.agents.loop.test_tools_turns import (
    MODEL, REQUEST, assert_clean, drain, make_project, names, offline_runner, stable_view, tool_call,
)

NO_THINKING = ModelInfo("plain:30b", capabilities=["tools"], parameter_size="30B")          # 30B dense: medium
THINKING = ModelInfo("hybrid:4b", capabilities=["tools", "thinking"], parameter_size="4B")
LARGE = ModelInfo("big:70b", capabilities=["tools"], parameter_size="70B")
CHAT_NO_THINKING = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192, parameter_size="7.6B")
CHAT_THINKING = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=8192, parameter_size="7.6B")


@pytest.fixture(autouse=True)
def clean_notes():
    turn_tools.forget_think_notes()
    yield
    turn_tools.forget_think_notes()


def config(model, lean=False):
    return SimpleNamespace(model=model, lean=lean, coding=True)


def agent(mode="auto"):
    return SimpleNamespace(think_tool=mode, assist_small_max_b=16, assist_large_min_b=60)


# --------------------------------------------------------------------------- #
# The decision and the tool
# --------------------------------------------------------------------------- #

def test_auto_offers_the_tool_to_non_thinking_small_or_medium_models_outside_lean():
    services = SimpleNamespace(settings=None)
    assert think_tool_wanted(agent(), config(NO_THINKING), services) is True
    assert think_tool_wanted(agent(), config(THINKING), services) is False
    assert think_tool_wanted(agent(), config(LARGE), services) is False
    assert think_tool_wanted(agent(), config(NO_THINKING, lean=True), services) is False
    assert think_tool_wanted(agent("off"), config(NO_THINKING), services) is False
    assert think_tool_wanted(agent("on"), config(THINKING, lean=True), services) is True
    assert think_tool_wanted(agent(False), config(NO_THINKING), services) is False       # YAML bare off / on
    assert think_tool_wanted(agent(True), config(LARGE), services) is True
    # A turn whose tools were fitted to a small context (tool_fit): no definition added after the fit under auto
    assert think_tool_wanted(agent(), config(NO_THINKING), services, fitted=True) is False
    assert think_tool_wanted(agent("on"), config(NO_THINKING), services, fitted=True) is True


def test_the_tool_answers_noted_and_nothing_else():
    tool = ThinkTool()
    result = asyncio.run(tool.run({"thought": "The test fails because parse keeps the spaces."}, None))
    assert result.ok and result.output == THINK_RESULT
    assert not result.cards and not result.files and result.preview is None and not result.end_turn and not result.enable_tools
    assert asyncio.run(tool.run({}, None)).output == THINK_RESULT
    assert tool.read_only and tool.input_schema["required"] == ["thought"] and THINK_TOOL in turn_tools.CODE_MODE_EXCLUDED


# --------------------------------------------------------------------------- #
# Looping on it
# --------------------------------------------------------------------------- #

def test_repeated_thoughts_are_a_repetition_and_different_ones_are_not():
    guard = narration_repeats.NarrationRepeats()
    guard.observe_text("I will check how parse handles the spaces around the text before changing it.")
    guard.observe_thought("I will check how parse handles the spaces around the text before changing it.")
    assert guard.after_step() is None                   # the prose of a step may say what its thought says
    guard.observe_thought("I should check how parse handles the spaces around the text before changing it")
    assert guard.after_step() == narration_repeats.NOTE
    guard.observe_thought("Checking how parse handles the spaces around the text before changing it.")
    assert guard.after_step() == narration_repeats.STOP and "thought" in guard.events
    fresh = narration_repeats.NarrationRepeats()
    for thought in ("The cause is in parse: it does not strip the text it receives.",
                    "Now add a test for the empty string and for None before the fix.",
                    "Run the whole test module to confirm the fix did not break the rest."):
        fresh.observe_thought(thought)
        assert fresh.after_step() is None
    assert fresh.best_answer() == ""                    # thoughts never become the answer shown when a turn is stopped


def test_a_thought_is_not_progress_and_the_same_thought_twice_is_a_repeated_call():
    from engine.agents.loop.progress import ProgressMixin

    notes: list[str] = []
    loop = SimpleNamespace(_last_signature=None, _seen_calls=set(), _step_progress=False, recent_errors=[],
                           narration=narration_repeats.NarrationRepeats(), add_note=notes.append)
    thought = {"name": THINK_TOOL, "arguments": {"thought": "The bug is in parse: it keeps the surrounding spaces."}}
    ProgressMixin._record_progress(loop, thought, ToolResult(THINK_RESULT))
    assert loop._step_progress is False and loop.narration.thoughts == [thought["arguments"]["thought"]]
    ProgressMixin._record_progress(loop, {"name": "read_file", "arguments": {"path": "a.py"}}, ToolResult("text"))
    assert loop._step_progress is True
    same = {"name": THINK_TOOL, "arguments": {"thought": "Exactly the same thought, written again by the model."}}
    ProgressMixin._record_progress(loop, same, ToolResult(THINK_RESULT))
    assert loop.narration.after_step() is None
    ProgressMixin._record_progress(loop, same, ToolResult(THINK_RESULT))
    assert notes and "repeated EXACTLY the same action (think)" in notes[0]
    assert loop.narration.after_step() is None          # the repeated-call note was the warning
    ProgressMixin._record_progress(loop, same, ToolResult(THINK_RESULT))
    assert loop.narration.after_step() == narration_repeats.STOP


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def two_turns_with(services, project, model_info, scripts_1, scripts_2):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)

    async def get_model(name):
        return model_info if name == MODEL else None

    services.models.get = get_model

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        fake.scripts = list(scripts_1)
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=REQUEST,
                                                               model=MODEL, language="en", verification="off")))
        turn_1 = list(fake.requests)
        fake.scripts = list(scripts_2)
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"],
                                                                message="Now fix the bug in parse for empty text too.",
                                                                model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, turn_1, fake.requests[len(turn_1):], conversation["id"]

    return asyncio.run(scenario())


def noted(requests) -> int:
    return sum(THINK_NOTE in str(m.get("content")) for r in requests for m in r["messages"])


def test_offered_from_the_first_request_with_the_note_once_per_chat(services, tmp_path):
    assert services.settings.agent.think_tool == "auto"
    project = make_project(tmp_path)
    steps = [tool_call("read_file", path="pkg/lib.py"),
             tool_call(THINK_TOOL, thought="parse returns the text untouched: strip it, then run the tests."),
             {"message": {"content": "Done: parse must strip."}, "done": True}]
    later = [tool_call(THINK_TOOL, thought="Second turn: the empty text case."), {"message": {"content": "ok"}, "done": True}]
    first, second, turn_1, turn_2, _ = two_turns_with(services, project, CHAT_NO_THINKING, steps, later)
    assert_clean(first) and assert_clean(second)
    # From the FIRST request, one fixed schema in every request of the turn, and again in the next coding turn
    assert THINK_TOOL in names(turn_1[0]) and THINK_TOOL in names(turn_2[0])
    assert len({json.dumps(r["tools"], sort_keys=True) for r in turn_1}) == 1
    schema = next(t for t in turn_1[0]["tools"] if t["function"]["name"] == THINK_TOOL)
    assert schema["function"]["parameters"]["required"] == ["thought"]
    results = [m["content"] for m in turn_1[-1]["messages"] if m["role"] == "tool"]
    assert THINK_RESULT in results
    thought_results = [e for e in first if e["type"] == "tool_result" and e["name"] == THINK_TOOL]
    assert thought_results and all(e["output"] == THINK_RESULT and not e["attachments"] for e in thought_results)   # never a card
    # The note: once, with the first request that offers the tool; the second turn adds no new one
    assert noted([turn_1[0]]) == 1
    second_turn_messages = turn_2[0]["messages"][len(turn_1[-1]["messages"]):]
    assert not any(THINK_NOTE in str(m.get("content")) for m in second_turn_messages)
    assert services.permissions.policy_for(THINK_TOOL) == "auto"


@pytest.mark.parametrize("model_info, mode", [(CHAT_THINKING, "auto"), (CHAT_NO_THINKING, "off")])
def test_absent_for_a_thinking_model_or_off_and_byte_identical_to_no_hook(services, tmp_path, monkeypatch, model_info,
                                                                          mode, frozen_clock):
    services.settings.agent.think_tool = mode
    project = make_project(tmp_path)
    steps = [tool_call("read_file", path="pkg/lib.py"), {"message": {"content": "Looked."}, "done": True}]
    first, second, turn_1, turn_2, chat_a = two_turns_with(services, project, model_info, steps, [])
    assert_clean(first) and assert_clean(second)
    assert all(THINK_TOOL not in names(r) for r in turn_1 + turn_2) and noted(turn_1 + turn_2) == 0
    monkeypatch.setattr(turn_tools, "offer_turn_tools", lambda loop: None)
    _, _, again_1, again_2, chat_b = two_turns_with(services, project, model_info, steps, [])
    assert [r["tools"] for r in again_1 + again_2] == [r["tools"] for r in turn_1 + turn_2]
    assert len(again_1 + again_2) == len(turn_1 + turn_2)
    for left, right in zip(stable_view(again_1 + again_2, chat_b), stable_view(turn_1 + turn_2, chat_a)):
        assert left["messages"] == right["messages"]


@pytest.mark.parametrize("name", ["update_todos", "update_working_memory", "editor_context", "git_status"])
def test_bookkeeping_is_not_progress(name):
    """G39: m03 made 6 such calls in 8 steps and never reached the stuck stop."""
    from engine.agents.loop.progress import ProgressMixin

    loop = SimpleNamespace(_last_signature=None, _seen_calls=set(), _step_progress=False, recent_errors=[],
                           add_note=lambda note: None)
    ProgressMixin._record_progress(loop, {"name": name, "arguments": {}}, ToolResult("ok"))
    assert loop._step_progress is False


def test_a_red_run_that_moved_is_no_repeated_failure():
    """G25: "reflect before retrying" fired on any second red run, also when the failing set shrank (m03, TDD)."""
    from engine.agents.loop.progress import ProgressMixin

    notes: list[str] = []
    loop = SimpleNamespace(_consecutive_failures={}, _config=SimpleNamespace(coding=True), add_note=notes.append,
                           _failing_tests_moved=lambda result: ProgressMixin._failing_tests_moved(loop, result))

    def red(*failing):
        result = ToolResult("red", ok=False)
        result.test_record = SimpleNamespace(failing=lambda: list(failing))
        ProgressMixin._track_failures(loop, "run_tests", result)

    red("a", "b", "c")
    red("a", "b")
    red("a")
    red("a")
    assert notes == []
    red("a")
    assert len(notes) == 1 and "Reflect before retrying" in notes[0]


def test_the_reviewer_still_gets_the_test_command():
    """G33: the command left run_tests' output; the review layer reads it from the loop."""
    from engine.agents.review.evidence_port import collect_evidence

    loop = SimpleNamespace(tool_log=[("run_tests", True)], tool_outputs=["Tests (pytest): ALL PASSED - 1 passed, 0 failed, "
                                                                         "0 errors, 0 skipped"],
                           last_test_command="python -m pytest -q")
    assert collect_evidence(loop, verification=False).test_command == "python -m pytest -q"


def test_a_red_run_after_an_edit_is_not_a_failing_tool():
    """Rematch traces: "this tool failed 3 times, another dedicated tool, a different library" under red tests that
    had just measured an edit (30 runs); without an edit in between the warning stays."""
    from engine.agents.loop.progress import ProgressMixin

    def third_red(edited: bool) -> str:
        loop = SimpleNamespace(_consecutive_failures={"run_tests": 2}, _config=SimpleNamespace(coding=True),
                               add_note=lambda note: None, modified_files=["a.py"], tests_after_last_edit=not edited,
                               _failing_tests_moved=lambda result: False)
        loop._red_after_edit = lambda name, result: ProgressMixin._red_after_edit(loop, name, result)
        result = ToolResult("red", ok=False)
        result.test_record = SimpleNamespace(failing=lambda: ["a"])
        ProgressMixin._track_failures(loop, "run_tests", result)
        return result.output

    assert "failed 3 times" not in third_red(edited=True)
    assert "failed 3 times" in third_red(edited=False)


def test_a_read_of_a_file_after_a_change_is_progress_again():
    """21 of the 41 recorded "no progress" resets fell on a step that read a file changed since the last read."""
    from engine.agents.loop.progress import ProgressMixin

    loop = SimpleNamespace(_last_signature=None, _seen_calls=set(), _step_progress=False, recent_errors=[],
                           add_note=lambda note: None)

    def progress(name, **arguments) -> bool:
        loop._step_progress = False
        ProgressMixin._record_progress(loop, {"name": name, "arguments": arguments}, ToolResult("ok"))
        return loop._step_progress

    assert progress("read_file", path="a.py") and progress("edit_file", path="a.py", new_text="x")
    assert progress("read_file", path="a.py")                     # its content is new
    assert not progress("read_file", path="a.py")                 # the same again is not
    assert not progress("edit_file", path="a.py", new_text="x")   # neither is the same edit
