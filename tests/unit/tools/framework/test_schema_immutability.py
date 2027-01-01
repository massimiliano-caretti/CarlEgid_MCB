"""
AR-7: schema immutability (engine/tools/framework/definition.py frozen_schema). A ToolDefinition holds its schemas
frozen once per declared dict: editing an exported schema (definition(), to_mcp(), schema()) raises and never changes
the tool's class or the next definition(); every descriptor's JSON is byte-identical to the one built from the plain
declaration; deliberate variants build new dicts; the validator cache is keyed by the frozen object.
"""

from __future__ import annotations

import copy
import json
import pickle

import pytest

from engine.tools.framework import validation
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.framework.definition import (
    EMPTY_INPUT_SCHEMA, FrozenList, FrozenSchema, ToolDefinition, freeze, frozen_schema, function_tool, thawed,
)
from engine.tools.framework.registry import ToolRegistry
from tests.support.registered_tools import unique_tools


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _plain_descriptor(tool: Tool) -> tuple[dict, dict]:
    """The MCP descriptor and the function-calling tool built from a PLAIN deep copy of the declaration (pre-AR-7)."""
    definition = tool.definition()
    mcp = {"name": definition.name}
    if definition.title:
        mcp["title"] = definition.title
    mcp["description"] = str(definition.description or "").strip()
    mcp["inputSchema"] = copy.deepcopy(dict(tool.input_schema))
    if definition.output_schema is not None:
        mcp["outputSchema"] = thawed(definition.output_schema)
    hints = definition.annotations.to_mcp() if definition.annotations is not None else {}
    if hints:
        mcp["annotations"] = hints
    wire = {"type": "function", "function": {"name": definition.name, "description": definition.description,
                                             "parameters": copy.deepcopy(dict(tool.input_schema))}}
    return mcp, wire


def _first_container(schema):
    """A nested dict and a nested list of a schema (to try to mutate), whichever exist."""
    found = {"dict": None, "list": None}

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, dict) and found["dict"] is None:
                    found["dict"] = item
                if isinstance(item, list) and found["list"] is None:
                    found["list"] = item
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(schema)
    return found["dict"], found["list"]


def test_every_registered_descriptor_is_frozen_and_byte_identical():
    tools = unique_tools()
    assert len(tools) > 400
    for name, tool in tools.items():
        before = _dumps(tool.input_schema)
        mcp, wire = _plain_descriptor(tool)
        exported = tool.definition().to_mcp()
        assert _dumps(exported) == _dumps(mcp), name                     # byte-identical before / after
        assert _dumps(tool.schema()) == _dumps(wire), name
        assert isinstance(exported["inputSchema"], FrozenSchema), name
        nested_dict, nested_list = _first_container(exported["inputSchema"])
        with pytest.raises(TypeError):
            exported["inputSchema"]["description"] = "changed"
        if nested_dict is not None:
            with pytest.raises(TypeError):
                nested_dict["description"] = "changed"
        if nested_list is not None:
            with pytest.raises(TypeError):
                nested_list.append("changed")
        assert _dumps(tool.input_schema) == before, name                  # the declaration untouched
        assert tool.definition().input_schema is tool.definition().input_schema, name


def test_the_reviewers_probe_cannot_change_a_class():
    from engine.tools.files.search import SearchCodeTool

    before = _dumps(SearchCodeTool.input_schema)
    properties = SearchCodeTool().definition().to_mcp()["inputSchema"]["properties"]
    first = next(iter(properties))
    with pytest.raises(TypeError):
        properties[first]["description"] = "edited by a client"
    with pytest.raises(TypeError):
        SearchCodeTool().schema()["function"]["parameters"]["properties"].pop(first)
    assert _dumps(SearchCodeTool.input_schema) == before
    assert _dumps(SearchCodeTool().definition().input_schema) == before


def test_every_write_is_refused_and_copies_are_plain():
    frozen = freeze({"type": "object", "properties": {"a": {"enum": ["x", "y"]}}, "required": ["a"]})
    enum = frozen["properties"]["a"]["enum"]
    assert isinstance(frozen, dict) and isinstance(enum, list) and isinstance(enum, FrozenList)
    for write in (lambda: frozen.update(b=1), lambda: frozen.setdefault("b", 1), lambda: frozen.pop("type"),
                  lambda: frozen.popitem(), lambda: frozen.clear(), lambda: frozen.__delitem__("type"),
                  lambda: frozen.__ior__({"b": 1}), lambda: enum.append("z"), lambda: enum.extend(["z"]),
                  lambda: enum.insert(0, "z"), lambda: enum.remove("x"), lambda: enum.pop(), lambda: enum.clear(),
                  lambda: enum.sort(), lambda: enum.reverse(), lambda: enum.__setitem__(0, "z"),
                  lambda: enum.__delitem__(0), lambda: enum.__iadd__(["z"]), lambda: enum.__imul__(2)):
        with pytest.raises(TypeError):
            write()
    deep = copy.deepcopy(frozen)
    deep["properties"]["a"]["enum"].append("z")                        # a plain mutable copy
    assert type(deep) is dict and type(deep["properties"]["a"]["enum"]) is list
    assert enum == ["x", "y"]
    shallow = copy.copy(frozen)
    shallow["extra"] = 1
    assert "extra" not in frozen and type(shallow) is dict
    assert {**frozen, "b": 1}["b"] == 1 and type(frozen | {"b": 1}) is dict
    assert type(pickle.loads(pickle.dumps(frozen))) is dict
    assert pickle.loads(pickle.dumps(frozen)) == frozen == thawed(frozen)
    assert _dumps(frozen) == _dumps(thawed(frozen))
    with pytest.raises(TypeError):
        EMPTY_INPUT_SCHEMA["properties"] = {"x": {}}


def test_frozen_once_per_declared_dict_and_variants_build_new_dicts():
    from engine.tools.files.files import ReadFileTool
    from engine.tools.orchestration.delegation import DelegateTaskTool, with_resume

    tool = ReadFileTool()
    plain = tool.definition().input_schema
    assert plain is frozen_schema(ReadFileTool.input_schema)
    tool.set_multi_path(True)
    multi = tool.definition().input_schema
    assert "paths" in multi["properties"] and "paths" not in ReadFileTool.input_schema["properties"]
    assert multi is tool.definition().input_schema                      # the variant frozen once too
    tool.set_multi_path(False)
    assert tool.definition().input_schema is plain                      # off = the original, the same object
    resumed = with_resume(DelegateTaskTool())
    assert "continue" in resumed.definition().input_schema["properties"]
    assert "continue" not in DelegateTaskTool().definition().input_schema["properties"]


def test_registration_freezes_and_the_validator_cache_is_keyed_by_the_frozen_object():
    class Sample(Tool):
        name = "sample_frozen"
        description = "A sample."
        input_schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
        output_schema = {"type": "object", "properties": {"n": {"type": "integer"}}}

        async def run(self, arguments, context):
            return ToolResult("ok")

    registry = ToolRegistry([])
    registry.register(Sample())
    frozen = frozen_schema(Sample.input_schema)
    assert registry.get("sample_frozen").definition().input_schema is frozen
    assert registry.get("sample_frozen").definition().output_schema is frozen_schema(Sample.output_schema)
    check = tool_argument_check(registry.get("sample_frozen"), {"n": "3"}, strict=True)
    assert check.arguments == {"n": 3} and not check.violations
    assert validation._VALIDATORS[id(frozen)][0] is frozen
    assert validation._validator(frozen, cache=True) is validation._validator(frozen, cache=True)


def test_definitions_from_mcp_and_wire_formats_serialise_as_plain_json():
    remote = {"name": "search", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
              "outputSchema": {"type": "object"}}
    definition = ToolDefinition.from_mcp(remote, name="mcp__srv__search")
    assert isinstance(definition.input_schema, FrozenSchema) and isinstance(definition.output_schema, FrozenSchema)
    remote["inputSchema"]["properties"]["q"]["type"] = "integer"           # the remote dict is not aliased
    assert definition.input_schema["properties"]["q"]["type"] == "string"
    assert json.loads(_dumps(function_tool(definition))) == {
        "type": "function", "function": {"name": "mcp__srv__search", "description": "",
                                         "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}
    types = pytest.importorskip("mcp.types")
    sdk_tool = types.Tool(**definition.to_mcp())
    assert json.loads(sdk_tool.model_dump_json(by_alias=True, exclude_none=True))["inputSchema"] == \
        {"type": "object", "properties": {"q": {"type": "string"}}}
