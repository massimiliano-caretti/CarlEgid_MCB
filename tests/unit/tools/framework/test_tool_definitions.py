"""
Guard of the canonical tool model (engine/tools/framework/definition.py, docs/TOOL_MODEL.md):

  - no tool class declares, and no code reads, the old internal `parameters` attribute (AST scan of engine/, scripts/,
    integrations/ and tests/): a tool declares `input_schema`, consumers read Tool.definition();
  - every tool CarlEgid registers (the default registry, the domain agents' main-loop and own tools, every Tool
    subclass imported by them) has a definition that is a valid MCP descriptor: a name matching the MCP pattern, a
    non-empty description, an input schema of type "object" valid as JSON Schema draft 2020-12, a valid output
    schema where one is declared;
  - the wire adapters: function_tool() puts the input schema under `function.parameters`, to_mcp() under inputSchema.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from engine.tools.framework.base import ERROR_EXECUTION, ERROR_PROTOCOL, Tool, ToolResult
from engine.tools.framework.definition import (
    TOOL_NAME_PATTERN, ToolAnnotations, ToolDefinition, function_tool,
)
from tests.support.registered_tools import registered_tools

ROOT = Path(__file__).resolve().parents[4]
SCANNED = ("engine", "scripts", "integrations", "tests")
SKIP_PARTS = {"__pycache__", "node_modules", "fixtures", "vendor"}
# Classes with a `parameters` FIELD that are not tools (recipe parameters, automation parameters, a flight log's,
# a SPICE netlist's and an SBML model's parameters): their own data, not a tool schema
NOT_TOOLS = {"Recipe", "AutomationBody", "FlightLog", "Netlist", "Model",
             "AutomationProposal", "RecipeValidation"}   # response contracts (AR-13): a JSON field, not a tool
OLD = "parameters"


def _python_files():
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            if not SKIP_PARTS & set(path.parts):
                yield path


def _tool_like(node: ast.ClassDef) -> bool:
    """A class that is (or fakes) a tool: its name or one of its bases ends with "Tool"."""
    bases = [ast.unparse(base).rsplit(".", 1)[-1] for base in node.bases]
    return node.name.endswith("Tool") or any(base.endswith("Tool") for base in bases)


def _old_attribute_uses(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name not in NOT_TOOLS:
            for statement in node.body:
                targets = (statement.targets if isinstance(statement, ast.Assign)
                           else [statement.target] if isinstance(statement, ast.AnnAssign) else [])
                if any(isinstance(target, ast.Name) and target.id == OLD for target in targets):
                    found.append(f"{node.name} declares `{OLD}` (line {statement.lineno})")
            if _tool_like(node):
                for inner in ast.walk(node):
                    if (isinstance(inner, ast.Attribute) and inner.attr == OLD and isinstance(inner.value, ast.Name)
                            and inner.value.id in ("self", "cls")):
                        found.append(f"{node.name} uses {inner.value.id}.{OLD} (line {inner.lineno})")
        elif isinstance(node, ast.Attribute) and node.attr == OLD:
            owner = ast.unparse(node.value)
            if owner.endswith("Tool") or owner.split(".")[-1].split("(")[0] in ("tool", "clone", "type"):
                found.append(f"{owner}.{OLD} (line {node.lineno})")
            elif "tools.get(" in owner or "registry.get(" in owner or "type(self)" in owner:
                found.append(f"{owner}.{OLD} (line {node.lineno})")
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("getattr", "hasattr",
                                                                                                  "setattr")
              and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value == OLD):
            found.append(f"{node.func.id}(..., {OLD!r}) (line {node.lineno})")
    return found


def test_no_code_declares_or_reads_the_old_parameters_attribute():
    problems = {}
    for path in _python_files():
        if path == Path(__file__).resolve():
            continue
        uses = _old_attribute_uses(path)
        if uses:
            problems[str(path.relative_to(ROOT))] = uses
    assert not problems, f"the old tool attribute `{OLD}` is gone: declare input_schema, read definition(): {problems}"


def test_the_ast_guard_sees_the_old_shapes(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text("class OldTool(Tool):\n    parameters = {}\n    def f(self):\n        return self.parameters\n"
                      "x = tool.parameters\ny = getattr(tool, 'parameters', None)\nz = ReadFileTool.parameters\n"
                      "class Recipe:\n    parameters: list = []\n")
    uses = _old_attribute_uses(sample)
    assert len(uses) == 5 and not any("Recipe" in use for use in uses)


def _registered_tools() -> list[Tool]:
    """The default registry, every domain agent's main-loop and own tools (tests/support/registered_tools.py)."""
    return registered_tools()


def _tool_classes() -> list[type]:
    seen, stack = [], [Tool]
    while stack:
        for sub in stack.pop().__subclasses__():
            if sub not in seen:
                seen.append(sub)
                stack.append(sub)
    return seen


def _descriptor_problems(definition: ToolDefinition) -> list[str]:
    problems = []
    if not TOOL_NAME_PATTERN.match(definition.name or ""):
        problems.append(f"name {definition.name!r} does not match the MCP tool name pattern")
    if not str(definition.description or "").strip():
        problems.append("empty description")
    schema = definition.input_schema
    if not isinstance(schema, dict) or schema.get("type") != "object":
        problems.append("inputSchema is not a JSON Schema of type object")
    else:
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as exc:
            problems.append(f"inputSchema invalid: {str(exc).splitlines()[0]}")
    if definition.output_schema is not None:
        try:
            Draft202012Validator.check_schema(definition.output_schema)
        except Exception as exc:
            problems.append(f"outputSchema invalid: {str(exc).splitlines()[0]}")
    descriptor = definition.to_mcp()
    if set(descriptor) - {"name", "title", "description", "inputSchema", "outputSchema", "annotations"}:
        problems.append(f"unexpected descriptor fields {sorted(descriptor)}")
    return problems


def test_every_registered_tool_is_a_valid_mcp_descriptor():
    tools = _registered_tools()
    assert len(tools) > 150
    problems = {tool.name or type(tool).__name__: _descriptor_problems(tool.definition()) for tool in tools}
    problems = {name: found for name, found in problems.items() if found}
    assert not problems, problems


def test_every_tool_class_declares_a_valid_input_schema():
    _registered_tools()                                   # imports the domain agents' tool modules too
    problems = {}
    for cls in _tool_classes():
        if not isinstance(getattr(cls, "name", None), str) or not cls.name:
            continue                                      # an abstract base (DomainTool, _SecTool...)
        if OLD in vars(cls):
            problems[cls.__qualname__] = f"declares `{OLD}`"
            continue
        schema = cls.input_schema
        try:
            assert isinstance(schema, dict) and schema.get("type") == "object"
            Draft202012Validator.check_schema(schema)
        except Exception as exc:
            problems[cls.__qualname__] = f"input_schema invalid: {str(exc).splitlines()[0] if str(exc) else exc!r}"
    assert not problems, problems


def test_definition_and_wire_adapters():
    class Sample(Tool):
        name = "sample_tool"
        description = "  Reads a sample.  "
        input_schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
        read_only = True
        group = "web"

        async def run(self, arguments, context):
            return ToolResult("ok")

    tool = Sample()
    definition = tool.definition()
    # the declaration frozen once (AR-7): equal to it, the same frozen object at every definition()
    assert definition.input_schema == Sample.input_schema and definition.input_schema is tool.definition().input_schema
    assert tool.schema() == function_tool(definition) == {
        "type": "function", "function": {"name": "sample_tool", "description": "  Reads a sample.  ",
                                         "parameters": Sample.input_schema}}
    assert definition.to_mcp() == {
        "name": "sample_tool", "description": "Reads a sample.", "inputSchema": Sample.input_schema,
        "annotations": {"readOnlyHint": True}}      # honest derivation: the "web" group states nothing (docs)
    assert tool.ops().group == "web" and tool.ops().read_only and "group" not in definition.to_mcp()
    tool.title, tool.output_schema = "Sample", {"type": "object", "properties": {"n": {"type": "integer"}}}
    tool.annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    descriptor = tool.definition().to_mcp()
    assert descriptor["title"] == "Sample" and descriptor["outputSchema"]["properties"]["n"]["type"] == "integer"
    assert descriptor["annotations"] == {"readOnlyHint": True, "idempotentHint": True}
    assert list(descriptor) == ["name", "title", "description", "inputSchema", "outputSchema", "annotations"]


def test_definition_from_an_mcp_descriptor_keeps_its_fields():
    remote = {"name": "search", "title": "Search", "description": "Searches", "inputSchema": {"properties": {}},
              "outputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True, "openWorldHint": "yes"}}
    definition = ToolDefinition.from_mcp(remote, name="mcp__srv__search")
    assert definition.name == "mcp__srv__search" and definition.title == "Search"
    assert definition.input_schema == {"properties": {}, "type": "object"}
    assert definition.output_schema == {"type": "object"}
    assert definition.annotations == ToolAnnotations(read_only_hint=True)      # a non-boolean hint is dropped
    assert ToolDefinition.from_mcp({"name": "x"}).annotations is None


@pytest.mark.parametrize("result, kind", [(ToolResult("fine"), ""), (ToolResult("no", ok=False), ERROR_EXECUTION),
                                          (ToolResult.failure("bad"), ERROR_EXECUTION),
                                          (ToolResult.failure("unknown", ERROR_PROTOCOL), ERROR_PROTOCOL)])
def test_tool_result_error_kinds(result, kind):
    assert result.error_kind == kind
