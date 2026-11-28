"""The JuliaPerfTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.domains.computing.julia import runtime, scripts
from engine.domains.computing.julia.safety import gpu_report, vram_refusal
from engine.domains.computing.julia import tool_schemas as defs
from engine.domains.computing.julia.tool_schemas import PERF_ACTIONS
from engine.security.guards.deletion_runtime import settle_into
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, finish

from engine.domains.computing.julia.tools.common import (
    _no_julia,
    _setting,
    _tail,
    _unique,
    julia_project,
    missing_package,
    run_in_session,
    session_text,
)
from engine.domains.computing.julia.tools import common as _common_module   # patched names: read at call time
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# julia_perf
# --------------------------------------------------------------------------- #

class JuliaPerfTool(DomainTool):
    name = "julia_perf"
    group = "code"
    keyword_only = True
    description = defs.PERF_DESCRIPTION
    input_schema = defs.PERF_SCHEMA
    operations, operation_key = defs.PERF_OPERATIONS, "action"
    path_scope = "shell"
    path_arguments = ()
    default_path = "."

    def permission_summary(self, arguments: dict) -> str:
        return msg("Julia performance: {action} {expression}", action=arguments.get("action", ""),
                   expression=arguments.get("expression") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        if action not in PERF_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(PERF_ACTIONS)}")
        missing = _no_julia(context)
        if missing:
            return missing
        expression = str(arguments.get("expression") or "").strip()
        setup = str(arguments.get("setup") or "")
        if action in ("benchmark", "type_stability", "allocations", "profile") and not expression:
            return ToolResult.failure(f"{action} needs the expression to measure")
        services: SettingsView = context.services
        available = runtime.available_packages(services.settings, julia_project(context))
        seconds = max(0.5, min(float(arguments.get("seconds") or (5 if action == "benchmark" else 3)), 120.0))
        canvas = ""
        if action == "benchmark":
            program = scripts.benchmark_program(expression, setup, seconds, "BenchmarkTools" in available)
        elif action == "type_stability":
            program = (f"{setup}\n" if setup.strip() else "") + scripts.warntype_program(expression, "JET" in available)
        elif action == "allocations":
            program = (f"{setup}\n" if setup.strip() else "") + scripts.allocations_program(expression)
        elif action == "profile":
            if "ProfileCanvas" in available:
                canvas = str(_unique(context.workspace / "outputs" / "julia_flamegraph.html"))
            program = (f"{setup}\n" if setup.strip() else "") + scripts.profile_program(expression, seconds, canvas)
        elif action == "threads":
            program = scripts.threads_program()
        else:
            cards = _common_module.gpu_memory()
            report = "VRAM: " + gpu_report(cards)
            if "CUDA" not in available:
                return ToolResult(report + "\n" + missing_package("CUDA", "GPU arrays and kernels on NVIDIA cards"))
            too_little = vram_refusal(cards, float(_setting(context, "gpu_min_free_fraction", 0.2) or 0))
            if too_little:
                return ToolResult(report + "\n" + too_little, ok=False)
            program = scripts.cuda_program()
        reply, refusal, net = await run_in_session(self, arguments, context, program,
                                                   guard_text=f"{setup}\n{expression}")
        if refusal is not None:
            return refusal
        output = reply.get("output") or ""
        found = scripts.results(output)
        if not reply.get("ok"):
            return await settle_into(net, ToolResult.failure(f"{action} failed:\n{session_text(reply)}"))
        text = self._report(action, found, output, expression)
        if action == "gpu":
            text = "VRAM before: " + gpu_report(_common_module.gpu_memory()) + "\n" + text
        files = [Path(canvas)] if canvas and Path(canvas).is_file() else []
        return await settle_into(net, finish(context, text, files))

    @staticmethod
    def _report(action: str, found: dict, output: str, expression: str) -> str:
        number = lambda key: scripts.first_number(found, key)                            # noqa: E731
        if action == "benchmark":
            lines = [f"Benchmark of {expression} ({found.get('method', ['?'])[0]}):",
                     f"- min {scripts.human_time(number('min_ns'))}, median {scripts.human_time(number('median_ns'))}, "
                     f"mean {scripts.human_time(number('mean_ns'))}, max {scripts.human_time(number('max_ns'))}",
                     f"- memory {scripts.human_bytes(number('memory_bytes'))}"
                     + (f", {int(number('allocs'))} allocations" if number('allocs') is not None else ""),
                     f"- {int(number('samples') or 0)} samples"
                     + (f" x {int(number('evals'))} evaluations" if number('evals') is not None else "")]
            return "\n".join(lines)
        if action == "type_stability":
            flagged = scripts.instability(scripts.without_results(output))
            head = (f"TYPE-UNSTABLE: {len(flagged)} line(s) with non-concrete types (CAPITALS / ::Any):\n"
                    + "\n".join(f"  {line}" for line in flagged)) if flagged else "Type-stable: every inferred type is concrete."
            opt = number("jet_opt_reports")
            if opt is not None:
                head += f"\nJET @report_opt: {int(opt)} runtime-dispatch / optimisation report(s)."
            return head + "\n\n" + _tail(scripts.without_results(output), 80)
        if action == "allocations":
            count = number("allocations")
            return (f"{expression}: {scripts.human_bytes(number('allocated_bytes'))} allocated"
                    + (f" in {int(count)} allocation(s)" if count is not None else "") + " (after a warm-up call)")
        if action == "profile":
            lines = [f"Profile of {expression}: {int(number('samples') or 0)} samples over {int(number('runs') or 0)} "
                     "runs (flat report, most samples last)"]
            lines.append(_tail(scripts.without_results(output), 45))
            if found.get("flamegraph"):
                lines.append(f"Flame graph: {found['flamegraph'][0]}")
            return "\n".join(lines)
        if action == "threads":
            return (f"Julia threads {int(number('threads') or 0)} of {int(number('cpu_threads') or 0)} CPU threads; "
                    f"BLAS threads {int(number('blas_threads') or 0)}; Distributed workers {int(number('workers') or 0)}; "
                    f"memory {number('total_memory_gb')} GB")
        functional = (found.get("cuda_functional") or ["false"])[0] == "true"
        if not functional:
            return "CUDA.functional() is false: no usable NVIDIA GPU / driver for CUDA.jl."
        return (f"CUDA device {found.get('device', ['?'])[0]}: {number('device_free_mb')} MB free of "
                f"{number('device_total_mb')} MB")
