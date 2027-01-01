"""
Contracts of the code tools' schemas (python_dev, solution_search, python_session, reset_python_session, mutation_test,
generate_sbom, refactor, find_related, shell_session, run_tests, trace_execution, usage_examples, wait_for, and the
per-turn code_mode / run_helper): the calls models really make pass the strict validation, the calls run() would
refuse anyway are refused with the per-action requirements, and the descriptions pass the lint.
"""

from __future__ import annotations

import pytest

from engine.tools.code.code_mode import CodeModeTool
from engine.tools.code.helpers import RunHelperTool
from engine.tools.code.python_dev import PythonDevTool, SolutionSearchTool
from engine.tools.code.python_session import PythonSessionTool, ResetPythonSessionTool
from engine.tools.code.quality_gate import GenerateSbomTool, MutationTestTool
from engine.tools.code.refactor import RefactorTool
from engine.tools.code.related import FindRelatedTool
from engine.tools.code.shell_session import ShellSessionTool
from engine.tools.code.tests import RunTestsTool
from engine.tools.code.trace import TraceExecutionTool
from engine.tools.code.usage_examples import UsageExamplesTool
from engine.tools.code.wait import WaitForTool
from engine.tools.framework.arguments import tool_argument_check
from tests.unit.tools.framework.test_tool_descriptions import findings_of

TOOLS = (PythonDevTool(), SolutionSearchTool(), PythonSessionTool(), ResetPythonSessionTool(), MutationTestTool(),
         GenerateSbomTool(), RefactorTool(), FindRelatedTool(), ShellSessionTool(), RunTestsTool(),
         TraceExecutionTool(), UsageExamplesTool(), WaitForTool(), CodeModeTool(), RunHelperTool())


def _violations(tool, arguments: dict) -> list[str]:
    return tool_argument_check(tool, arguments, True).violations


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_descriptions_and_schemas_are_lint_clean(tool):
    from engine.tools.framework.operations import operation_keys, operation_specs

    exempt = operation_keys(tool)[1] if operation_specs(tool) else ""
    assert findings_of(tool.definition(), exempt) == set()


@pytest.mark.parametrize("tool, arguments", [
    (PythonDevTool(), {"action": "types", "strict": "true", "paths": "src"}),
    (PythonDevTool(), {"action": "env"}),
    (PythonDevTool(), {"action": "debug", "target": "app.py", "breakpoints": "app.py:12"}),
    (PythonDevTool(), {"action": "profile", "target": "-m pkg.cli", "operation": "CProfile"}),
    (SolutionSearchTool(), {"query": "ModuleNotFoundError: No module named 'x'"}),
    (SolutionSearchTool(), {"where": "licence", "repository": "psf/requests"}),
    (PythonSessionTool(), {"code": "import pandas as pd\ndf = pd.DataFrame()\ndf"}),
    (ResetPythonSessionTool(), {}),
    (MutationTestTool(), {}),
    (MutationTestTool(), {"path": "src/calc.py", "lines": "10-40,52", "max_mutants": "15"}),
    (GenerateSbomTool(), {}),
    (RefactorTool(), {"action": "rename", "symbol": "load", "new_name": "load_config", "preview": "true"}),
    (RefactorTool(), {"action": "change_signature", "path": "a.py", "line": 3, "operation": "add",
                      "parameter": "timeout: float", "default": "30.0"}),
    (RefactorTool(), {"action": "move", "path": "a/b.py", "new_path": "a/c.py"}),
    (FindRelatedTool(), {"target": "Cart.total", "hops": "3"}),
    (ShellSessionTool(), {"action": "run", "command": "ls -la", "timeout": 60}),
    (ShellSessionTool(), {"action": "start", "command": "npm run dev", "name": "server", "network": True,
                          "network_reason": "npm registry"}),
    (ShellSessionTool(), {"action": "logs", "name": "server", "lines": 40}),
    (ShellSessionTool(), {"action": "list"}),
    (RunTestsTool(), {}),
    (RunTestsTool(), {"target": "tests/test_api.py::test_login", "path": "."}),
    (TraceExecutionTool(), {"target": "tests/test_x.py::test_y", "focus": "parse_duration"}),
    (UsageExamplesTool(), {"name": "httpx.AsyncClient.get"}),
    (WaitForTool(), {"condition": "port", "target": "8000", "timeout": "30"}),
    (WaitForTool(), {"condition": "HTTP", "target": "http://127.0.0.1:8000/health", "status": 200}),
    (CodeModeTool(), {"script": "print(read_file(path='a.py'))"}),
    (RunHelperTool(), {"action": "create", "name": "parse_failures", "code": "print(1)", "purpose": "x"}),
    (RunHelperTool(), {"action": "run", "name": "parse_failures", "args": ["log.txt", 3]}),
    (RunHelperTool(), {"action": "list"}),
])
def test_calls_models_make_pass_strict_validation(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, missing", [
    (PythonDevTool(), {"action": "debug", "target": "app.py"}, "breakpoints"),
    (PythonDevTool(), {"action": "profile"}, "target"),
    (PythonDevTool(), {"action": "notebook", "operation": "lint"}, "path"),
    (SolutionSearchTool(), {"where": "licence"}, "repository"),
    (SolutionSearchTool(), {"where": "github"}, "query"),
    (RefactorTool(), {"action": "rename", "symbol": "load"}, "new_name"),
    (RefactorTool(), {"action": "change_signature", "symbol": "load", "operation": "remove"}, "parameter"),
    (RefactorTool(), {"action": "move", "path": "a.py"}, "new_path"),
    (ShellSessionTool(), {"action": "run"}, "command"),
    (ShellSessionTool(), {"action": "start", "command": "npm run dev"}, "name"),
    (ShellSessionTool(), {"action": "stop"}, "name"),
    (RunHelperTool(), {"action": "create", "name": "x"}, "code"),
    (RunHelperTool(), {"action": "run"}, "name"),
])
def test_per_action_requirements_are_enforced(tool, arguments, missing):
    violations = _violations(tool, arguments)
    assert any(missing in violation for violation in violations), violations


@pytest.mark.parametrize("tool, arguments", [
    (PythonDevTool(), {"action": "env", "operation": "install"}),          # run(): "unknown env operation"
    (CodeModeTool(), {"script": "x = 1\n" * 1000}),                          # over MAX_SCRIPT_CHARS
    (RunHelperTool(), {"action": "run", "name": "h", "args": ["a"] * 21}),
])
def test_values_run_would_refuse_are_out_of_schema(tool, arguments):
    assert _violations(tool, arguments)


def test_annotations_are_the_verified_hints():
    assert ResetPythonSessionTool().definition().annotations.to_mcp()["destructiveHint"] is True
    assert SolutionSearchTool().definition().annotations.to_mcp()["openWorldHint"] is True
    assert RefactorTool().definition().annotations.to_mcp()["destructiveHint"] is False
    assert GenerateSbomTool().definition().annotations.to_mcp()["openWorldHint"] is False
    assert WaitForTool().definition().annotations.to_mcp()["readOnlyHint"] is True
