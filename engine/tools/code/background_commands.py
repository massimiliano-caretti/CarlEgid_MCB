"""
run_shell's background commands (agent.background_commands, off by default): Claude Code's "run in background" for
the coding agent, with no new tool and no new argument.

  long_lived(command, cwd)   a line that runs until it is stopped: a development server (server_launch: flask run,
                             uvicorn, npm run dev, vite, python -m http.server, python app.py whose file serves...) or a
                             watcher (tail -f, nodemon, --watch, docker compose up, journalctl -f...)
  launch(context, command, cwd)  how run_shell runs a line: None = as before; else a Launch whose `adopt` takes the
                             process over at its time limit (run_process(adopt=...)), and whose `timeout_s` is the
                             first look of a long-lived line (background_commands_first_look_s) instead of its limit
  Launch.result(...)         the tool result of a command moved to the background: its name, PID, log and the
                             output so far, and how to read / stop it (shell_session logs / stop name=<name>, or
                             `tail -n 50 <log>`); shell_session is enabled for the next steps when the turn lacks it
  stop_for_chat(shells, cid)     stops the chat's background commands (its project closed or changed)

The process keeps the sandbox it started in (the same plan, prefix, environment and resource limits as any run_shell
call; a long-lived line gets the CPU window of shell_session start). Its output is copied into
<working folder>/logs/<name>.log (O_APPEND; at most background_commands_log_mb, the rest is still read so the process
never blocks). It becomes a named background process of the chat terminal (ShellSessionManager.adopt_background) and a
background task of the chat (background_registry: exit notes, the idle chat's wake, the Code dialog's list and Stop),
so shell_session list / logs / watch / stop reach it under its name. It is stopped: by shell_session stop, when the chat
is deleted (ShellSessionManager.close_conversation), when its project is closed or changed (stop_for_chat), at engine
shutdown (ShellSessionManager.shutdown), and after background_commands_max_minutes. At most background_commands_max run
per user: beyond, a server line is refused as before and a command at its limit is stopped as before, with a note.

Not taken over: container sandbox backends and the session container (their runs are removed at their limit), network
users' turns (restricted), remote workspaces. The deletion snapshot of the call (security/deletion_runtime.py) settles
when the call returns, as for shell_session start: what the process does later is guarded by the sandbox alone.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.service_views import PermissionsSandbox
from engine.tools.code import server_launch

logger = logging.getLogger(__name__)

PREFIX = "bg-"
READ_CHUNK = 65536
# A watcher: a program that follows something until it is stopped, at a command position (server_launch.COMMAND_START)
WATCHER = re.compile(server_launch.COMMAND_START + r"(?:tail\s+(?:\S+\s+)*?(?:-[a-zA-Z]*[fF]\b|--follow\b)|"
                     r"(?:journalctl|docker\s+logs|kubectl\s+logs|podman\s+logs)\s+(?:\S+\s+)*?(?:-f\b|--follow\b)|"
                     r"nodemon\b|watchexec\b|watchmedo\b|cargo\s+watch\b|watch\s+-n\s|"
                     r"(?:docker|podman)[ -]compose\s+(?:\S+\s+)*?up\b(?!.*\s(?:-d|--detach)\b))"
                     r"|\s--watch\b", re.MULTILINE)
MOVED = ("Running in the background as {name} (PID {pid}): {why}.\nLog: {log}\n"
         "Read it: shell_session action=logs name={name} (or tail -n 50 \"{log}\"); stop it: shell_session action=stop "
         "name={name}. It stops by itself {lifetime}when this chat is deleted or its project closes.")
WHY_LONG = "a long-lived command, still running after {seconds} s"
WHY_LIMIT = "still running at its {seconds} s time limit, so it was not stopped"
NOT_MOVED = ("[not moved to the background: {count} background commands of yours are already running (the limit); "
             "stop one with shell_session action=stop name=<name>]")
LOG_FULL = b"\n[CarlEgid: the log reached its size limit (agent.background_commands_log_mb); later output is dropped]\n"
EXPIRED = "\n[CarlEgid: stopped after {minutes:g} minutes in the background (agent.background_commands_max_minutes)]\n"

_TASKS: set[asyncio.Task] = set()            # the pumps and timers of the processes taken over (kept referenced)


def long_lived(command: str, cwd: Path | None) -> bool:
    """A line that serves or watches until it is stopped (and is not already sent to the background with & / nohup)."""
    if server_launch.BACKGROUND.search(command or ""):
        return False
    return bool(server_launch.shell_server(command) or WATCHER.search(command or "")
                or server_launch.shell_script_server(command, cwd))


def _agent(context: Any) -> Any:
    services = getattr(context, "services", None)
    return getattr(getattr(services, "settings", None), "agent", None)


def enabled(context: Any) -> bool:
    """On for this turn: the setting, a terminal manager, not a network user's turn, not a remote workspace."""
    agent = _agent(context)
    return (bool(getattr(agent, "background_commands", False)) and getattr(context.services, "shells", None) is not None
            and not getattr(context, "restricted", False) and getattr(context, "remote", None) is None)


def running_for_user(context: Any) -> int:
    """The user's background commands still running (every chat), from the background tasks of the chats."""
    registry = getattr(context.services, "background_tasks", None)
    if registry is not None:
        return sum(1 for task in registry.running()
                   if task.label.startswith(PREFIX) and task.user_id == getattr(context, "user_id", None))
    sandbox: PermissionsSandbox = context.services
    processes = sandbox.shells.background(context.conversation_id).values()
    return sum(1 for p in processes if p.name.startswith(PREFIX) and p.process.returncode is None)


def room(context: Any) -> bool:
    """A background command may start now (on, and under the per-user cap)."""
    return enabled(context) and running_for_user(context) < int(getattr(_agent(context), "background_commands_max", 3))


@dataclass
class Launch:
    """One run_shell call that may go on in the background (adopt is run_process's `adopt`)."""
    context: Any
    command: str
    long_lived: bool
    first_look_s: float
    name: str = field(default_factory=lambda: PREFIX + secrets.token_hex(3))
    plan: Any = None                        # set by run_shell once its plan is made (its scope is released at the end)
    adopted: bool = False
    refused: int = 0                        # the per-user count that stopped a take-over (0 = none refused)
    pid: int = 0
    log_path: Path | None = None

    def plan_timeout_s(self) -> float | None:
        """The resource limits' window of its plan: a long-lived line gets shell_session start's (None = as before)."""
        if not self.long_lived:
            return None
        from engine.tools.code.shell_session import BACKGROUND_CPU_WINDOW_S
        return BACKGROUND_CPU_WINDOW_S

    def timeout_s(self, asked: float) -> float:
        """A long-lived line: its first look; any other: its own time limit."""
        return min(asked, self.first_look_s) if self.long_lived else asked

    def __call__(self, process: Any, captured: Any) -> bool:
        """At the time limit (synchronous, on the loop): take the process over, or False (it is stopped as before)."""
        context = self.context
        count = running_for_user(context)
        if count >= int(getattr(_agent(context), "background_commands_max", 3)):
            self.refused = count
            return False
        if process.stdout is None:
            return False
        agent = _agent(context)
        cap = int(float(getattr(agent, "background_commands_log_mb", 50) or 0) * 2**20)
        first = captured.data()
        if cap > 0 and len(first) >= cap:
            first = first[:cap] + LOG_FULL
        log_path = context.workspace / "logs" / f"{self.name}.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handle = log_path.open("ab")                     # O_APPEND: the lifetime note never overwrites output
            handle.write(first)
            handle.flush()
        except OSError as exc:
            logger.warning("Background command %s: log not opened, stopped as before: %s", self.name, exc)
            return False
        sandbox: PermissionsSandbox = context.services
        manager = sandbox.shells
        try:
            entry = manager.adopt_background(context.conversation_id, self.name, self.command, process, log_path,
                                             plan=self.plan)
        except ValueError:
            handle.close()
            return False
        from engine.tools.code.shell_session import register_background
        register_background(getattr(context.services, "background_tasks", None), manager, entry, context)
        _keep(_pump(process, handle, len(first), cap, self.plan, self.name))
        minutes = float(getattr(agent, "background_commands_max_minutes", 0) or 0)
        if minutes > 0:
            _keep(_expire(manager, context.conversation_id, entry, minutes, log_path))
        self.adopted, self.pid, self.log_path = True, int(process.pid), log_path
        logger.info("Background command %s (PID %s) taken over: %s", self.name, process.pid, self.command[:200])
        return True

    def result(self, output: str, limit: int, asked_s: float) -> "Any":
        """The tool result of the command moved to the background (the output so far, cut like any output)."""
        from engine.coding.analysis.output_digest import command_observation
        from engine.tools.framework.base import ToolResult
        from engine.tools.framework.receipts import process_running

        minutes = float(getattr(_agent(self.context), "background_commands_max_minutes", 0) or 0)
        why = (WHY_LONG.format(seconds=f"{self.first_look_s:g}") if self.long_lived
               else WHY_LIMIT.format(seconds=f"{asked_s:g}"))
        text = MOVED.format(name=self.name, pid=self.pid, why=why, log=self.log_path,
                            lifetime=f"after {minutes:g} minutes, " if minutes > 0 else "")
        text += "\n--- output so far ---\n" + command_observation(output.strip() or "(no output yet)", limit)
        active = getattr(self.context, "active_tools", None)
        enable = ["shell_session"] if active is not None and "shell_session" not in active else None
        return ToolResult(text, enable_tools=enable, receipts=[process_running(self.pid, log=self.log_path)])

    def refusal_note(self) -> str:
        return NOT_MOVED.format(count=self.refused) if self.refused else ""


def launch(context: Any, command: str, cwd: Path | None) -> Launch | None:
    """How run_shell runs `command`: None when the feature is off for this turn."""
    if not enabled(context):
        return None
    look = float(getattr(_agent(context), "background_commands_first_look_s", 10) or 10)
    return Launch(context, command, long_lived(command, cwd), max(1.0, look))


def _keep(coroutine) -> None:
    task = asyncio.get_running_loop().create_task(coroutine)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def _pump(process: Any, handle: Any, written: int, cap: int, plan: Any, name: str) -> None:
    """Copies the rest of the output into the log (at most `cap` bytes), then releases the run's scope."""
    full = cap > 0 and written >= cap
    try:
        while chunk := await process.stdout.read(READ_CHUNK):
            if full:
                continue                                    # still read: a full pipe would block the process
            if cap > 0 and written + len(chunk) >= cap:
                chunk, full = chunk[:max(0, cap - written)] + LOG_FULL, True
            handle.write(chunk)
            handle.flush()
            written += len(chunk)
        await process.wait()
    except asyncio.CancelledError:
        raise
    except (OSError, ValueError) as exc:
        logger.warning("Background command %s: output no longer copied: %s", name, exc)
    finally:
        handle.close()
    unit = getattr(plan, "unit", None)
    if unit:
        from engine.sandbox.core.exits import release_unit
        await asyncio.to_thread(release_unit, unit)


async def _expire(manager: Any, conversation_id: str, entry: Any, minutes: float, log_path: Path) -> None:
    """Stops the process after its lifetime (unless it ended, or a later process took its name)."""
    await asyncio.sleep(minutes * 60)
    if manager.background(conversation_id).get(entry.name) is not entry or entry.process.returncode is not None:
        return
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(EXPIRED.format(minutes=minutes))
    except OSError:
        pass
    logger.info("Background command %s stopped after %g minutes", entry.name, minutes)
    await manager.stop_background(conversation_id, entry.name)


async def stop_for_chat(manager: Any, conversation_id: str) -> int:
    """Stops the chat's background commands (its project was closed or changed) through the chat terminals'
    manager (ShellSessionManager; None = none); how many were running."""
    if manager is None:
        return 0
    names = [name for name, entry in manager.background(conversation_id).items()
             if name.startswith(PREFIX) and entry.process.returncode is None]
    for name in names:
        await manager.stop_background(conversation_id, name)
    return len(names)


__all__ = ["Launch", "PREFIX", "WATCHER", "enabled", "launch", "long_lived", "room", "running_for_user",
           "stop_for_chat"]
