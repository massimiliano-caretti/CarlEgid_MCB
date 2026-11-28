"""
Tool dialects (engine/tools/dialects): the standard tools' interface is EXACT (names, parameter names, types and
required lists of the harness), every definition is a valid tool descriptor, the turn's view never offers a name twice
nor a standard tool whose CarlEgid tool is not offered, and the setting picks the dialect (auto by model name).
"""

from __future__ import annotations

from types import SimpleNamespace

import jsonschema
import pytest

from engine.tools.dialects import (DEFAULT_MODEL_DIALECTS, DIALECTS, chosen_dialect, dialect_of_model, view_for)
from engine.tools.dialects.opencode import OPENCODE
from engine.tools.dialects.pi import PI
from engine.tools.framework.definition import TOOL_NAME_PATTERN

# pi's own schemas (dist/core/tools/*.js of @earendil-works/pi-coding-agent): name -> ({param: type}, required)
PI_REFERENCE = {
    "read": ({"path": "string", "offset": "number", "limit": "number"}, ["path"]),
    "bash": ({"command": "string", "timeout": "number"}, ["command"]),
    "edit": ({"path": "string", "edits": "array"}, ["path", "edits"]),
    "write": ({"path": "string", "content": "string"}, ["path", "content"]),
    "grep": ({"pattern": "string", "path": "string", "glob": "string", "ignoreCase": "boolean", "literal": "boolean",
              "context": "number", "limit": "number"}, ["pattern"]),
    "find": ({"pattern": "string", "path": "string", "limit": "number"}, ["pattern"]),
    "ls": ({"path": "string", "limit": "number"}, []),
}
OPENCODE_REFERENCE = {   # OpenCode 1.19.6 (the tool definitions inside its binary)
    "bash": ({"command": "string", "timeout": "integer", "workdir": "string"}, ["command"]),
    "read": ({"filePath": "string", "offset": "integer", "limit": "integer"}, ["filePath"]),
    "glob": ({"pattern": "string", "path": "string"}, ["pattern"]),
    "grep": ({"pattern": "string", "path": "string", "include": "string"}, ["pattern"]),
    "edit": ({"filePath": "string", "oldString": "string", "newString": "string", "replaceAll": "boolean"},
             ["filePath", "oldString", "newString"]),
    "write": ({"content": "string", "filePath": "string"}, ["content", "filePath"]),
}


@pytest.mark.parametrize("dialect, reference", [(PI, PI_REFERENCE), (OPENCODE, OPENCODE_REFERENCE)])
def test_standard_schemas_are_exactly_the_harness_ones(dialect, reference):
    assert set(dialect.by_name) == set(reference)
    for name, (properties, required) in reference.items():
        schema = dialect.by_name[name].definition.input_schema
        assert schema["type"] == "object"
        assert {key: value["type"] for key, value in schema["properties"].items()} == properties, name
        assert list(schema["properties"]) == list(properties), name          # the harness's order
        assert list(schema["required"]) == required, name


def test_pi_edit_items_and_default_set():
    items = PI.by_name["edit"].definition.input_schema["properties"]["edits"]["items"]
    assert set(items["properties"]) == {"oldText", "newText"} and list(items["required"]) == ["oldText", "newText"]
    assert [tool.name for tool in PI.tools if tool.default] == ["read", "bash", "edit", "write"]
    assert PI.thinking is False and not OPENCODE.provisional


@pytest.mark.parametrize("dialect", list(DIALECTS.values()))
def test_every_definition_is_a_valid_descriptor(dialect):
    for tool in dialect.tools:
        assert TOOL_NAME_PATTERN.match(tool.name) and tool.definition.description.strip()
        jsonschema.Draft202012Validator.check_schema(tool.definition.input_schema)
        assert all(target for target in tool.targets) and tool.snippet


def _tools(*names):
    return [SimpleNamespace(name=name, definition=lambda n=name: SimpleNamespace(name=n), schema=lambda n=name: {"n": n})
            for name in names]


CODING = ("read_file", "write_file", "edit_file", "multi_edit", "run_shell", "search_code", "find_files",
          "list_directory", "run_tests", "git_diff")


def test_dual_view_replaces_the_core_tools_once_and_keeps_the_others():
    tools = _tools(*CODING)
    view = view_for(SimpleNamespace(tool_dialect="pi"), "m", CODING)
    names = [definition.name for definition in view.definitions(tools)]
    assert names == ["read", "write", "edit", "bash", "grep", "find", "ls", "run_tests", "git_diff"]
    assert len(names) == len(set(names))
    assert view.schemas(tools)[-1] == {"n": "git_diff"}           # a CarlEgid tool's own schema(), unchanged


def test_standard_only_offers_the_default_set_alone():
    view = view_for(SimpleNamespace(tool_dialect="pi", tool_dialect_standard_only=True), "m", CODING)
    assert [definition.name for definition in view.definitions(_tools(*CODING))] == ["read", "write", "edit", "bash"]
    assert "grep" not in view.rewrite("search_code") and view.rewrite("read_file") == "read"


def test_a_standard_tool_needs_its_carlegid_tool_offered():
    # plan mode / no computer access: no write, edit or shell offered -> no standard write, edit or bash
    offered = ("read_file", "search_code", "git_diff")
    view = view_for(SimpleNamespace(tool_dialect="pi"), "m", offered)
    assert [definition.name for definition in view.definitions(_tools(*offered))] == ["read", "grep", "git_diff"]
    assert "Use bash" not in view.framing()


def test_carlegid_is_the_default_and_auto_follows_the_model_name():
    from engine.core.settings.agent import AgentSettings

    agent = AgentSettings()
    assert agent.tool_dialect == "carlegid" and agent.tool_dialect_standard_only is False
    assert chosen_dialect(agent, "harness-hub/Qwen3.8-27B-pi-adapted") is None          # auto is off by default
    agent.tool_dialect = "auto"
    assert agent.tool_dialect_models == DEFAULT_MODEL_DIALECTS
    assert chosen_dialect(agent, "harness-hub/Qwen3.8-27B-pi-adapted") is PI
    assert chosen_dialect(agent, "qwen3.8:27b-pi") is PI
    assert chosen_dialect(agent, "qwen3.8:27b-opencode") is OPENCODE
    for name in ("qwen3.8:27b-hermes", "qwen3.8:27b", "qwen3.8:27b-super", "qwen3-coder:30b"):
        assert chosen_dialect(agent, name) is None, name
    assert dialect_of_model("Some-PI-ADAPTED-model", None) is PI
    agent.tool_dialect = "opencode"
    assert chosen_dialect(agent, "anything") is OPENCODE
    agent.tool_dialect = "nonsense"
    assert chosen_dialect(agent, "anything") is None


def test_rewrite_uses_standard_names_and_words():
    view = view_for(SimpleNamespace(tool_dialect="pi"), "m", CODING)
    text = "Use read_file (start_line) then edit_file / multi_edit with old_text; run_shell; read_files stays."
    assert view.rewrite(text) == "Use read (offset) then edit with oldText; bash; read_files stays."
    assert view.rewrite("") == ""
