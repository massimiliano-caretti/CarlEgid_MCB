"""Helpers shared by the tools."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.domains.computing.julia import runtime, scripts
from engine.domains.computing.julia.project import is_julia_project
from engine.domains.computing.julia.safety import guard_julia, gpu_memory, gpu_report, uses_gpu, vram_refusal
from engine.domains.computing.julia.session import idle_seconds, julia_argv, manager
from engine.security.guards.deletion_runtime import net_guard
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.core.service_views import SettingsView


OUTPUT_TAIL_LINES = 60
KERNEL_WINDOW_S = 4 * 3600            # resource limits of a session process sized for a long working session


def julia_settings(context: ToolContext) -> Any:
    services: SettingsView = context.services
    return getattr(services.settings, "julia", None)


def _setting(context: ToolContext, name: str, default: Any) -> Any:
    return getattr(julia_settings(context), name, default)


def julia_project(context: ToolContext, raw: str = "") -> Path | None:
    """The Julia project of the call: the folder given, else the open project when it is a Julia project."""
    if raw:
        from engine.coding.workspace.paths import resolve_code_path
        path = resolve_code_path(raw, context)
        folder = path if path.is_dir() else path.parent
        for candidate in (folder, *folder.parents):
            if runtime.project_file(candidate) is not None:
                return candidate
            if context.project_root is not None and candidate == context.project_root:
                break
        return None
    root = context.project_root
    return root if root is not None and is_julia_project(root) and runtime.project_file(root) is not None else None


def missing_package(name: str, purpose: str) -> str:
    return (f"{name} is not installed in a Julia environment CarlEgid can load: ask the user to install it ({purpose}): "
            f"`{runtime.package_hint(name)}` (or offer julia_pkg action=add after the user says yes). Do not install "
            "it yourself without the user's explicit OK.")


def _threads(context: ToolContext) -> str:
    value = str(_setting(context, "threads", "auto") or "").strip()
    return value if value == "auto" or value.isdigit() else ""


def _readable(executable: str) -> list[Path]:
    """The Julia installation (outside HOME's toolchain folders it may not be visible in the sandbox) and the depot."""
    real = Path(os.path.realpath(executable))
    prefix = real.parent.parent if real.parent.name == "bin" else real.parent
    return [p for p in (prefix, runtime.depot()) if p.exists()]


def _plan(context: ToolContext, executable: str, *, cwd: Path, gpu: bool = False, host: bool = False,
          timeout_s: float, network_reason: str = ""):
    from engine.sandbox.core import PURPOSE_INSTALL, PURPOSE_SCRIPT, plan_for

    if host:
        # Approved downloads / environment changes: the user's depot must be written, so like install_package the
        # run is on the host (no isolation), with the resource limits and the run log of the sandbox
        return plan_for(context, purpose=PURPOSE_INSTALL, network=True, isolate=False, timeout_s=timeout_s,
                        network_reason=network_reason or "Julia packages (approved)")
    return plan_for(context, purpose=PURPOSE_SCRIPT, readable=_readable(executable), cwd=cwd, gpu=gpu,
                    timeout_s=timeout_s)


def _tail(text: str, lines: int = OUTPUT_TAIL_LINES) -> str:
    kept = (text or "").strip().splitlines()
    return "\n".join(kept[-lines:])


async def _run_program(tool: Tool, arguments: dict, context: ToolContext, program: str, *, project: Path | None,
                       cwd: Path, host: bool = False, label: str = "", gpu: bool = False,
                       timeout_s: float | None = None) -> tuple[Any, ToolResult | None]:
    """A one-off `julia -e <program>` under the sandbox plan, with the deletion snapshot: (SandboxRun, None) or
    (None, the refusal). What the deletion snapshot put back is in the run's note."""
    from engine.security.guards.deletion_runtime import open_net
    from engine.sandbox.core import run_sandboxed

    services: SettingsView = context.services
    executable = runtime.find_julia(services.settings)
    timeout = float(timeout_s or _setting(context, "timeout_s", 900) or 900)
    plan = _plan(context, executable, cwd=cwd, gpu=gpu, host=host, timeout_s=timeout)
    net, refusal = await open_net(tool, arguments, context, plan)
    if refusal:
        return None, refusal
    argv = julia_argv(executable, project, _threads(context)) + ["-e", scripts.with_prelude(program)]
    async with net_guard(net):                          # settled also when the run fails or is stopped
        run = await run_sandboxed(plan, argv, cwd, timeout, workspace=context.workspace, label=label or tool.name)
    if net is not None:
        run.deletion_note = await net.settle()
    return run, None


def _no_julia(context: ToolContext) -> ToolResult | None:
    services: SettingsView = context.services
    if runtime.find_julia(services.settings):
        return None
    return ToolResult.failure(runtime.missing_julia_message())


async def run_in_session(tool: Tool, arguments: dict, context: ToolContext, code: str, *,
                         guard_text: str | None = None) -> tuple[dict | None, ToolResult | None, Any]:
    """Runs Julia code in the chat's persistent session (guard, VRAM, sandbox, deletion snapshot): (reply, None,
    the snapshot handle to settle into the tool's result) or (None, the refusal, None)."""
    from engine.security.guards.deletion_runtime import open_net

    refusal = await guard_julia(tool, arguments, context, guard_text if guard_text is not None else code)
    if refusal is not None:
        return None, refusal, None
    gpu = uses_gpu(code)
    if gpu:
        cards = gpu_memory()
        too_little = vram_refusal(cards, float(_setting(context, "gpu_min_free_fraction", 0.2) or 0))
        if too_little:
            return None, ToolResult.failure(too_little), None
        await context.status(msg("GPU memory: {report}", report=gpu_report(cards)))
    services: SettingsView = context.services
    executable = runtime.find_julia(services.settings)
    project = julia_project(context)
    cwd = context.code_root
    plan = _plan(context, executable, cwd=cwd, gpu=gpu, timeout_s=KERNEL_WINDOW_S)
    net, refusal = await open_net(tool, arguments, context, plan)
    if refusal:
        return None, refusal, None
    argv = julia_argv(executable, project, _threads(context), str(_setting(context, "sysimage", "") or ""))
    env = {"CARLEGID_JULIA_REVISE": "1" if _setting(context, "revise", True) else "0"}
    async with net_guard(net):                          # settled also when the run fails or is stopped
        await context.status(msg("Running in the Julia session"))
        reply = await manager().execute(context.conversation_id, code, argv=argv, cwd=cwd,
                                        timeout_s=float(_setting(context, "timeout_s", 900) or 900), plan=plan,
                                        extra_env=env, project=str(project or ""))
    await manager().close_idle(idle_seconds(services.settings))
    return reply, None, net


def session_text(reply: dict) -> str:
    parts = [f"[{reply['notice']}]"] if reply.get("notice") else []
    if (reply.get("output") or "").strip():
        parts.append(f"--- output ---\n{reply['output'].rstrip()}")
    if reply.get("result") is not None:
        parts.append(f"--- value ---\n{reply['result']}")
    if reply.get("error"):
        parts.append(f"--- error ---\n{str(reply['error']).strip()}")
    seconds = reply.get("seconds")
    if isinstance(seconds, (int, float)) and seconds:
        parts.append(f"({seconds:.3f} s)")
    return "\n".join(parts) or "(executed, no output)"


def _unique(path: Path) -> Path:
    """A path that does not exist yet (never overwrite a file)."""
    if not path.exists():
        return path
    for index in range(2, 1000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}_{int(time.time())}{path.suffix}")


def _flat_numbers(value) -> list[float]:
    if isinstance(value, bool):
        raise ValueError("booleans are not numbers")
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, str):
        return [float(x) for x in re.split(r"[\s,;]+", value.strip()) if x]
    if isinstance(value, (list, tuple)):
        return [x for item in value for x in _flat_numbers(item)]
    raise ValueError(f"not a number or a list of numbers: {value!r}")
