"""
AR-3: one normalised argument dict for validation AND execution (engine/tools/framework/arguments.py, validation.py,
engine/agents/loop/argument_check.py). What the strict check validates is what tool.run receives, through the agent
loop and through the MCP server's run_call: absent and null optional arguments, required nulls, nulls a schema allows,
schema defaults (never injected), string -> integer coercion, enum case, nested args.* and lists of objects. Report
mode keeps the nulls as written; the model's own call is never modified.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_server
from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.base import ERROR_INVALID_INPUT, Tool, ToolResult
from engine.tools.framework.operations import OperationSpec, operations_input_schema
from engine.tools.framework.validation import without_optional_nulls

ROWS = {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"},
                                                                     "weight": {"type": "number"}},
                                    "required": ["name"]}}


class Recording(Tool):
    name = "recording"
    description = "Records the arguments it runs with."
    read_only = True
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string"},
        "limit": {"type": "integer", "default": 20},
        "note": {"type": ["string", "null"]},
        "mode": {"type": "string", "enum": ["fast", "slow"]},
        "rows": ROWS}, "required": ["path"]}

    def __init__(self):
        self.seen = []

    async def run(self, arguments, context):
        self.seen.append(copy.deepcopy(arguments))
        return ToolResult("ok")


class Catalogue(Recording):
    name = "catalogue"
    operations = {"beam": OperationSpec("A beam", {"type": "object", "properties": {
        "alpha": {"type": "integer"}, "length": {"type": "number"}, "rows": ROWS}, "required": ["length"]})}
    input_schema = operations_input_schema(operations, tool_name="catalogue")


CASES = [
    ({"path": "x"}, {"path": "x"}),                                          # absent: nothing added
    ({"path": "x", "limit": None}, {"path": "x"}),                           # optional null: left out
    ({"path": "x", "note": None}, {"path": "x", "note": None}),              # null the schema allows: kept
    ({"path": "x", "limit": "7"}, {"path": "x", "limit": 7}),                # string -> integer
    ({"path": "x", "mode": " Slow "}, {"path": "x", "mode": "slow"}),        # enum case
    ({"path": "x", "rows": [{"name": "a", "weight": None}, {"name": "b", "weight": "2"}]},
     {"path": "x", "rows": [{"name": "a"}, {"name": "b", "weight": 2}]}),    # lists of objects
]
NESTED = [
    ({"operation": "beam", "args": {"alpha": None, "length": "3"}},
     {"operation": "beam", "args": {"length": 3}}),                          # nested args.*: the null never runs
    ({"operation": "Beam", "args": {"length": 1, "rows": [{"name": "r", "weight": None}]}},
     {"operation": "beam", "args": {"length": 1, "rows": [{"name": "r"}]}}),
]


def test_the_validated_dict_is_the_executed_dict_and_the_input_is_never_modified():
    tool = Recording()
    for given, expected in CASES:
        written = copy.deepcopy(given)
        check = check_arguments(given, tool.input_schema, strict=True, tool=tool)
        assert check.violations == [] and check.arguments == expected
        assert given == written                                              # a copy: the history stays as written
    assert check_arguments({"path": "x", "limit": None}, tool.input_schema, strict=True).dropped == ["limit"]
    clean = {"path": "x", "limit": 3}
    assert check_arguments(clean, tool.input_schema, strict=True).arguments is clean
    rows = {"rows": [{"name": "a", "weight": None}]}
    assert check_arguments({"path": "x", **rows}, tool.input_schema, strict=True).dropped == ["rows[0].weight"]


def test_required_nulls_are_refused_and_report_mode_keeps_nulls_as_written():
    tool = Recording()
    refused = check_arguments({"path": None}, tool.input_schema, strict=True)
    assert refused.violations == ["`path` must be string (got null)"]
    nested = check_arguments({"operation": "beam", "args": {"length": None}}, Catalogue().input_schema, strict=True,
                             tool=Catalogue())
    assert nested.violations == ["`args.length` must be number (got null)"]
    written = {"path": "x", "limit": None}
    report = check_arguments(written, tool.input_schema)
    assert report.arguments is written and report.arguments == {"path": "x", "limit": None}


def test_without_optional_nulls_rules():
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": False}
    assert without_optional_nulls({"a": None, "b": None}, schema) == {}             # unknown under false: left out
    assert without_optional_nulls({"b": None}, {"type": "object", "properties": {}}) == {"b": None}   # accepted
    assert without_optional_nulls({"b": None}, {"type": "object", "additionalProperties": {"type": "string"}}) == {}
    assert without_optional_nulls({"a": None}, {"properties": {"a": {"enum": ["x", None]}}}) == {"a": None}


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


@pytest.mark.parametrize("tool_class, cases", [(Recording, CASES), (Catalogue, NESTED)])
def test_the_loop_runs_the_tool_with_the_normalised_dict(services, tool_class, cases):
    tool = tool_class()
    loop = _loop(services, tool)
    for index, (given, expected) in enumerate(cases):
        written = copy.deepcopy(given)
        asyncio.run(loop._execute_tool_calls([{"id": f"c{index}", "name": tool.name, "arguments": given}]))
        assert tool.seen[-1] == expected
        assert given == written                                              # the model's call untouched
    # a call that skipped the loop's preparation (_run_tool_safely alone) gets the same dict
    result, _ = asyncio.run(loop._run_tool_safely({"id": "direct", "name": tool.name, "arguments": cases[0][0]}))
    assert result.ok and tool.seen[-1] == cases[0][1]


def test_report_mode_runs_the_nulls_as_written(services, monkeypatch):
    tool = Recording()
    loop = _loop(services, tool)
    monkeypatch.setattr(services.settings.agent, "tool_argument_validation", "report")
    asyncio.run(loop._execute_tool_calls([{"id": "r1", "name": tool.name, "arguments": {"path": "x", "limit": None}}]))
    assert tool.seen == [{"path": "x", "limit": None}]


@pytest.mark.parametrize("tool_class, cases", [(Recording, CASES), (Catalogue, NESTED)])
def test_mcp_run_call_runs_the_tool_with_the_normalised_dict(services, monkeypatch, tool_class, cases):
    tool = tool_class()
    monkeypatch.setattr(mcp_server, "exposed_tools", lambda _services, **_: {tool.name: tool})
    services.permissions.set_policy(tool.name, "auto")
    conversation = services.conversations.create_conversation()

    async def emit(event):
        return None

    for given, expected in cases:
        written = copy.deepcopy(given)
        result = asyncio.run(mcp_server.run_call(services, conversation, None, tool.name, given, emit))
        assert result.ok, result.output
        assert tool.seen[-1] == expected and given == written
    refused = asyncio.run(mcp_server.run_call(services, conversation, None, tool.name, {"path": None}, emit))
    assert refused.error_kind == ERROR_INVALID_INPUT


def test_json_short_only_of_its_closing_brackets_is_closed():
    """create_midi's score (2026-10-18, the scan of 2026-10-25): '{..."tracks":[{... "notes":[{...}]}]' one "}" short."""
    import json

    from engine.tools.framework.arguments import closed_json, coerce_value

    score = '{"tempo":110,"tracks":[{"name":"Strings 2 (Architetti)","notes":[{"duration":2,"pitch":"D4"}]}]'
    assert json.loads(closed_json(score))["tracks"][0]["notes"][0]["pitch"] == "D4"
    assert coerce_value(score, {"type": "object"})["tempo"] == 110
    for broken in ('{"a":"cut', '{"a":1,', '{"a":1]', '{"a":1}', "plain text", ""):
        assert closed_json(broken) is None
    assert closed_json('{"s":"q\\"x"') == '{"s":"q\\"x"}'           # an escaped quote stays inside the string


def test_a_json_string_with_real_newlines_reaches_multi_edit_as_objects():
    """G34: both multi_edit calls of the v2 bench sent real newlines inside `edits` and were refused as 'must be object'."""
    from engine.tools.files.edit import MultiEditTool

    tool = MultiEditTool()
    edits = '[{"old_text": "def f():\n    pass", "new_text": "def f():\n    return 1"}]'
    check = check_arguments({"path": "a.py", "edits": edits}, tool.definition().input_schema, strict=True, tool=tool)
    assert check.violations == []
    assert check.arguments["edits"] == [{"old_text": "def f():\n    pass", "new_text": "def f():\n    return 1"}]
