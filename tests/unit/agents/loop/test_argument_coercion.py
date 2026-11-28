"""
Central argument coercion (engine/agents/tool_call_repair.coerce_arguments, applied by the agent loop before a call
runs): small models give a string for an array, "5" for an integer, "false" for a boolean.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY, coerce_arguments, coerce_value
from engine.tools.framework.base import Tool, ToolResult


def test_string_for_array_becomes_one_item_list_never_its_letters():
    schema = {"type": "array", "items": {"type": "string"}}
    assert coerce_value("notes.txt", schema) == ["notes.txt"]
    assert coerce_value('["a.txt", "b.txt"]', schema) == ["a.txt", "b.txt"]
    assert coerce_value("   ", schema) == []
    assert coerce_value("[not json", schema) == ["[not json"]
    assert coerce_value(["x"], schema) == ["x"]


def test_scalars_and_items():
    assert coerce_value("12", {"type": "integer"}) == 12
    assert coerce_value(" -3 ", {"type": "integer"}) == -3
    assert coerce_value("4.0", {"type": "integer"}) == 4
    assert coerce_value(4.0, {"type": "integer"}) == 4
    assert coerce_value("4.5", {"type": "integer"}) == "4.5"          # not convertible: the tool explains
    assert coerce_value("2.5", {"type": "number"}) == 2.5
    assert coerce_value("1e3", {"type": "number"}) == 1000.0
    assert coerce_value("TRUE", {"type": "boolean"}) is True
    assert coerce_value("false", {"type": "boolean"}) is False
    assert coerce_value("maybe", {"type": "boolean"}) == "maybe"
    assert coerce_value(42, {"type": "string"}) == "42"
    assert coerce_value(True, {"type": "integer"}) is True            # a boolean is never turned into a number
    assert coerce_value('{"a": 1}', {"type": "object"}) == {"a": 1}
    assert coerce_value(["1", "2"], {"type": "array", "items": {"type": "integer"}}) == [1, 2]
    assert coerce_value("7", {"type": "array", "items": {"type": "integer"}}) == [7]
    assert coerce_value(7, {"type": "array", "items": {"type": "integer"}}) == [7]
    assert coerce_value("x", {"type": ["string", "array"]}) == "x"     # already fits
    huge = "9" * 5000                                                  # beyond Python's int digit limit
    assert coerce_arguments({"n": huge}, {"properties": {"n": {"type": "integer"}}}) == ({"n": huge}, [])


def test_arguments_never_modified_and_same_object_when_nothing_changes():
    schema = {"type": "object", "properties": {"paths": {"type": "array", "items": {"type": "string"}},
                                               "count": {"type": "integer"}}}
    original = {"paths": "a.py", "count": "3", "unknown": "x"}
    coerced, changed = coerce_arguments(original, schema)
    assert coerced == {"paths": ["a.py"], "count": 3, "unknown": "x"}
    assert sorted(changed) == ["count", "paths"]
    assert original == {"paths": "a.py", "count": "3", "unknown": "x"}
    clean = {"paths": ["a.py"], "count": 3}
    assert coerce_arguments(clean, schema) == (clean, [])
    assert coerce_arguments(clean, schema)[0] is clean
    invalid = {INVALID_ARGUMENTS_KEY: "{oops"}
    assert coerce_arguments(invalid, schema) == (invalid, [])
    assert coerce_arguments({"a": 1}, None) == ({"a": 1}, [])


def test_real_tool_schemas():
    """The real schemas of several tools: the values reach them in the declared types."""
    from engine.tools.files.files import ReadFileTool
    from engine.tools.git.git import GitCommitTool, GitLogTool
    from engine.tools.media.speakers import SpeakersTool

    args, _ = coerce_arguments({"path": "a.py", "start_line": "10", "max_lines": "50"}, ReadFileTool.input_schema)
    assert args["start_line"] == 10 and args["max_lines"] == 50
    # "false" was truthy: add_all would have staged every file
    args, _ = coerce_arguments({"repo": "/r", "message": "m", "add_all": "false"}, GitCommitTool.input_schema)
    assert args["add_all"] is False
    args, _ = coerce_arguments({"repo": "/r", "count": "5"}, GitLogTool.input_schema)
    assert args["count"] == 5
    args, _ = coerce_arguments({"action": "anonymize", "extra_names": "Mario Rossi", "formats": "srt",
                                "num_speakers": "2"}, SpeakersTool.input_schema)
    assert args["extra_names"] == ["Mario Rossi"] and args["formats"] == ["srt"] and args["num_speakers"] == 2


class RecordingTool(Tool):
    name = "pick_files"
    description = "records its arguments"
    input_schema = {"type": "object", "properties": {"files": {"type": "array", "items": {"type": "string"}},
                                                   "limit": {"type": "integer"}, "verbose": {"type": "boolean"}}}
    read_only = True

    def __init__(self):
        self.seen = []

    async def run(self, arguments, context):
        self.seen.append(arguments)
        return ToolResult(output="ok")


def test_agent_loop_coerces_before_the_tool_runs_and_keeps_the_history_as_written(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)

    async def prompt():
        return "system"

    tool = RecordingTool()
    services.permissions.set_policy(tool.name, "auto")           # no dialog: the call runs at once
    loop = AgentLoop(services, AgentConfig(model=model, tools=[tool]), EphemeralTranscript("task", 4096), context, prompt)
    written = {"files": "report.md", "limit": "3", "verbose": "true"}
    call = {"id": "c1", "name": "pick_files", "arguments": written}
    events = []
    loop._trace.event = lambda kind, text="", problem=True, **data: events.append((kind, text, problem, data))
    asyncio.run(loop._execute_tool_calls([call]))
    assert tool.seen == [{"files": ["report.md"], "limit": 3, "verbose": True}]
    assert written == {"files": "report.md", "limit": "3", "verbose": "true"}     # the model's own call untouched
    coercions = [e for e in events if e[0] == "argument_coercion"]
    assert coercions and coercions[0][2] is False and coercions[0][3]["tool"] == "pick_files"


class StrictTool(RecordingTool):
    name = "pick_one"
    input_schema = {"type": "object", "properties": {"limit": {"type": "integer"},
                                                     "mode": {"type": "string", "enum": ["fast", "slow"]}},
                    "required": ["limit"]}


def _loop(services, tool):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    async def prompt():
        return "system"

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    model = SimpleNamespace(name="m", has_tools=True, has_thinking=False, has_vision=False)
    services.permissions.set_policy(tool.name, "auto")
    return AgentLoop(services, AgentConfig(model=model, tools=[tool]), EphemeralTranscript("task", 4096), context, prompt)


def test_strict_validation_refuses_before_the_tool_runs_and_report_mode_lets_it_run(services, monkeypatch):
    from engine.agents.loop.argument_check import argument_refusal
    from engine.tools.framework.base import ERROR_INVALID_INPUT

    tool = StrictTool()
    loop = _loop(services, tool)
    assert services.settings.agent.tool_argument_validation == "strict"
    asyncio.run(loop._execute_tool_calls([{"id": "c1", "name": "pick_one", "arguments": {"mode": "FAST"}}]))
    assert tool.seen == []                                             # refused: the tool never ran
    # a call that did not pass through the loop's preparation (the MCP server's direct calls) is checked too
    result, denied = asyncio.run(loop._run_tool_safely({"id": "c2", "name": "pick_one", "arguments": {"limit": "x"}}))
    assert not result.ok and not denied and result.error_kind == ERROR_INVALID_INPUT
    assert result.output == ("ERROR: invalid arguments for pick_one: `limit` must be integer (got string). Expected "
                             "arguments {limit*: integer, mode?: fast|slow}. Fix the arguments and repeat the call.")
    asyncio.run(loop._execute_tool_calls([{"id": "c3", "name": "pick_one", "arguments": {"limit": "2", "mode": "Slow"}}]))
    assert tool.seen == [{"limit": 2, "mode": "slow"}]                 # the strict normalisation: enum case
    monkeypatch.setattr(services.settings.agent, "tool_argument_validation", "report")
    assert argument_refusal(loop, tool, {"id": "c4", "arguments": {"mode": "x"}}) is None
    asyncio.run(loop._execute_tool_calls([{"id": "c5", "name": "pick_one", "arguments": {"mode": "x"}}]))
    assert tool.seen[-1] == {"mode": "x"}                              # report: the tool runs and decides, as before
