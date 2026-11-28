"""
Performance round, loop items:
  - task-state compaction always yields a summary (agent.compaction_structured): a JSON-schema answer rendered into
    the six sections, and a summary built from the tool log when the model fails or answers nothing;
  - the "answer cut" reminder only on a real output-limit stop (agent.truncation_nudge_length_only);
  - the reviewer gets the test evidence as current and runs run_tests once (agent.review_single_test_run);
  - read_file(paths=[...]) reads several files in one read-only call (agent.read_file_multi_path).
Every setting off = the old behaviour (the old tests keep passing with it off).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.unit.agents.loop.test_agent_robustness import FakeOllama, fill_history, harness, run_turn  # noqa: E402,F401

from engine.agents.loop.task_state_compactor import (  # noqa: E402
    COMPACTION_PROMPT, FALLBACK_TITLE, STATE_SCHEMA, STRUCTURED_SUFFIX, TASK_STATE_LABEL, fallback_summary, render_state,
    structured_text, tool_log_lines,
)
from engine.agents.loop.common import TRUNCATION_NUDGE, truncation_nudge_due  # noqa: E402
from engine.tools.files.files import ReadFileTool  # noqa: E402
from engine.tools.framework.tool_variants import sync_tool_variants  # noqa: E402

REQUEST = "Read all the files of the project and explain them."


class FormatOllama(FakeOllama):
    """The real client's signature: chat_usage / chat accept `format` (the JSON schema of the structured mode)."""

    def __init__(self):
        super().__init__()
        self.formats: list = []

    async def chat(self, model, messages, tools=None, think=None, options=None, format=None):
        self.formats.append(format)
        return await super().chat(model, messages, tools=tools, think=think, options=options)


def task_states(h) -> list[str]:
    return [m["content"] for r in h.fake.requests for m in r["messages"] if TASK_STATE_LABEL in (m.get("content") or "")]


# --------------------------------------------------------------------------- #
# Compaction
# --------------------------------------------------------------------------- #

def test_structured_compaction_sends_the_schema_and_renders_the_sections(harness):
    h = harness
    h.fake = h.services.ollama = FormatOllama()
    answer = {"goal": "explain every file of the project", "files": "file_2.py, file_3.py", "commands": "none",
              "decisions": "read in order", "pending": "read the remaining files", "reread": "file_2.py"}
    h.fake.side_answer = {"content": json.dumps(answer)}
    fill_history(h)
    loop, final = asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert final.startswith("Done") and loop.compactions >= 1
    assert h.fake.formats and all(fmt == STATE_SCHEMA for fmt in h.fake.formats)
    assert h.fake.side_requests[0]["messages"][-1]["content"] == COMPACTION_PROMPT + STRUCTURED_SUFFIX
    state = task_states(h)[0]
    # the Goal section is the request word for word, whatever the model wrote there (live 2026-10-31)
    goal = next(line for line in state.split("\n") if line.startswith("1. Goal and constraints:"))
    assert "word for word" in goal and goal.endswith(REQUEST)
    assert "explain every file of the project" not in state
    assert "5. Pending steps: read the remaining files" in state and "{" not in state


def test_failed_compaction_uses_the_tool_log_summary(harness):
    h = harness
    fill_history(h)
    h.fake.side_answer = RuntimeError("model tried to call a tool: XML parse error")
    loop, final = asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert final.startswith("Done") and loop.compactions >= 1 and len(h.executed) == 30
    state = task_states(h)[0]
    assert FALLBACK_TITLE in state and REQUEST in state
    assert "read_file(file_" in state and "-> ok" in state


def test_empty_or_short_answer_never_leaves_an_empty_state(harness):
    h = harness
    fill_history(h)
    h.fake.side_answer = {"content": ""}
    loop, _ = asyncio.run(run_turn(h, REQUEST, tool_steps=12))
    assert loop.compactions >= 1 and all(FALLBACK_TITLE in state for state in task_states(h))


def test_off_sends_exactly_the_old_request(harness):
    h = harness
    h.fake = h.services.ollama = FormatOllama()
    h.services.settings.agent.compaction_structured = False
    fill_history(h)
    asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert h.fake.formats and all(fmt is None for fmt in h.fake.formats)
    assert all(r["messages"][-1]["content"] == COMPACTION_PROMPT for r in h.fake.side_requests)


def coding_turn(monkeypatch):
    """run_turn as a coding turn (AgentConfig.coding=True)."""
    from engine.agents.loop import agent_loop

    original = agent_loop.AgentConfig

    def config(*args, **kwargs):
        kwargs.setdefault("coding", True)
        return original(*args, **kwargs)

    monkeypatch.setattr(agent_loop, "AgentConfig", config)


def test_compaction_mode_values():
    from engine.agents.loop.task_state_compactor import compaction_mode
    assert compaction_mode(True) == compaction_mode("on") == compaction_mode("anything") == "structured"
    assert compaction_mode(False) == compaction_mode("off") == compaction_mode("false") == "off"
    assert compaction_mode("deterministic") == compaction_mode(" Deterministic ") == "deterministic"
    assert compaction_mode("deterministic+model") == "deterministic"      # the model part runs only after the turn


def test_deterministic_compaction_of_a_coding_turn_calls_no_model(harness, monkeypatch):
    from engine.agents.loop.task_state_compactor import DETERMINISTIC_TITLE
    h = harness
    h.fake = h.services.ollama = FormatOllama()
    h.services.settings.agent.compaction_structured = "deterministic"
    coding_turn(monkeypatch)
    fill_history(h)
    loop, final = asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert loop._config.coding and final.startswith("Done") and loop.compactions >= 1
    assert not h.fake.side_requests                       # no summary request to the model
    states = task_states(h)
    assert states and all(DETERMINISTIC_TITLE in state and REQUEST in state for state in states)
    assert "read_file(file_" in states[0]


def test_deterministic_task_state_keeps_the_decisions_and_their_reasons(harness, monkeypatch):
    """agent.compaction_decisions: the constraint and the root cause of the window reach the mid-turn task state."""
    h = harness
    h.fake = h.services.ollama = FormatOllama()
    h.services.settings.agent.compaction_structured = "deterministic"
    h.services.settings.agent.compaction_decisions = True
    coding_turn(monkeypatch)
    fill_history(h)
    constraint = "Keep every file read-only except file_3.py, and no new dependency."
    cause = "Root cause: file_3.py:12 reads the config before it is written."
    h.services.conversations.add_message(h.conversation_id, "user", constraint)
    h.services.conversations.add_message(h.conversation_id, "assistant", cause)
    loop, _ = asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert loop.compactions >= 1 and not h.fake.side_requests
    decided = task_states(h)[0].split("4. Decisions taken", 1)[1].split("\n5. ", 1)[0]
    assert constraint in decided and cause in decided and REQUEST not in decided
    h.services.settings.agent.compaction_decisions = False          # off: the section as before
    assert loop._decision_lines([{"role": "user", "content": constraint}], "") == []


def test_deterministic_mode_keeps_the_model_summary_outside_coding_turns(harness):
    h = harness
    h.fake = h.services.ollama = FormatOllama()
    h.services.settings.agent.compaction_structured = "deterministic"
    fill_history(h)
    loop, _ = asyncio.run(run_turn(h, REQUEST, tool_steps=30))
    assert loop.compactions >= 1 and h.fake.side_requests
    assert h.fake.formats and all(fmt == STATE_SCHEMA for fmt in h.fake.formats)


def test_fallback_summary_reads_calls_results_and_state():
    messages = [
        {"role": "user", "content": "Fix the date parser"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "parsing.py"}}},
            {"function": {"name": "run_tests", "arguments": "{\"target\": \"tests/test_parsing.py\"}"}}]},
        {"role": "tool", "content": "1  def parse(text):", "tool_name": "read_file"},
        {"role": "tool", "content": "Exit code: 1\nAssertionError: 2026-13-01 accepted\n", "tool_name": "run_tests"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "edit_file", "arguments": {}}}]},
    ]
    assert tool_log_lines(messages) == [
        "read_file(parsing.py) -> ok",
        "run_tests(tests/test_parsing.py) -> FAILED: Exit code: 1",
        "edit_file() -> (no result yet)",
    ]
    text = fallback_summary("", messages, [Path("parsing.py")], False, ["AssertionError: 2026-13-01 accepted"],
                            ["edit parsing.py: month check -> tests still failing"])
    assert "1. Goal and constraints: Fix the date parser" in text
    assert "edited: parsing.py" in text and "inspected: parsing.py" in text
    assert "last test run FAILED" in text and "month check" in text
    assert fallback_summary("", []).startswith(FALLBACK_TITLE) and "no tool call yet" in fallback_summary("", [])


def test_structured_text_accepts_json_and_falls_back_to_text():
    assert structured_text('{"goal": "g", "pending": ["a", "b"]}') == "1. Goal and constraints: g\n5. Pending steps: a; b"
    assert structured_text("Goal: plain text") == "Goal: plain text"
    assert render_state({}) == ""


# --------------------------------------------------------------------------- #
# Truncation reminder
# --------------------------------------------------------------------------- #

def test_nudge_rule():
    assert not truncation_nudge_due("Here is the list:\n1. PINEAPPLE", "stop")
    assert not truncation_nudge_due("The fruits are apples, pears and", "stop")      # no length stop: accepted
    assert truncation_nudge_due("The fruits are apples, pears and", "length")
    assert truncation_nudge_due("Now I will read the configuration:", "stop")          # announced, not done
    assert not truncation_nudge_due("", "length")                                      # the empty-answer note instead
    assert truncation_nudge_due("Here is the list:\n1. PINEAPPLE", "stop", length_only=False)   # the old heuristic


def nudges(h) -> int:
    return sum(TRUNCATION_NUDGE in (m.get("content") or "") for m in h.fake.requests[-1]["messages"])


def test_loop_nudges_only_on_a_length_stop(harness):
    h = harness
    h.fake.script = [({"content": "The answer is:\n1. PINEAPPLE"}, {"done_reason": "stop"})]
    asyncio.run(run_turn(h, "Name a fruit.", tool_steps=0))
    assert len(h.fake.requests) == 1                                                  # accepted at once

    h.fake.requests.clear()
    h.fake.script = [({"content": "The fruits are apples, pears and"}, {"done_reason": "length"}),
                     ({"content": "The fruits are apples, pears and plums."}, {})]
    asyncio.run(run_turn(h, "Name three fruits.", tool_steps=0))
    assert len(h.fake.requests) == 2 and nudges(h) == 1


def test_loop_off_keeps_the_old_heuristic(harness):
    h = harness
    h.services.settings.agent.truncation_nudge_length_only = False
    h.fake.script = [({"content": "The answer is:\n1. PINEAPPLE"}, {"done_reason": "stop"}),
                     ({"content": "The answer is: PINEAPPLE."}, {})]
    asyncio.run(run_turn(h, "Name a fruit.", tool_steps=0))
    assert len(h.fake.requests) == 2 and nudges(h) == 1


# --------------------------------------------------------------------------- #
# Reviewer
# --------------------------------------------------------------------------- #

def test_single_test_run_never_runs_twice():
    from engine.agents.review.reviewer import REPEATED_TEST_RUN, single_test_run
    from engine.tools.framework.base import ToolResult

    runs = []

    class RunTests:
        name, read_only = "run_tests", False

        async def run(self, arguments, context):
            runs.append(arguments)
            return ToolResult("Tests (pytest): ALL PASSED - 3 passed, 0 failed, 0 errors, 0 skipped")

    original = RunTests()
    clone = single_test_run(original)
    first = asyncio.run(clone.run({"target": "tests"}, None))
    second = asyncio.run(clone.run({}, None))
    assert "ALL PASSED" in first.output and second.output == REPEATED_TEST_RUN and second.ok
    assert runs == [{"target": "tests"}]
    assert asyncio.run(original.run({}, None)).ok and len(runs) == 2                # the registry's tool is untouched


def review_context(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id="review", model_name="coder:30b", services=services, emit=emit)


def test_review_session_brief_and_tools(services):
    from engine.agents.review.reviewer import SINGLE_TEST_RUN_NOTE, AgentReviewSession
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name="coder:30b", capabilities=["tools"], context_length=16384)
    session = AgentReviewSession(review_context(services), model, steps=8)
    briefs = []

    class Loop:
        async def run(self):
            return '{"summary": "ok", "findings": []}'

    def build(task):
        briefs.append(task)
        return Loop()

    session._build_loop = build
    asyncio.run(session.start("## User's request\nfix it"))
    assert briefs[-1].endswith(SINGLE_TEST_RUN_NOTE)
    del session._build_loop
    loop = session._build_loop("task")
    assert loop._tools["run_tests"] is not services.tools.get("run_tests")
    assert loop._tools["read_file"] is services.tools.get("read_file")

    services.settings.agent.review_single_test_run = False                         # off: as before
    session = AgentReviewSession(review_context(services), model, steps=8)
    session._build_loop = build
    asyncio.run(session.start("## User's request\nfix it"))
    assert briefs[-1] == "## User's request\nfix it"
    del session._build_loop
    # The wrong-target correction (agent.review_target_corrections, reviewer.target_checked) still wraps the tool...
    assert session._build_loop("task")._tools["run_tests"] is not services.tools.get("run_tests")
    services.settings.agent.review_target_corrections = 0                          # ...0 = the tool as it is
    assert session._build_loop("task")._tools["run_tests"] is services.tools.get("run_tests")


# --------------------------------------------------------------------------- #
# Multi-path read_file
# --------------------------------------------------------------------------- #

def file_context(services, root: Path):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id="reads", model_name="m", services=services, emit=emit, project_root=root)


def test_read_file_schema_off_is_byte_identical(services):
    original = json.dumps(ReadFileTool().schema(), sort_keys=True)
    tool = services.tools.get("read_file")
    services.settings.agent.read_file_multi_path = False
    sync_tool_variants(services)
    assert json.dumps(tool.schema(), sort_keys=True) == original
    services.settings.agent.read_file_multi_path = True
    sync_tool_variants(services)
    on = tool.schema()["function"]["parameters"]
    assert set(on["properties"]) - set(ReadFileTool.input_schema["properties"]) == {"paths"}
    assert on["required"] == ["path"]                                                 # a single path still works
    assert len(json.dumps(tool.schema())) - len(original) < 200


def test_read_file_reads_several_files_in_one_call(services, tmp_path):
    (tmp_path / "a.py").write_text("A = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("B = 2\n", encoding="utf-8")
    context = file_context(services, tmp_path)
    single = asyncio.run(ReadFileTool().run({"path": "a.py"}, context))
    tool = ReadFileTool()
    tool.set_multi_path(True)
    assert asyncio.run(tool.run({"path": "a.py"}, context)).output == single.output     # one path: as before
    both = asyncio.run(tool.run({"path": "a.py", "paths": ["b.py", "a.py", "missing.py"]}, context))
    assert both.ok
    assert both.output.index("===== a.py =====") < both.output.index("===== b.py =====")
    assert "A = 1" in both.output and "B = 2" in both.output and both.output.count("===== a.py") == 1
    assert "===== missing.py =====\nERROR:" in both.output
    assert {p.name for p in tool.target_paths({"path": "a.py", "paths": ["b.py"]}, context)} == {"a.py", "b.py"}
    none = asyncio.run(tool.run({"path": "missing.py", "paths": ["gone.py"]}, context))
    assert not none.ok
    # Every file goes through the sensitive-path confirmation
    assert tool.requires_confirmation({"path": "a.py", "paths": ["~/.ssh/id_rsa"]}, context)
    assert not tool.requires_confirmation({"path": "a.py", "paths": ["b.py"]}, context)


def test_read_file_paths_ignored_when_off(services, tmp_path):
    (tmp_path / "a.py").write_text("A = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("B = 2\n", encoding="utf-8")
    context = file_context(services, tmp_path)
    result = asyncio.run(ReadFileTool().run({"path": "a.py", "paths": ["b.py"]}, context))
    assert "A = 1" in result.output and "B = 2" not in result.output and "=====" not in result.output


def test_sync_ignores_a_registry_without_the_tools():
    sync_tool_variants(SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace()),
                                       tools=SimpleNamespace(get=lambda name: None)))
    sync_tool_variants(SimpleNamespace())
