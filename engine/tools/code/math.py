"""
The `math` tool: mathematics computed with SymPy (and units with pint), not guessed by the model.

SymPy and pint are installed in the AGENT's Python environment (agent.python_executable), not in the engine's, so the
computation runs there: engine/sandbox/helpers/math_engine.py, one JSON request in, one JSON answer out, in the task
sandbox (network off, nothing of the user's readable, the time limit math.timeout_s). A missing library is reported
plainly (never installed by itself: install_package asks the user).

What the model gets back:
  - the steps and the result, each with a LaTeX formula: the interface renders $$...$$ with KaTeX, so the model is
    told to copy the formulas into its answer;
  - the check of every solution (substituted back into every equation: exact when the residual simplifies to 0,
    numeric when it is zero within the precision), and the candidates REJECTED by the check (extraneous roots);
  - the decimal values next to the exact ones.

The tool is NOT a core tool and never a semantic extra: engine/agents/tool_choice/tool_selector/ offers it only when the request
looks like mathematics (equations, derivatives, integrals, limits, series, unit conversions, formulas with powers...),
so the prompt of unrelated turns stays byte-identical. Its description tells the model to use it instead of mental
arithmetic for anything non-trivial.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "math_engine.py"
SAMPLER = HELPER.parent / "pylib" / "carlegid_sampling.py"     # imported by the helper: readable in the sandbox too
MARKER = "CARLEGID_MATH_RESULT "
OPERATIONS = ("solve", "evaluate", "simplify", "expand", "factor", "differentiate", "integrate", "limit", "series",
              "convert_units")
REQUEST_KEYS = ("operation", "expression", "equations", "variables", "variable", "substitutions", "point", "direction",
                "order", "lower", "upper", "domain", "numeric", "guess", "quantity", "to", "digits")
OUTCOME_TEXT = {"exact": "verified exactly", "numeric": "verified numerically", "unknown": "not decidable",
                "failed": "FAILED"}
KATEX_NOTE = ("Show the steps and the result in your answer as formulas between $$ ... $$ (rendered with KaTeX); "
              "state that the solutions were checked by substitution.")
# The structured result (MCP structuredContent, AR-8): the same answer as a record; the text above is what the model reads
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "operation": {"type": "string"},
        "status": {"type": "string", "description": "solved, computed, numeric, no_solution, no_closed_form, "
                                                    "check_failed"},
        "result": {"type": "string"},
        "result_latex": {"type": "string"},
        "decimals": {"type": "array", "items": {"type": "string"}},
        "checks": {"type": "array", "items": {
            "type": "object",
            "properties": {"solution": {"type": "string"},
                           "outcome": {"type": "string", "description": "exact, numeric, unknown, failed"},
                           "details": {"type": "array", "items": {"type": "string"}}},
            "required": ["solution", "outcome"]}},
        "verified": {"type": "boolean", "description": "false when a check failed"},
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["operation", "status", "result", "checks", "verified"],
}


_EXPRESSION = {"type": "string", "description": "The expression (or a single equation for solve; convert_units: "
                                               "the quantity)"}
_EQUATIONS = {"type": "array", "items": {"type": "string"},
              "description": "solve: equations / inequalities, e.g. ['x+y=10', 'x-y=2']"}
_VARIABLES = {"type": "array", "items": {"type": "string"},
              "description": "Unknowns / variables (omitted: every symbol of the expression)"}
_VARIABLE = {"type": "string", "description": "The variable, when the expression has several symbols"}
_SUBSTITUTIONS = {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                  "description": "evaluate: symbol -> value, e.g. {\"x\": \"2\"}"}
_POINT = {"type": "string", "description": "limit: the point (needed), e.g. '0', 'oo'; series: the point (0 if omitted)"}
_QUANTITY = {"type": "string", "description": "convert_units: value with unit, e.g. '60 mile/hour'"}
_GUESS = {"anyOf": [{"type": "number"}, {"type": "array", "items": {"type": "number"}},
                    {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}],
          "description": "solve, numeric: a starting point near a root (one number per unknown; a list of such points "
                         "to try several)"}
_ORDER = {"type": "integer", "description": "differentiate: order of the derivative (1 if omitted or 0, clamped to "
                                            "1-20); series: order of the expansion (6 if omitted or 0, clamped to 1-30)"}
_DIGITS = {"type": "integer", "description": "Significant digits of the decimal values, clamped to 5-50 (omitted: the "
                                             "math.digits setting; convert_units at most 30)"}
_SOLVE_OPTIONS = {
    "domain": {"type": "string", "default": "real", "description": "real or complex (others: real)"},
    "numeric": {"type": "boolean", "default": False, "description": "Numeric roots only"},
    "guess": _GUESS}
_BOUNDS = {"lower": {"type": "string", "description": "Lower bound (with upper: definite integral)"},
           "upper": {"type": "string", "description": "Upper bound"}}
_DIRECTION = {"type": "string", "enum": ["+", "-", "+-"], "default": "+-",
              "description": "Side ('+-' = both; at oo or -oo the only possible side)"}
_TO = {"type": "string", "default": "", "description": "Target unit, e.g. 'km/h' (empty: SI base units)"}


def _args(*required: str, **properties: dict) -> dict:
    """One operation's arguments: the given properties, the named ones required."""
    return {"type": "object", "properties": properties, "required": list(required)}


def math_settings(context: ToolContext):
    from engine.core.settings import MathSettings

    services: SettingsView = context.services
    return getattr(services.settings, "math", None) or MathSettings()


def format_answer(answer: dict, operation: str) -> tuple[str, bool]:
    """The helper's JSON answer as the text the model reads (steps, result, checks, warnings) and its outcome."""
    lines = [f"math {operation}: {answer.get('result_text', '')}"]
    steps = answer.get("steps") or []
    if steps:
        lines.append("Steps:")
        for number, step in enumerate(steps, 1):
            latex = str(step.get("latex") or "")
            lines.append(f"{number}. {step.get('text', '')}" + (f"\n$$ {latex} $$" if latex else ""))
    if answer.get("result_latex"):
        lines.append(f"Result:\n$$ {answer['result_latex']} $$")
    if answer.get("decimals"):
        lines.append("Decimal values: " + "; ".join(str(d) for d in answer["decimals"]))
    checks = answer.get("checks") or []
    if checks:
        lines.append("Checks:")
        for check in checks:
            details = "; ".join(str(d) for d in check.get("details") or [])
            lines.append(f"- {check.get('solution', '')}: {OUTCOME_TEXT.get(check.get('outcome'), check.get('outcome'))}"
                         + (f" ({details})" if details else ""))
    for warning in answer.get("warnings") or []:
        lines.append(f"Note: {warning}")
    failed = answer.get("status") == "check_failed"
    if failed:
        lines.append("WARNING: a check failed: do not present this result as verified.")
    lines.append(KATEX_NOTE)
    return "\n".join(lines), not failed


def answer_record(answer: dict, operation: str) -> dict:
    """The helper's answer as the structured result (OUTPUT_SCHEMA): every value a plain string, list or boolean."""
    return {"operation": operation, "status": str(answer.get("status") or ""),
            "result": str(answer.get("result_text") or ""), "result_latex": str(answer.get("result_latex") or ""),
            "decimals": [str(value) for value in answer.get("decimals") or []],
            "checks": [{"solution": str(check.get("solution", "")), "outcome": str(check.get("outcome", "")),
                        "details": [str(detail) for detail in check.get("details") or []]}
                       for check in answer.get("checks") or [] if isinstance(check, dict)],
            "verified": answer.get("status") != "check_failed",
            "warnings": [str(warning) for warning in answer.get("warnings") or []]}


class MathTool(Tool):
    name = "math"
    group = "general"
    read_only = True                        # computes only: nothing is written outside the sandbox's scratch
    description = (
        "Mathematics computed by SymPy (units: pint) instead of mental arithmetic, for anything non-trivial: solves "
        "equations, inequalities and systems (closed form or numeric, each root checked by substitution), evaluates, "
        "simplifies, expands, factors, differentiates, integrates, limits, series, converts units. Returns the steps "
        "and LaTeX to show between $$ ... $$. Syntax: x^2, sqrt(x), exp(x), log(x), sin(x), pi, E, I, oo; equations "
        "with '='. Arguments per operation: find_tools 'math <operation>'."
    )
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    output_schema = OUTPUT_SCHEMA
    input_schema = {
        "type": "object",
        "properties": {
            # short descriptions: the catalogue below holds the detailed ones (find_tools 'math <operation>')
            "operation": {"type": "string", "enum": list(OPERATIONS), "description": "Operation"},
            "expression": {"type": "string", "description": "Expression or equation"},
            "equations": {"type": "array", "items": {"type": "string"}, "description": "solve: system"},
            "variables": {"type": "array", "items": {"type": "string"}, "description": "Unknowns"},
            "variable": {"type": "string", "description": "Variable"},
            "substitutions": {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                              "description": "evaluate: values"},
            "point": {"type": "string", "description": "limit/series point"},
            "direction": {"type": "string", "enum": ["+", "-", "+-"], "default": "+-", "description": "limit side"},
            "order": {"type": "integer", "description": "Derivative / series order"},
            "lower": {"type": "string", "description": "integrate: bound"},
            "upper": {"type": "string", "description": "integrate: bound"},
            "domain": {"type": "string", "default": "real", "description": "solve: real/complex"},
            "numeric": {"type": "boolean", "description": "solve: numeric"},
            "guess": {"type": ["number", "array"], "items": {"type": ["number", "array"]},
                      "description": "solve: start point(s)"},
            "digits": {"type": "integer", "description": "Digits, clamped 5-50"},
            "quantity": {"type": "string", "description": "e.g. '60 mile/hour'"},
            "to": {"type": "string", "default": "", "description": "Unit (empty: SI)"},
        },
        "required": ["operation"],
    }
    operation_key = "operation"
    operations = {
        "solve": OperationSpec("Equations, inequalities or a system: closed form or numeric, each root checked",
                               _args(equations=_EQUATIONS, expression=_EXPRESSION, variables=_VARIABLES,
                                     **_SOLVE_OPTIONS, digits=_DIGITS)),
        "evaluate": OperationSpec("Value of an expression, with substitutions", _args(
            "expression", expression=_EXPRESSION, substitutions=_SUBSTITUTIONS, digits=_DIGITS)),
        "simplify": OperationSpec("Simplified form of an expression", _args("expression", expression=_EXPRESSION)),
        "expand": OperationSpec("Expanded form of an expression", _args("expression", expression=_EXPRESSION)),
        "factor": OperationSpec("Factored form of an expression", _args("expression", expression=_EXPRESSION)),
        "differentiate": OperationSpec("Derivative of an expression", _args(
            "expression", expression=_EXPRESSION, variables=_VARIABLES, variable=_VARIABLE, order=_ORDER)),
        "integrate": OperationSpec("Indefinite integral, or definite with lower and upper", _args(
            "expression", expression=_EXPRESSION, variable=_VARIABLE, **_BOUNDS)),
        "limit": OperationSpec("Limit of an expression at a point", _args(
            "expression", "point", expression=_EXPRESSION, point=_POINT, variable=_VARIABLE, direction=_DIRECTION)),
        "series": OperationSpec("Series expansion of an expression around a point (0 if omitted)", _args(
            "expression", expression=_EXPRESSION, point=_POINT, variable=_VARIABLE, order=_ORDER)),
        "convert_units": OperationSpec("A quantity converted to another unit (or to SI base units)",
                                       _args(quantity=_QUANTITY, expression=_EXPRESSION, to=_TO, digits=_DIGITS)),
    }

    def permission_summary(self, arguments: dict) -> str:
        return msg("Compute ({operation}): {what}", operation=arguments.get("operation", ""),
                   what=str(arguments.get("expression") or arguments.get("equations") or arguments.get("quantity")
                            or "")[:500])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in OPERATIONS:
            return ToolResult.failure(f"unknown operation '{operation}': one of {', '.join(OPERATIONS)}")
        settings = math_settings(context)
        request = {key: arguments[key] for key in REQUEST_KEYS if arguments.get(key) not in (None, "", [])}
        request.setdefault("digits", int(settings.digits))
        if operation == "solve" and isinstance(request.get("equations"), str):
            request["equations"] = [request["equations"]]
        answer, problem = await self._compute(request, context, float(settings.timeout_s))
        if problem:
            return ToolResult.failure(problem)
        services: SettingsView = context.services
        if not answer.get("ok"):
            if answer.get("missing"):
                python = services.settings.agent.python_executable
                return ToolResult.failure(
                    f"{answer['missing']} is not installed in the agent's Python environment ({python}): the math "
                    f"tool cannot compute. Ask the user to install it there (install_package asks first). "
                    f"Detail: {answer.get('error', '')}")
            return ToolResult.failure(f"math {operation}: {answer.get('error', 'not computed')}")
        text, ok = format_answer(answer, operation)
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), ok=ok,
                          structured=answer_record(answer, operation))

    async def _compute(self, request: dict, context: ToolContext, timeout_s: float) -> tuple[dict, str]:
        """Runs the helper in the agent's Python, sandboxed: (answer, "") or ({}, why it could not run)."""
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

        services: SettingsView = context.services
        python = Path(str(services.settings.agent.python_executable))
        # The formulas come from the model: network off, only the helper (and its sampler) and the interpreter's environment readable
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[HELPER, SAMPLER, python_prefix(python)], cwd=context.workspace,
                        network=False, include_project=False, timeout_s=timeout_s)
        await context.status(msg("Computing ({operation})", operation=request.get("operation", "")))
        run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                                  context.workspace, timeout_s, workspace=context.workspace,
                                  label=f"math {request.get('operation', '')}")
        for line in reversed(run.output.splitlines()):
            if line.startswith(MARKER):
                try:
                    return json.loads(line[len(MARKER):]), ""
                except ValueError:
                    break
        if run.exit_reason == EXIT_TIMEOUT:
            return {}, (f"the computation took longer than {timeout_s:g} s (math.timeout_s) and was stopped: try "
                        "numeric=true, a simpler form, or split the problem")
        return {}, (f"the agent's Python ({python}) could not run the computation (exit {run.code}): "
                    f"{run.output.strip()[-600:]}" + (f"\n{run.note()}" if run.note() else ""))
