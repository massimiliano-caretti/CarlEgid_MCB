"""
Engine side of the Mathematics agent (engine/domains/science/mathematics/agent.py): how the computations run and how
their answers reach the model. Other agents (physics, mechanics...) call the same mathematics through this package:

    from engine.domains.science.mathematics import compute
    text, files, ok = await compute(context, "ode_solve", {"equation": "y'' + y = 0", "initial": {...}})

  - run_helper(): one operation of carlegid_math (engine/sandbox/helpers/pylib/carlegid_math, SymPy / mpmath / NumPy /
    SciPy / NetworkX / Matplotlib in the AGENT's Python environment) through engine/sandbox/helpers/mathlab_engine.py,
    inside the task sandbox: network off, only the helper, the interpreter, the files named by the call and the
    chat's outputs folder reachable, stopped after mathematics.timeout_s;
  - format_answer(): the answer as the text the model reads: the result, its status (verified / DISAGREEMENT /
    unverified), every independent check, the declared space / model / curvature, assumptions, steps (LaTeX for
    KaTeX), created files, and the golden rule (report computed values, never numbers of its own);
  - engine/domains/science/mathematics/cas.py: the external free CAS programs (PARI/GP, GAP, Maxima, Octave, Singular, Macaulay2,
    Julia, Lean) run the same way, the best one installed for this OS chosen when the model asks for an area.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.domains.framework.domain_tool import to_json
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "mathlab_engine.py"
MARKER = "CARLEGID_MATHLAB_RESULT "
MAX_RESULT_CHARS = 24_000
STATUS_TEXT = {"verified": "VERIFIED (every independent check agrees)",
               "DISAGREEMENT": "DISAGREEMENT: an independent check does not agree — do NOT present this result as "
                               "verified; say which value you trust and why",
               "unverified": "not independently verified (no second method applied): say so"}
GOLDEN_RULE = ("Report these computed values as they are (never compute or round numbers yourself); show formulas "
               "between $$ ... $$; state the assumptions, the domain and the precision; say whether the checks agree.")


class MathematicsError(RuntimeError):
    """The computation could not run (timeout, interpreter missing, sandbox failure): the message says why."""


def mathematics_settings(settings: Any):
    from engine.core.settings import MathematicsSettings

    return getattr(settings, "mathematics", None) or MathematicsSettings()


async def run_helper(context: Any, operation: str, args: dict, timeout_s: float | None = None,
                     readable: list[Path] | None = None) -> dict:
    """Runs one carlegid_math operation sandboxed in the agent's Python: the helper's answer dict, or
    MathematicsError when it could not run at all."""
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    options = mathematics_settings(settings)
    python = Path(str(settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    request = {"operation": operation, "args": args, "outputs": str(outputs), "digits": int(options.digits),
               "seed": int(options.seed)}
    limit = float(timeout_s or options.timeout_s)
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[HELPER.parent, python_prefix(python),
                                                               *(readable or [])],
                    writable=[outputs], cwd=context.workspace, network=False, include_project=False, timeout_s=limit)
    await context.status(msg("Mathematics: computing {operation}", operation=operation.replace("_", " ")))
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              context.workspace, limit, workspace=context.workspace, label=f"mathematics {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise MathematicsError(f"the computation took longer than {limit:g} s (mathematics.timeout_s) and was "
                               "stopped: simplify the problem, use a numeric method, or split it")
    raise MathematicsError(f"the agent's Python ({python}) could not run the computation (exit {run.code}): "
                           f"{run.output.strip()[-600:]}" + (f"\n{run.note()}" if run.note() else ""))


def _json(value: Any) -> str:
    return to_json(value, indent=None, separators=(", ", ": "))


def format_answer(operation: str, answer: dict, max_chars: int = MAX_RESULT_CHARS) -> tuple[str, list[Path]]:
    """The helper's answer as the text the model reads, and the files it created."""
    from engine.tools.framework.base import truncate

    status = str(answer.get("status") or "unverified")
    lines = [f"mathematics {operation} — computed by CarlEgid ({answer.get('method') or 'carlegid_math'})."]
    if answer.get("space"):
        space = answer["space"]
        lines.append("Declared space: " + "; ".join(f"{k}: {v}" for k, v in space.items()))
    lines.append(f"Result: {_json(answer.get('result'))}")
    if answer.get("latex"):
        lines.append(f"$$ {answer['latex']} $$")
    for number, step in enumerate(answer.get("steps") or [], 1):
        latex = str(step.get("latex") or "")
        lines.append(f"Step {number}: {step.get('text', '')}" + (f"\n$$ {latex} $$" if latex else ""))
    checks = answer.get("checks") or []
    if checks:
        lines.append("Independent checks:")
        for check in checks:
            verdict = {True: "agrees", False: "DISAGREES", None: "undecided"}.get(check.get("agrees"), "undecided")
            detail = str(check.get("detail") or "")
            lines.append(f"- {check.get('method', '')}: {verdict}" + (f" ({detail})" if detail else ""))
    lines.append(f"Status: {STATUS_TEXT.get(status, status)}")
    for key, title in (("assumptions", "Assumptions"), ("notes", "Notes")):
        if answer.get(key):
            lines.append(f"{title}: " + "; ".join(str(v) for v in answer[key]))
    files = [Path(f) for f in answer.get("files") or []]
    if files:
        lines.append("Created:\n" + "\n".join(f"- {f}" for f in files))
    lines.append(GOLDEN_RULE)
    return truncate("\n".join(lines), max_chars), files


def missing_text(answer: dict, context: Any) -> str:
    """The failure text of a helper answer that names a missing library (the agent's install hint when declared)."""
    from engine.domains.framework import dependencies
    from engine.domains.science.mathematics.agent import AGENT

    module = str(answer.get("missing") or "").split(".")[0]
    dep = next((d for d in AGENT.dependencies if d.target == module), None)
    if dep is not None:
        return dependencies.missing_message(dep)
    services: SettingsView = context.services
    python = services.settings.agent.python_executable
    return (f"{module} is not installed in the agent's Python environment ({python}). Ask the user to install it "
            "there; do not install it yourself.")


async def compute(context: Any, operation: str, args: dict, timeout_s: float | None = None,
                  readable: list[Path] | None = None) -> tuple[str, list[Path], bool]:
    """One operation, formatted: (text for the model, created files, ok). Shared by every agent that needs maths."""
    try:
        answer = await run_helper(context, operation, args, timeout_s, readable)
    except MathematicsError as exc:
        return str(exc), [], False
    if not answer.get("ok"):
        if answer.get("missing"):
            return missing_text(answer, context), [], False
        return f"not computed: {answer.get('error') or 'unknown error'}", [], False
    services: SettingsView = context.services
    max_chars = int(getattr(services.settings.agent, "max_tool_output_chars", MAX_RESULT_CHARS) or
                    MAX_RESULT_CHARS)
    text, files = format_answer(operation, answer, min(max_chars, MAX_RESULT_CHARS))
    return text, files, True
