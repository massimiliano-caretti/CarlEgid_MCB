"""
Persistent Python session per chat ("Code Interpreter" style).

  python_session        runs code in a kernel that keeps variables, loaded data,
                        models etc. between one call and the next; charts become images in the chat
  reset_python_session  restarts the kernel (clears the variables)

The kernel is a process of the agent's environment (sandbox/helpers/python_kernel.py),
one per chat, closed after a period of inactivity. If a command exceeds the maximum
time the kernel is terminated and recreated (the variables are lost).

Where it runs: in the open project (current folder, and the project first on sys.path so its modules import
directly, exactly like run_python), or in the working folder of the chat when no project is open; figures and files
still go to the chat's outputs/. A kernel started in another folder (a project opened or changed meanwhile) is
restarted and the reply says so. agent.python_session_in_project: false = the working folder of the chat as before.

Sandbox: like run_python (tools/sandbox.py plan, purpose "script"): network off unless the project allows it or
the user approved it for a call (the impact of the code, permissions/impact.py), resource limits, no secret
environment variables. A kernel is reused while its plan covers what the call needs; a call that needs more
(e.g. network approved now) restarts it with the wider plan and says so.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from engine.core.i18n import msg
from engine.core.platform import spawn
from engine.core.platform.os_support import kill_tree
from engine.security.guards.deletion_runtime import net_guard, open_net, settle_into
from engine.security.guards.destructive_guard import guard_tool_call
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.sandbox.core import (PURPOSE_SCRIPT, SandboxPlan, call_sandbox, complete_home_deletes, gpu_wanted, plan_for,
                                  sandbox_prefix)
from engine.core.service_views import PermissionsSandbox

KERNEL_SCRIPT = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "python_kernel.py"
MARKER = "@@CarlEgid@@"
IDLE_TIMEOUT_S = 30 * 60
KERNEL_CPU_WINDOW_S = 4 * 3600          # resource limits of a kernel sized for a long working session
REPLY_LIMIT_BYTES = 16 * 1024 * 1024


@dataclass
class KernelProcess:
    process: asyncio.subprocess.Process
    lock: asyncio.Lock
    last_used: float
    plan: SandboxPlan | None = None
    cwd: Path | None = None                 # the folder the kernel runs in (the open project, or the working folder)


def python_prefix(python: Path) -> Path:
    """The environment of an interpreter (…/env/bin/python -> …/env): visible read-only in the task sandbox."""
    real = Path(os.path.realpath(os.path.expanduser(str(python))))
    return real.parent.parent if real.parent.name == "bin" else real.parent


def session_folder(context: ToolContext) -> Path:
    """
    Where the session runs: the open project (agent.python_session_in_project, default), else the working folder of
    the chat. Relative paths, imports and the permission impact of the code all start from here.
    """
    agent = getattr(getattr(context.services, "settings", None), "agent", None)
    if not getattr(agent, "python_session_in_project", True):
        return context.workspace
    return getattr(context, "code_root", None) or context.workspace


class KernelManager:
    """One kernel per chat; created at first use, terminated on timeout, inactivity or reset."""

    def __init__(self):
        self._kernels: dict[str, KernelProcess] = {}
        self._start_lock = asyncio.Lock()

    async def _start(self, conversation_id: str, python: Path, workspace: Path, sandbox_mode: str,
                     plan: SandboxPlan | None = None, cwd: Path | None = None) -> KernelProcess:
        folder = Path(cwd or workspace)
        if plan is not None:
            prefix, env = plan.prefix, plan.environment()
        else:                                     # no plan (no caller today): the closed default, never the network
            prefix, env = sandbox_prefix(sandbox_mode, workspace, cwd=folder, network=False,
                                         readable=[python_prefix(python)]), None
        process = await spawn.start(                    # off the loop (PERF1): no uvloop fork of the whole engine
            *prefix, str(python), str(KERNEL_SCRIPT), str(workspace), str(folder),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            cwd=folder, start_new_session=True, limit=REPLY_LIMIT_BYTES,
            env={**(os.environ if env is None else env), "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg"},
        )
        kernel = KernelProcess(process, asyncio.Lock(), time.time(), plan, folder)
        self._kernels[conversation_id] = kernel
        return kernel

    async def execute(self, conversation_id: str, code: str, python: Path, workspace: Path, timeout_s: float,
                      sandbox_mode: str = "workspace", plan: SandboxPlan | None = None, cwd: Path | None = None) -> dict:
        """
        Runs the code in the chat's kernel. plan: the sandbox the kernel runs under (tools/sandbox.py); cwd: the
        folder the code runs in (default: the working folder). A running kernel whose plan does not cover the call,
        or that runs in another folder, is restarted (the reply says so in "notice").
        """
        folder = Path(cwd or workspace)
        notice = ""
        async with self._start_lock:            # check and start atomically: two calls never start two kernels
            kernel = self._kernels.get(conversation_id)
            if kernel and kernel.process.returncode is None:
                # the SAME plan only (review 2026-10-29): a kernel started with one call's approved network / folders
                # kept them for every later contained call of the chat ("covers" let the wider kernel be reused)
                if plan is not None and (kernel.plan is None or kernel.plan.key() != plan.key()):
                    notice = ("The Python session was restarted with the access of this call (network / folders): "
                              "the earlier variables are lost.")
                elif kernel.cwd is not None and Path(kernel.cwd) != folder:
                    notice = (f"The Python session was restarted in {folder} (its folder changed): the earlier "
                              "variables are lost.")
                if notice:
                    await self.reset(conversation_id)
                    kernel = None
            if not kernel or kernel.process.returncode is not None:
                kernel = await self._start(conversation_id, python, workspace, sandbox_mode, plan, folder)
        async with kernel.lock:
            kernel.last_used = time.time()
            try:
                kernel.process.stdin.write((json.dumps({"code": code}) + "\n").encode())
                await kernel.process.stdin.drain()
                reply = await asyncio.wait_for(self._read_reply(kernel), timeout=timeout_s)
            except asyncio.TimeoutError:
                await self._discard(conversation_id, kernel)
                reply = {"ok": False, "stdout": "", "result": None, "figures": [],
                         "error": f"Timed out after {timeout_s:.0f}s: session restarted, the variables are lost."}
            except (BrokenPipeError, ConnectionResetError, ValueError, asyncio.LimitOverrunError) as exc:
                # Kernel gone, or a reply line that cannot be read: never reuse a kernel out of step with us
                await self._discard(conversation_id, kernel)
                reply = {"ok": False, "stdout": "", "result": None, "figures": [],
                         "error": f"the Python session failed ({type(exc).__name__}): restarted, the variables are lost."}
            except asyncio.CancelledError:
                # Stop: the code keeps running in the kernel and its reply would be read as the next call's
                await asyncio.shield(self._discard(conversation_id, kernel))
                raise
        if notice:
            reply["notice"] = notice
        return reply

    @staticmethod
    async def _read_reply(kernel: KernelProcess) -> dict:
        while True:
            line = await kernel.process.stdout.readline()
            if not line:
                return {"ok": False, "stdout": "", "result": None, "figures": [], "error": "the kernel closed unexpectedly"}
            text = line.decode(errors="replace")
            if text.startswith(MARKER):
                reply = json.loads(text[len(MARKER):])
                if not isinstance(reply, dict):
                    raise ValueError("malformed kernel reply")
                return reply

    async def reset(self, conversation_id: str) -> None:
        await self._discard(conversation_id, self._kernels.get(conversation_id))

    async def _discard(self, conversation_id: str, kernel: KernelProcess | None) -> None:
        """Terminates THIS kernel; it leaves the chat's slot only when still registered there (a call that waited on a
        kernel replaced meanwhile never kills the chat's new kernel)."""
        if kernel is not None and self._kernels.get(conversation_id) is kernel:
            del self._kernels[conversation_id]
        if kernel and kernel.process.returncode is None:
            try:
                kill_tree(kernel.process.pid)       # the process group on POSIX, taskkill /T /F on Windows
            except ProcessLookupError:
                pass
            await kernel.process.wait()
        if kernel and getattr(kernel.plan, "container_engine", ""):
            await asyncio.shield(asyncio.to_thread(kernel.plan.release_container))   # the container outlives its client

    async def close_idle(self, idle_s: float = IDLE_TIMEOUT_S) -> None:
        """Closes the kernels unused for idle_s (0 = every idle one: "free memory now"); a running one stays."""
        now = time.time()
        for conversation_id, kernel in list(self._kernels.items()):
            if now - kernel.last_used > idle_s and not kernel.lock.locked():
                await self.reset(conversation_id)

    async def shutdown(self) -> None:
        for conversation_id in list(self._kernels):
            await self.reset(conversation_id)


class PythonSessionTool(Tool):
    name = "python_session"
    visual_output = "any"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "code"
    description = (
        "Runs Python code in the chat's PERSISTENT session (like a notebook): variables and imports stay for the next "
        "calls (lost on reset, a timeout or ~30 idle minutes). For step-by-step data analysis; one-off scripts: "
        "run_python. Returns output, last value and errors; figures are saved in outputs/. Sandboxed like run_python."
    )
    input_schema = {
        "type": "object",
        "properties": {"code": {"type": "string", "description": "Python code to run in the session"}},
        "required": ["code"],
    }
    annotations = ToolAnnotations(idempotent_hint=False)        # the session's state carries over between calls
    path_scope = "shell"
    path_arguments = ()
    default_path = "."

    def path_base(self, context: ToolContext) -> Path:
        """The folder the session runs in (session_folder): the same one run() gives the kernel."""
        return session_folder(context)

    def call_impact(self, arguments: dict, context: ToolContext):
        """What the permission dialog shows and the sandbox opens (as for run_python): paths and network of the code."""
        from engine.security.permissions.impact import python_impact

        return python_impact(str(arguments.get("code") or ""), session_folder(context))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Run in the Python session of the chat:\n\n{code}", code=arguments.get("code", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        code = str(arguments.get("code", ""))
        if not code.strip():
            return ToolResult.failure("empty code")
        folder = session_folder(context)                  # the open project (like run_python), or the working folder
        refusal = await guard_tool_call(self, arguments, context, code=code, cwd=folder)
        if refusal:                                 # destructive actions: explicit confirmation (as run_python)
            return refusal
        services: PermissionsSandbox = context.services
        settings = services.settings.agent
        from engine.tools.code.execution import cut_note, not_started, turn_limit
        limit = turn_limit(context, settings.command_timeout_s)
        if limit.too_short:                              # the caller's time budget of the turn (turn_deadline.py)
            return not_started("The code was", context)
        await context.status(msg("Running in the Python session"))
        # Sandbox like run_python: network only when the project allows it or the user approved it for this code
        opened = call_sandbox(context, self.name, arguments)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, writable=opened.writable,
                        readable=[*opened.readable, python_prefix(Path(settings.python_executable))],
                        cwd=folder, network=opened.network, network_reason=opened.network_reason,
                        gpu=gpu_wanted(settings, None, code), timeout_s=KERNEL_CPU_WINDOW_S, isolate=opened.isolate,
                        host_reasons=opened.host_reasons)
        # Deletion snapshot of the user's trees (security/deletion_runtime.py): what the code deletes without the
        # user's explicit confirmation is put back after it
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return refusal
        async with net_guard(net):                      # settled also when the run fails or is stopped
            reply = await services.kernels.execute(
                context.conversation_id, code, settings.python_executable, context.workspace, limit.seconds,
                settings.sandbox, plan=plan, cwd=folder,
            )
        parts = [f"[{reply['notice']}]"] if reply.get("notice") else []
        if reply.get("stdout"):
            parts.append(f"--- output ---\n{reply['stdout'].strip()}")
        if reply.get("result") is not None:
            parts.append(f"--- value ---\n{reply['result']}")
        if reply.get("error"):
            parts.append(f"--- error ---\n{reply['error'].strip()}{cut_note(limit, context, -1, reply['error'])}")
        figures = [Path(p) for p in reply.get("figures") or []]
        if figures:
            parts.append("--- charts ---\n" + "\n".join(str(p) for p in figures))
        output = "\n".join(parts) or "(executed, no output)"
        completed = complete_home_deletes(opened, output, plan)            # approved deletes of HOME entries
        output += f"\n{completed}" if completed else ""
        result = ToolResult(truncate(output, settings.max_tool_output_chars), ok=bool(reply.get("ok")), files=figures)
        return await settle_into(net, result)


class ResetPythonSessionTool(Tool):
    name = "reset_python_session"
    group = "code"
    description = "Restarts the chat's python_session: every variable is lost (files written stay)."
    input_schema = {"type": "object", "properties": {}}
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: PermissionsSandbox = context.services
        await services.kernels.reset(context.conversation_id)
        return ToolResult("Python session restarted.")
