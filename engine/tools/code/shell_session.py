"""
shell_session tool: persistent terminal of the chat (see coding/shell_sessions.py).

  run         runs a command in the chat's shell (cd, export, source venv... persist)
  start       starts a long command in the background with a name (e.g. a development server)
  logs        log of a background process: the first time its head, then a short tail
              (4 lines while it runs, 20 when it has ended), always with the log path
  stop        stops a background process
  list        background processes and watches of the chat
              (each 'start' is also a background task of the chat: engine/agents/runs/background_registry.py)
  watch       streams the new lines of a background process's output (name) or of a project file (path) that match
              `on` / `until` to the model without blocking it (tools/code/shell_watch.py; a background task "watch")
  unwatch     stops a watch
  reset       closes the shell (the next one starts from scratch)

Sandbox (tools/sandbox.py, purpose "session"): the shell and the background processes run inside the chat's
sandbox prefix with the resource limits and without the secret environment variables. A command whose approved
impact needs more than the shell has (paths outside the project, the host for git remotes...) runs once in its own
sandbox with exactly that access, in the shell's current folder, and leaves the persistent shell untouched.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path

from engine.agents.runs.background_registry import KIND_SHELL
from engine.coding.analysis.output_digest import command_observation, log_observation, tail_view
from engine.core.i18n import msg
from engine.security.guards.deletion_runtime import net_guard, open_net, settle_into
from engine.security.guards.destructive_guard import guard_tool_call, session_cwd
from engine.coding.workspace.scratch import scratch_dir
from engine.coding.workspace.terminal_feed import command_header, exit_footer
from engine.tools.code import shell_outcome, shell_watch
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.sandbox.core import (PURPOSE_SESSION, CallSandbox, SandboxPlan, call_sandbox, complete_home_deletes,
                                  gpu_wanted, plan_for, run_sandboxed)
from engine.core.service_views import PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 300
MAX_TIMEOUT_S = 3600
BACKGROUND_CPU_WINDOW_S = 24 * 3600          # resource limits of a background process sized for a long-lived server
MAX_LOG_LINES = 200
EXPLICIT_TAIL_WINDOW = 256 * 1024


def _tail_bytes(path: Path, window: int) -> bytes:
    """The last `window` bytes of a log (a server's log can be huge: never read whole)."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - window))
            return handle.read()
    except OSError:
        return b""


def session_plan(context: ToolContext, opened: CallSandbox | None, timeout_s: float, cwd: Path | None = None) -> SandboxPlan:
    """The sandbox plan of the chat's terminal (opened: the extra access approved for one call)."""
    services: SettingsView = context.services
    agent = services.settings.agent
    opened = opened or CallSandbox()
    return plan_for(context, purpose=PURPOSE_SESSION, writable=opened.writable, readable=opened.readable,
                    cwd=cwd or context.code_root, network=opened.network, network_reason=opened.network_reason,
                    gpu=gpu_wanted(agent, None), timeout_s=timeout_s, isolate=opened.isolate,
                    host_reasons=opened.host_reasons)


def register_background(registry, manager, process, context: ToolContext) -> None:
    """The process as a background task of the chat (its end can wake the idle chat: agent.background_wake)."""
    if registry is None:
        return
    conversation, name = context.conversation_id, process.name

    async def stop() -> bool:                  # only this process: a later one with the same name is another task
        return manager.background(conversation).get(name) is process and \
            await manager.stop_background(conversation, name)

    process.task = registry.register(conversation, KIND_SHELL, name, command=process.command,
                                     output_path=process.log_path, user_id=context.user_id,
                                     restricted=bool(getattr(context, "restricted", False)),
                                     wait=process.process.wait, stop=stop)
    process.task.on_noticed = lambda: setattr(process, "exit_noticed", True)


def record_outside_run(manager, conversation: str, command: str, code: int | None, output: str, by_user: bool) -> None:
    """A command run once outside the persistent shell still shows in the chat's shared terminal (T44)."""
    feed = manager.transcript(conversation) if hasattr(manager, "transcript") else None
    if feed is not None:
        for part in (command_header(command, by_user), (output or "").encode(errors="replace"), exit_footer(code)):
            feed.append(part)


def _catalogue(properties: dict) -> dict[str, OperationSpec]:
    """Per-action arguments of shell_session (what run() needs for each action)."""
    actions = (
        ("run", "Run a command in the persistent shell", ("command", "timeout", "network", "network_reason"),
         ("command",)),
        ("start", "Start a named background process", ("command", "name", "network", "network_reason"),
         ("command", "name")),
        ("logs", "Output of a background process", ("name", "lines"), ("name",)),
        ("stop", "Stop a background process", ("name",), ("name",)),
        ("list", "The chat's background processes and watches", (), ()),
        ("reset", "Close the shell (the next command starts afresh)", (), ()),
        ("watch", "Tell new output lines matching a regex, without blocking (a background process or a file)",
         ("name", "path", "on", "until", "timeout"), ()),
        ("unwatch", "Stop a watch", ("name", "path"), ()))
    return {action: OperationSpec(summary, {"type": "object", "properties": {key: properties[key] for key in keys},
                                            "required": list(required)},
                                  path_arguments=("path",) if "path" in keys else ())
            for action, summary, keys, required in actions}


class ShellSessionTool(Tool):
    name = "shell_session"
    path_scope = "shell"
    path_arguments = ()
    default_path = "."
    group = "code"
    description = (
        "PERSISTENT terminal of the chat (bash; Windows: PowerShell): folder, variables, environments persist. 'run' a "
        "command; 'start' a named background one ('npm run dev'); 'logs'; 'stop'; 'list'; 'reset'; 'watch' a name or "
        "path: lines matching on/until come as notes. Starts in the open project. Network: network=true with a reason "
        "(asks; runs once outside the terminal)."
    )
    _PROPERTIES = {
        "action": {"type": "string", "enum": ["run", "start", "logs", "stop", "list", "reset", "watch", "unwatch"],
                   "description": "What to do"},
        "command": {"type": "string", "description": "Shell command (run, start)"},
        "name": {"type": "string", "description": "Name of the background process (start, logs, stop, watch)"},
        "timeout": {"type": "integer", "default": DEFAULT_TIMEOUT_S, "description": "Maximum seconds for 'run' "
                                                                                  "(clamped to 5-3600); of a 'watch' "
                                                                                  "(default 600)"},
        "path": {"type": "string", "description": "watch: a file of the project (its new lines) instead of a process"},
        "on": {"type": "string", "description": "watch: regex of the lines to be told"},
        "until": {"type": "string", "description": "watch: regex whose line is told and ends the watch"},
        "lines": {"type": "integer", "description": f"Show the last N log lines, clamped to 1-{MAX_LOG_LINES} "
                                                   "(omitted: head first, then tail)"},
        "network": {"type": "boolean", "default": False,
                    "description": "The command needs the Internet (asks the user; run and start)"},
        "network_reason": {"type": "string", "description": "Why the network is needed"},
    }
    # short descriptions; the catalogue keeps the detailed ones (find_tools 'shell_session <action>')
    input_schema = {"type": "object", "required": ["action"], "properties": brief_properties(_PROPERTIES, {
        "action": "Action", "command": "Command", "name": "Background process", "timeout": "run: s, clamped 5-3600",
        "lines": "logs: last N", "network": "Needs the Internet (asks)", "network_reason": "Why",
        "path": "watch: file", "on": "watch: regex", "until": "watch: end regex"})}
    operation_key = "action"
    operations = _catalogue(_PROPERTIES)
    annotations = ToolAnnotations(idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action")
        if action == "start":
            return msg("Run in the background in the chat terminal:\n\n$ {command}", command=arguments.get("command", ""))
        if action == "run":
            return msg("Run in the chat terminal:\n\n$ {command}", command=arguments.get("command", ""))
        if action == "watch":
            return msg("Chat terminal: watch {target} for {pattern}",
                       target=arguments.get("name") or arguments.get("path") or "",
                       pattern=" / ".join(str(arguments[key]) for key in ("on", "until") if arguments.get(key)))
        return msg("Chat terminal: {action} {name}", action=action, name=arguments.get("name") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: PermissionsSandbox = context.services
        manager = services.shells
        action = arguments.get("action")
        conversation = context.conversation_id
        if action == "reset":
            await manager.reset(conversation)
            return ToolResult("Terminal closed: the next command starts again from the project.")
        registry = getattr(context.services, "background_tasks", None)
        if action == "list":
            processes = manager.background(conversation)
            watches = shell_watch.watch_lines(registry, conversation)
            if not processes and not watches:
                return ToolResult("No background processes.")
            for process in processes.values():
                if process.process.returncode is not None:
                    process.mark_noticed()                                   # seen here
            return ToolResult("\n".join([
                *(f"- {p.name}: {'running' if p.process.returncode is None else f'ended (code {p.process.returncode})'}, "
                  f"for {int(time.time() - p.started)} s: {p.command}" for p in processes.values()), *watches]))
        name = re.sub(r"[^\w-]+", "_", str(arguments.get("name") or "")).strip("_")[:40]
        if action == "watch":
            return await shell_watch.watch(arguments, context, manager, registry, name)
        if action == "unwatch":
            return await shell_watch.unwatch(arguments, context, registry, name)
        if action in ("logs", "stop"):
            if not name:
                return ToolResult.failure("give the name of the process (name)")
            if action == "stop":
                stopped = await manager.stop_background(conversation, name)
                return ToolResult(f"Process {name} stopped." if stopped else f"No process named {name}.", ok=stopped)
            process = manager.background(conversation).get(name)
            if not process:
                return ToolResult.failure(f"no process named {name}")
            running = process.process.returncode is None
            state = "running" if running else f"ended (code {process.process.returncode})"
            if not running:
                process.mark_noticed()                                       # the model sees that it ended
            if arguments.get("lines"):
                lines = min(max(int(arguments.get("lines") or 60), 1), MAX_LOG_LINES)
                data = _tail_bytes(process.log_path, EXPLICIT_TAIL_WINDOW)
                log = tail_view(data, lines, EXPLICIT_TAIL_WINDOW) if data else ""
                return ToolResult(f"{name} ({state}), last {lines} lines of {process.log_path}:\n{log}")
            view = log_observation(process.log_path, first=not process.observed, running=running)
            process.observed = True
            return ToolResult(f"{name} ({state}, for {int(time.time() - process.started)} s)\n{view}")

        command = str(arguments.get("command") or "").strip()
        if not command:
            return ToolResult.failure("empty command")
        # Destructive actions: explicit confirmation with a preview (security/destructive_guard.py)
        refusal = await guard_tool_call(self, arguments, context, command=command,
                                        cwd=context.code_root if action == "start" else session_cwd(context))
        if refusal:
            return refusal
        # Sandbox of the call: exactly what the user approved for it (permissions/impact.py), on top of the chat's
        opened = call_sandbox(context, self.name, arguments)
        extra = bool(opened.writable or opened.readable or not opened.isolate or opened.network)
        if action == "start":
            if not name:
                return ToolResult.failure("give the process a name (name), e.g. 'server'")
            plan = session_plan(context, opened, BACKGROUND_CPU_WINDOW_S)
            try:
                process = await manager.start_background(conversation, name, command, context.code_root,
                                                         context.workspace / "logs", plan=plan)
            except ValueError as exc:
                return ToolResult.failure(str(exc))
            register_background(registry, manager, process, context)
            from engine.tools.framework.receipts import process_running    # still alive a moment later (SG-2)
            return ToolResult(f"Started in the background: '{name}' (PID {process.process.pid}). Output in {process.log_path}: "
                              "read it with action='logs'.",
                              receipts=[process_running(process.process.pid, log=process.log_path)])
        from engine.tools.code.execution import cut_note, not_started, turn_limit
        turn_time = turn_limit(context, min(max(int(arguments.get("timeout") or DEFAULT_TIMEOUT_S), 5), MAX_TIMEOUT_S),
                               asked=bool(arguments.get("timeout")))
        if turn_time.too_short:                          # the caller's time budget of the turn (turn_deadline.py)
            return not_started("The command was", context)
        timeout = int(turn_time.seconds) if turn_time.clamped else turn_time.seconds
        limit = services.settings.agent.max_tool_output_chars
        log_path = context.workspace / "logs" / f"{datetime.now():%Y%m%d_%H%M%S_%f}_session.log"
        base = session_plan(context, None, MAX_TIMEOUT_S)
        cwd = session_cwd(context)
        needed = session_plan(context, opened, MAX_TIMEOUT_S, cwd) if extra else base
        await context.status(f"$ {command[:120]}")
        if not base.covers(needed):
            # More than the persistent shell may do: this command alone, in its own sandbox, from the shell's folder
            net, refusal = await open_net(self, arguments, context, needed)     # deletion snapshot of the user's trees
            if refusal:
                return refusal
            async with net_guard(net):                  # settled also when the run fails or is stopped
                run = await run_sandboxed(needed, command, cwd, timeout, workspace=context.workspace,
                                          dependency_root=context.project_root, label=command,
                                          extra_env={"CARLEGID_SCRATCH": str(scratch_dir(context))})
            record_outside_run(manager, conversation, command, run.code, run.output, context.typed_by_user)
            note = ("\n[ran once outside the persistent terminal with the access approved for it: its cd/export do "
                    "not carry over]") + (f"\n{run.note()}" if run.note() else "")
            completed = complete_home_deletes(opened, run.output, needed)  # approved deletes of HOME entries
            note += f"\n{completed}" if completed else ""
            if run.code == -1 and run.output.startswith("Timed out"):
                note += cut_note(turn_time, context, run.code, run.output)
                return await settle_into(net, ToolResult.failure(f"timed out after {timeout} s.{note}"
                                                                   + ("\nExit code: -1" if turn_time.clamped else "")))
            return await settle_into(net, ToolResult(f"Exit code: {run.code}   (folder: {cwd})\n"
                                                     f"{command_observation(run.output or '(no output)', limit, log_path)}"
                                                     f"{note}", ok=run.code == 0))
        session = await manager.session(conversation, context.code_root, plan=base)
        # Deletion snapshot around the command sent to the persistent shell (the shell's own plan: what it may write)
        net, refusal = await open_net(self, arguments, context, base, extra_roots=[cwd] if not base.isolated else [])
        if refusal:
            return refusal
        async with net_guard(net):                      # settled also when the run fails or is stopped
            code, output, cwd = await session.run(command, timeout, by_user=context.typed_by_user)
        if code is None:
            await manager.reset(conversation)
            if turn_time.clamped:                        # "Exit code: -1": a test command here is not run, not failed
                return await settle_into(net, ToolResult(
                    f"Exit code: -1   (folder: {cwd})\nTerminal closed.{cut_note(turn_time, context, -1, 'Timed out')}\n"
                    f"{command_observation(output, limit // 2, log_path)}", ok=False))
            return await settle_into(net, ToolResult.failure(
                f"timed out after {timeout} s: terminal closed. For long commands use "
                f"action='start'.\n{command_observation(output, limit // 2, log_path)}"))
        reported = shell_outcome.reported(command, output) if code == 0 else ""     # "Could not install packages", exit 0
        return await settle_into(net, ToolResult(
            f"Exit code: {code}   (folder: {cwd})\n{command_observation(output or '(no output)', limit, log_path)}"
            + (f"\n{reported}" if reported else ""), ok=code == 0 and not reported))
