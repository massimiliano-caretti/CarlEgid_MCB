"""
The math tool: SymPy / pint run in the agent's Python (sandboxed), every solution checked by substitution, LaTeX for
KaTeX, a clear failure when the library is missing or the computation times out, offered only by keyword (prompts
of unrelated turns byte-identical), its settings / policy, and a two-turn chat through the ChatRunner.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.formats.health.test_medsignals_tool import selected

HELPER = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers" / "math_engine.py"


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


SYMPY_PY = find_python("sympy", "pint")
needs_sympy = pytest.mark.skipif(SYMPY_PY is None, reason="no Python with sympy and pint")


def helper(request: dict) -> dict:
    out = subprocess.run([SYMPY_PY, "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True,
                         timeout=180)
    line = [x for x in out.stdout.splitlines() if x.startswith("CARLEGID_MATH_RESULT ")][-1]
    return json.loads(line[len("CARLEGID_MATH_RESULT "):])


def make_context(services, conversation_id: str = "math-chat"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


# --------------------------------------------------------------------------- #
# The helper (agent environment)
# --------------------------------------------------------------------------- #

@needs_sympy
def test_equations_are_solved_exactly_and_every_solution_checked():
    answer = helper({"operation": "solve", "equations": ["x^2 - 5x + 6 = 0"]})
    assert answer["ok"] and answer["result_text"] == "x = 2; x = 3"
    assert [c["outcome"] for c in answer["checks"]] == ["exact", "exact"]
    assert "x = 2" in answer["result_latex"]
    system = helper({"operation": "solve", "equations": ["x^2 + y^2 = 25", "y = x + 1"]})
    assert system["result_text"] == "x = -4, y = -3; x = 3, y = 4"
    assert all(c["outcome"] == "exact" for c in system["checks"])


@needs_sympy
def test_no_closed_form_goes_numeric_and_is_checked_numerically():
    answer = helper({"operation": "solve", "equations": ["cos(x) = x"]})
    assert answer["ok"] and answer["result_text"].startswith("x = 0.73908513321516")
    assert answer["checks"][0]["outcome"] == "numeric"          # a decimal root is never "exact"
    assert answer["method"] == "numeric"


@needs_sympy
def test_extraneous_roots_are_rejected_by_the_substitution_check():
    code = (f"import sys, json; sys.path.insert(0, {str(HELPER.parent)!r}); import sympy as sp; "
            "import math_engine as m; e = m.Engine(sp, {'operation': 'solve'}); x = sp.Symbol('x'); "
            "eq = [sp.Eq(sp.sqrt(x + 7), x - 5)]; "
            "r = e._checked_result(eq, [x], [{x: sp.Integer(9)}, {x: sp.Integer(4)}], 'exact'); "
            "print(json.dumps({'text': r['result_text'], 'warnings': r['warnings'], "
            "'outcomes': [c['outcome'] for c in r['checks']]}))")
    out = subprocess.run([SYMPY_PY, "-I", "-c", code], capture_output=True, text=True, timeout=180)
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["text"] == "x = 9" and result["outcomes"] == ["exact", "failed"]
    assert any("x = 4" in warning and "rejected" in warning for warning in result["warnings"])


@needs_sympy
def test_domain_families_and_inequalities():
    real = helper({"operation": "solve", "equations": ["x^2 + 1 = 0"]})
    assert real["status"] == "no_solution" and "domain=complex" in real["result_text"]
    complex_ = helper({"operation": "solve", "equations": ["x^2 + 1 = 0"], "domain": "complex"})
    assert complex_["result_text"] == "x = I; x = -I"
    family = helper({"operation": "solve", "equations": ["sin(x) = 0"]})
    assert "n any integer" in family["result_text"] and family["checks"]
    assert all(c["outcome"] == "exact" for c in family["checks"])
    inequality = helper({"operation": "solve", "equations": ["x^2 < 4"]})
    assert "Interval.open(-2, 2)" in inequality["result_text"] and inequality["checks"][0]["outcome"] == "exact"


@needs_sympy
def test_calculus_simplification_and_units():
    integral = helper({"operation": "integrate", "expression": "x*e^x"})
    assert integral["result_text"] == "(x - 1)*exp(x) + C" and integral["checks"][0]["outcome"] == "exact"
    gauss = helper({"operation": "integrate", "expression": "exp(-x^2)", "lower": "-oo", "upper": "oo"})
    assert gauss["result_text"] == "sqrt(pi)" and gauss["checks"][0]["outcome"] in ("exact", "numeric")
    assert helper({"operation": "limit", "expression": "(1+1/n)^n", "variable": "n", "point": "oo"})["result_text"] == "E"
    assert helper({"operation": "factor", "expression": "x^3 - 1"})["result_text"] == "(x - 1)*(x**2 + x + 1)"
    derivative = helper({"operation": "differentiate", "expression": "x^3*sin(x)"})
    assert derivative["checks"][0]["outcome"] in ("exact", "numeric")
    series = helper({"operation": "series", "expression": "exp(x)", "order": 4})
    assert series["result_text"] == "1 + x + x**2/2 + x**3/6 + O(x**4)"
    speed = helper({"operation": "convert_units", "quantity": "60 mile/hour", "to": "km/h"})
    assert speed["result_text"].startswith("60 mile/hour = 96.56064 km")
    assert helper({"operation": "convert_units", "quantity": "100 degC", "to": "degF"})["result_text"].endswith("212 °F")
    wrong = helper({"operation": "convert_units", "quantity": "3 kg", "to": "m"})
    assert not wrong["ok"] and "incompatible dimensions" in wrong["error"]


@needs_sympy
def test_code_is_not_a_formula():
    answer = helper({"operation": "evaluate", "expression": "__import__('os').system('true')"})
    assert not answer["ok"] and "not a formula" in answer["error"]


# --------------------------------------------------------------------------- #
# The tool (engine side)
# --------------------------------------------------------------------------- #

@needs_sympy
def test_tool_runs_in_the_agent_python_and_returns_katex(services, monkeypatch):
    from engine.tools.code.math import MathTool

    monkeypatch.setattr(services.settings.agent, "python_executable", Path(SYMPY_PY))
    result = asyncio.run(MathTool().run({"operation": "solve", "equations": ["2x + 3 = 11"]}, make_context(services)))
    assert result.ok, result.output
    assert "math solve: x = 4" in result.output and "$$ x = 4 $$" in result.output
    assert "x = 4: verified exactly" in result.output and "KaTeX" in result.output


def test_missing_library_is_reported_plainly(services, monkeypatch):
    from engine.tools.code.math import MathTool

    if find_python("sympy") == sys.executable:
        pytest.skip("this interpreter has SymPy")
    monkeypatch.setattr(services.settings.agent, "python_executable", Path(sys.executable))
    result = asyncio.run(MathTool().run({"operation": "evaluate", "expression": "1+1"}, make_context(services)))
    assert not result.ok
    assert "sympy is not installed in the agent's Python environment" in result.output


def test_timeout_and_bad_operation(services, monkeypatch):
    from engine.sandbox import core as sandbox
    from engine.tools.code.math import MathTool

    async def slow(plan, command, cwd, timeout_s, **kwargs):
        return sandbox.SandboxRun(-1, "Timed out after 1 s", plan, sandbox.EXIT_TIMEOUT)

    monkeypatch.setattr(sandbox.runner, "run_sandboxed", slow)
    services.settings.math.timeout_s = 1
    result = asyncio.run(MathTool().run({"operation": "simplify", "expression": "x"}, make_context(services)))
    assert not result.ok and "longer than 1 s (math.timeout_s)" in result.output
    bad = asyncio.run(MathTool().run({"operation": "guess"}, make_context(services)))
    assert not bad.ok and "unknown operation" in bad.output


def test_failed_check_is_not_presented_as_verified():
    from engine.tools.code.math import format_answer

    text, ok = format_answer({"ok": True, "status": "check_failed", "result_text": "y", "result_latex": "y",
                              "checks": [{"solution": "equal to the original", "outcome": "failed",
                                          "details": ["different"]}]}, "simplify")
    assert not ok and "FAILED" in text and "do not present this result as verified" in text


def test_settings_defaults_and_policy(services):
    from engine.core.settings import MathSettings, get_settings

    assert MathSettings().timeout_s == 60 and MathSettings().digits == 15
    assert get_settings().math.timeout_s == 60
    tool = services.tools.get("math")
    assert tool is not None and tool.read_only
    assert services.permissions.policy_for("math") == "auto"


# --------------------------------------------------------------------------- #
# Selection: only by keyword
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "fix the failing test in parser.py",
                                  "plot the sales data as a bar chart", "Taylor Swift new album",
                                  "testo integrale della legge", "the limit of my patience", "buy a new notebook"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "math" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in ("math", "edit_notebook")]), text,
                       "c1")
    assert "math" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["solve x^2 - 5x + 6 = 0", "risolvi l'equazione 3x+2=11", "derivata di sin(x)*x",
                                  "what is the integral of exp(-x^2) from -oo to oo", "convert 60 mph to km/h",
                                  "limite per x che tende a 0 di sin(x)/x", "quanto fa 1234*5678?",
                                  "Taylor series of exp(x)", "résous l'équation", "решите уравнение", "解方程"])
def test_math_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "math" in [t.name for t in selected(ToolRegistry(), text)]


# --------------------------------------------------------------------------- #
# Two turns through the ChatRunner
# --------------------------------------------------------------------------- #

@needs_sympy
def test_chat_turns_with_the_math_tool(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    monkeypatch.setattr(services.settings.agent, "python_executable", Path(SYMPY_PY))
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("math")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("math", operation="solve", equations=["x^2 - 4 = 0"]),
                        {"message": {"content": "$$x = \\pm 2$$"}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Solve x^2 - 4 = 0")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        after_first = json.dumps(fake.calls[-1], ensure_ascii=False)
        fake.scripts = [call("math", operation="integrate", expression="2*x", lower="0", upper="3"),
                        {"message": {"content": "It is 9."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Integrate 2x from 0 to 3")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, after_first, json.dumps(fake.calls[-1], ensure_ascii=False)

    first, second, after_first, last = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "x = -2: verified exactly" in after_first and "x = 2: verified exactly" in after_first
    assert "math integrate: 9" in last and "numeric quadrature: verified" in last
