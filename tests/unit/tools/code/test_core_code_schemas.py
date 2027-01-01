"""
The schemas of the core code tools accept the calls their run() handles (defaulted arguments are optional) and,
where an operation catalogue states it, refuse the calls missing what that operation needs.
"""

from __future__ import annotations

import pytest

from engine.tools.code.candidates import TryCandidatesTool
from engine.tools.code.debugging import GitBisectTool, StartDebuggingTool
from engine.tools.code.execution import InstallPackageTool, RunPythonTool, RunShellTool
from engine.tools.code.graph import CodeGraphTool
from engine.tools.code.intel import CodeNavigationTool, EditorContextTool, FileOutlineTool, LookupApiTool
from engine.tools.code.language_packs import LangCheckTool, SqlDatabaseTool
from engine.tools.code.localize import LocalizeTool
from engine.tools.code.math import MathTool
from engine.tools.code.minimize import MinimizeFailureTool
from engine.tools.code.probe import ProbeFunctionTool
from engine.tools.code.project import CloseProjectTool, OpenProjectTool, UndoChangesTool
from engine.tools.framework.arguments import tool_argument_check


def violations(tool, arguments: dict) -> list[str]:
    return list(tool_argument_check(tool, arguments, True).violations)


ACCEPTED = [
    # recorded real calls
    (RunPythonTool, {"code": "print(1)", "filename": "a.py", "network": True, "network_reason": "download"}),
    (RunShellTool, {"command": "ls", "network": False}),
    (RunShellTool, {"command": "ls", "path": "src"}),               # an extra argument run() ignores
    (InstallPackageTool, {"packages": ["pillow"]}),
    (InstallPackageTool, {"packages": "pillow"}),                   # a string becomes a one-item list
    (CodeNavigationTool, {"action": "hover", "symbol": "greet", "path": "app.py", "line": 4}),
    (FileOutlineTool, {"path": "tracker/"}),
    (LookupApiTool, {"name": "pandas.DataFrame.to_json"}),
    (UndoChangesTool, {"action": "undo_commands"}),
    (MathTool, {"operation": "convert_units", "quantity": "3*5*7", "to": ""}),
    (MathTool, {"operation": "evaluate", "expression": "a**3", "substitutions": {"a": "5.2"}}),
    (MathTool, {"operation": "solve", "equations": ["x^2 - 5x + 6 = 0"]}),
    (MathTool, {"operation": "integrate", "lower": "0", "upper": "oo", "expression": "x**2 * exp(-x)"}),
    # arguments run() defaults are optional
    (CodeNavigationTool, {"symbol": "load_config"}),                 # action: definition
    (UndoChangesTool, {}),                                           # action: list
    (LocalizeTool, {}),                                              # the last localization of the chat
    (GitBisectTool, {"good": "v1.0", "command": "pytest -x"}),       # bad: HEAD, repo: the open project
    (FileOutlineTool, {}),
    (StartDebuggingTool, {}),
    (CloseProjectTool, {}),
    (EditorContextTool, {}),
    (OpenProjectTool, {"path": "~/project"}),
    (CodeGraphTool, {"relation": "callers", "symbol": "Cart.total"}),
    (TryCandidatesTool, {"path": "a.py", "instructions": "fix it"}),
    (MinimizeFailureTool, {"input_path": "in.txt", "command": "python p.py {input}"}),
    (ProbeFunctionTool, {"target": "a.py:f", "modes": "edge"}),
    (LangCheckTool, {"action": "status"}),
    # operations: what each one needs
    (SqlDatabaseTool, {"action": "review", "sql": "DROP TABLE t"}),
    (SqlDatabaseTool, {"action": "schema", "path": "app.db"}),
    (SqlDatabaseTool, {"action": "query", "path": "data.csv", "sql": "SELECT 1", "max_rows": 10}),
    (MathTool, {"operation": "evaluate", "expression": "x+1", "substitutions": {"x": 2}}),
    (MathTool, {"operation": "solve", "expression": "x**3 = x + 1", "numeric": True, "guess": 1.3}),
    (MathTool, {"operation": "solve", "equations": ["x+y=3", "x*y=2"], "guess": [[0, 3], [3, 0]]}),
    (MathTool, {"operation": "limit", "expression": "sin(x)/x", "point": "0", "direction": "+"}),
    (MathTool, {"operation": "Simplify", "expression": "x+x"}),      # enum value in another case
]


@pytest.mark.parametrize("tool_class, arguments", ACCEPTED,
                         ids=[f"{c.name}-{i}" for i, (c, _) in enumerate(ACCEPTED)])
def test_calls_run_handles_pass_the_strict_check(tool_class, arguments):
    assert violations(tool_class(), arguments) == []


REFUSED = [
    (SqlDatabaseTool, {"action": "query", "path": "data.csv"}, "sql"),
    (SqlDatabaseTool, {"action": "schema"}, "path"),
    (MathTool, {"operation": "differentiate"}, "expression"),
    (MathTool, {"operation": "limit", "expression": "1/x"}, "point"),
]


@pytest.mark.parametrize("tool_class, arguments, field", REFUSED,
                         ids=[f"{c.name}-{f}" for c, _, f in REFUSED])
def test_calls_missing_what_the_operation_needs_are_refused(tool_class, arguments, field):
    found = violations(tool_class(), arguments)
    assert found and any(field in v for v in found)


def test_declared_annotations_reach_the_definition():
    assert RunShellTool().definition().annotations.to_mcp()["destructiveHint"] is True
    assert InstallPackageTool().definition().annotations.to_mcp()["openWorldHint"] is True
    math_hints = MathTool().definition().annotations.to_mcp()
    assert math_hints["readOnlyHint"] is True and math_hints["openWorldHint"] is False
    assert CodeNavigationTool().definition().annotations.to_mcp()["readOnlyHint"] is True
