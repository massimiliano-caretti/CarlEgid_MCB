"""The JuliaReferenceTool tool."""

from __future__ import annotations

import json
import os
from pathlib import Path

from engine.core.i18n import msg
from engine.domains.computing.julia import tool_schemas as defs
from engine.security.guards.deletion_runtime import net_guard
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.computing.julia.tools.common import _flat_numbers, _setting, _tail, _unique
from engine.core.service_views import SettingsView


REFERENCE_PROGRAMS = {"octave": ("octave", ("octave-cli", "octave"), ".m", ["--no-gui", "--quiet", "--norc"]),
                      "r": ("r", ("Rscript",), ".R", ["--vanilla"])}


def compare_values(expected, actual, rtol: float = 1e-8, atol: float = 1e-12) -> dict:
    """Element-wise |actual - expected| <= atol + rtol * |expected| (numpy.isclose's rule), with the worst errors."""
    a, b = _flat_numbers(expected), _flat_numbers(actual)
    if len(a) != len(b):
        return {"equal": False, "reason": f"different lengths: {len(a)} reference values, {len(b)} ported values"}
    if not a:
        raise ValueError("no values to compare")
    abs_errors = [abs(y - x) for x, y in zip(a, b)]
    rel_errors = [e / abs(x) if x else (0.0 if e == 0 else float("inf")) for e, x in zip(abs_errors, a)]
    failing = [i for i, (x, e) in enumerate(zip(a, abs_errors)) if not e <= atol + rtol * abs(x)]
    worst = max(range(len(a)), key=lambda i: abs_errors[i])
    return {"equal": not failing, "values": len(a), "rtol": rtol, "atol": atol,
            "max_abs_error": abs_errors[worst], "max_rel_error": max(rel_errors), "worst_index": worst,
            "failing_indices": failing[:20], "failing": len(failing),
            "rule": "|ported - reference| <= atol + rtol x |reference| for every value"}


class JuliaReferenceTool(DomainTool):
    name = "julia_reference"
    group = "code"
    path_scope = "file_read"           # path: the original script read and run (the path rules see it)
    description = defs.REFERENCE_DESCRIPTION
    input_schema = defs.REFERENCE_SCHEMA
    operations, operation_key = defs.REFERENCE_OPERATIONS, "action"

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "compare":
            return msg("Compare reference and ported values")
        return msg("Run the original {language} code for comparison", language=arguments.get("language", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if arguments.get("action") == "compare":
            try:
                rtol, atol = arguments.get("rtol"), arguments.get("atol")       # 0 is a valid tolerance
                result = compare_values(arguments.get("reference"), arguments.get("ported"),
                                        1e-8 if rtol is None else float(rtol), 1e-12 if atol is None else float(atol))
            except (TypeError, ValueError) as exc:
                return ToolResult.failure(f"compare: {exc}")
            return ToolResult(json.dumps(result, indent=1))
        return await self._run_reference(arguments, context)

    async def _run_reference(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.computing.julia.agent import AGENT
        from engine.coding.workspace.paths import resolve_code_path
        from engine.core.platform.program_paths import which
        from engine.security.guards.deletion_runtime import open_net
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        language = str(arguments.get("language") or "").lower()
        if language not in REFERENCE_PROGRAMS:
            return ToolResult.failure("language must be octave (MATLAB code) or r")
        key, names, suffix, options = REFERENCE_PROGRAMS[language]
        services: SettingsView = context.services
        problem = dependencies.require(AGENT, [key], services.settings)
        if problem:
            return ToolResult.failure(problem)
        program = next((str(found) for found in (which(n) for n in names) if found), "")
        if not program:
            return ToolResult.failure(f"{names[0]} was not found on this computer")
        folder = context.workspace / "reference_runs"
        folder.mkdir(parents=True, exist_ok=True)
        readable = [Path(os.path.realpath(program)).parent.parent]
        if arguments.get("path"):
            script = resolve_code_path(str(arguments["path"]), context)
            if not script.is_file():
                return ToolResult.failure(f"file not found: {script}")
            readable.append(script.parent)
        else:
            code = str(arguments.get("code") or "")
            if not code.strip():
                return ToolResult.failure("give the code or the path of the original script")
            script = _unique(folder / f"reference{suffix}")
            script.write_text(code, encoding="utf-8")
        timeout = float(_setting(context, "timeout_s", 900) or 900)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, cwd=folder, timeout_s=timeout)
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return refusal
        await context.status(msg("Running the original code with {program}", program=Path(program).name))
        async with net_guard(net):
            run = await run_sandboxed(plan, [program, *options, str(script)], folder, timeout,
                                      workspace=context.workspace, label=self.name)
        note = await net.settle() if net is not None else ""
        extra = "; ".join(part for part in (run.note(), note) if part)
        header = f"{Path(program).name} exit code {run.code}" + (f" ({extra})" if extra else "")
        text = truncate(f"{header}\n{_tail(run.output, 200)}", services.settings.agent.max_tool_output_chars)
        return ToolResult(text) if run.code == 0 else ToolResult.failure(text)
