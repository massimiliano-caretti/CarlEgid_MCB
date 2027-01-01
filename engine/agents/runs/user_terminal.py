"""
The shared terminal of a chat (T44): the web interface's panel shows the chat's shell_session terminal and background
processes live, and the owner can type a command into it.

  terminal_state(services, cid)     the persistent shell (open, folder) and the background processes (state, the local
                                    addresses they printed, their background task for Stop)
  watch(services, cid, gone)        the panel's stream: terminal_state when it changes, terminal_output with the new
                                    bytes of the shell transcript and of every log (bounded: CHUNK_BYTES per event, a
                                    long log starts from its last BACKLOG_BYTES), until the panel goes away
  run_user_command(...)             one command typed by the person, run as a shell_session 'run' call through the
                                    agent loop's OWN permission path (DirectCall, engine/agents/loop/direct_call.py):
                                    the project's toolbox, the user's rules, path rules, the impact categories (outside
                                    paths, network, installs ask), the destructive and deletion guards, the sandbox of
                                    the chat's terminal. Typing the command is the person's answer to the PLAIN dialog of
                                    shell_session (as a PreToolUse hook's "allow": permission_manager._hook_may_allow);
                                    every forced dialog still shows. It is written to the audit log (agent "terminal")
                                    and the agent is told at its next step: "[Terminal] the user ran: ... (exit N, ...)".
  stop_process(services, cid, name) stops a background process (through its background task: no wake for it)

Owner only (the routes depend on require_owner): a user connected from the network never reaches a terminal.
"""

from __future__ import annotations

import asyncio
import codecs
import re
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from engine.agents.loop.argument_check import prepare_arguments
from engine.agents.loop.direct_call import DirectCall
from engine.coding.workspace.terminal_feed import CHUNK_BYTES, BACKLOG_BYTES, UserRun, log_urls, read_log
from engine.core import stream_events
from engine.core.ids import new_id
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import ChatWorkspace, ConversationStorage, PermissionsSandbox, SandboxJobs, ToolTurn

AGENT_LABEL = "terminal"
TOOL = "shell_session"
TICK_S = 0.4
MAX_COMMAND_CHARS = 4000
SHELL = "shell"                       # the source name of the persistent shell (a background process is "bg:<name>")
EXIT_LINE = re.compile(r"^Exit code: (-?\d+)\s+\(folder: (.*)\)$")

Emit = Callable[[stream_events.StreamEvent], Awaitable[None]]


# --------------------------------------------------------------------------- #
# State of the chat's terminals
# --------------------------------------------------------------------------- #

def terminal_state(services: PermissionsSandbox, conversation_id: str) -> dict[str, Any]:
    shells = services.shells
    session = shells.current(conversation_id)
    processes = []
    for process in shells.background(conversation_id).values():
        code = process.process.returncode
        processes.append({"name": process.name, "source": f"bg:{process.name}", "command": process.command,
                          "running": code is None, "exit_code": code, "started": process.started,
                          "log_path": str(process.log_path), "urls": log_urls(process.log_path),
                          "task_id": getattr(process.task, "id", None)})
    return {"shell": {"open": session is not None, "cwd": session.cwd if session is not None else "",
                      "source": SHELL}, "processes": processes}


# --------------------------------------------------------------------------- #
# The panel's stream
# --------------------------------------------------------------------------- #

class _Source:
    """Read position and UTF-8 decoder of one source (a character cut between two chunks is never broken)."""

    def __init__(self, offset: int):
        self.offset = offset
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")


async def watch(services: PermissionsSandbox, conversation_id: str, gone: Callable[[], Awaitable[bool]],
                tick_s: float = TICK_S) -> AsyncIterator[stream_events.StreamEvent]:
    """The terminal_state / terminal_output events of the chat until `gone()` says the reader left."""
    sources: dict[tuple[str, float], _Source] = {}
    last_state = None
    while not await gone():
        state = terminal_state(services, conversation_id)
        if state != last_state:
            last_state = state
            yield stream_events.StreamEvent("terminal_state", state)
        moved = False
        transcript = services.shells.peek_transcript(conversation_id)
        if transcript is not None:
            source = sources.setdefault((SHELL, 0.0), _Source(max(transcript.start, transcript.end - BACKLOG_BYTES)))
            data, source.offset, missed = transcript.read(source.offset, CHUNK_BYTES)
            if data or missed:
                moved = True
                yield _output(SHELL, source, data, missed)
        for process in state["processes"]:
            source = sources.setdefault((process["source"], process["started"]), _Source(-1))
            data, source.offset, skipped = read_log(process["log_path"], source.offset, CHUNK_BYTES)
            if data or skipped:
                moved = True
                yield _output(process["source"], source, data, skipped)
        if not moved:
            await asyncio.sleep(tick_s)


def _output(name: str, source: _Source, data: bytes, missed: int) -> stream_events.StreamEvent:
    return stream_events.StreamEvent("terminal_output", {"source": name, "data": source.decoder.decode(data),
                                                         "offset": source.offset, "missed": missed})


# --------------------------------------------------------------------------- #
# A command typed by the person
# --------------------------------------------------------------------------- #

class UserTerminalCall(DirectCall):
    """The loop's permission path for the person's own command: their typing answers only the plain dialog."""

    def _hook_permission(self, call: dict) -> str:
        return super()._hook_permission(call) or "allow"


def code_folder(services: ConversationStorage, conversation: dict) -> Path | None:
    """The chat's code folder as its turns see it (its isolated worktree while one is active)."""
    folder = conversation.get("code_folder")
    if not folder and conversation.get("project_id"):
        project = services.projects.get(conversation["project_id"])
        folder = project.get("folder") if project else None
    path = Path(folder) if folder else None
    if path is None or not path.is_dir():
        return None
    from engine.coding.workspace.chat_worktree import active_root
    return active_root(services, conversation, path) or path


def terminal_context(services: ChatWorkspace, conversation: dict, user_id: str | None, emit: Emit) -> ToolContext:
    root = code_folder(services, conversation)
    context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=emit,
                          computer_access=True, user_id=user_id, restricted=False, project_root=root)
    context.interactive = True            # the person is at the panel: the dialogs reach them in its stream
    context.typed_by_user = True
    context.active_tools = [TOOL]
    if root is not None:
        services.guard.for_conversation(conversation["id"]).trust_folder(root)   # as a turn trusts its project
    return context


def outcome(result: ToolResult) -> tuple[bool, int | None, str, str]:
    """(the command ran, its exit code (None = timed out), its output, the folder) from shell_session's result."""
    text = result.output or ""
    first, _, rest = text.partition("\n")
    matched = EXIT_LINE.match(first.strip())
    if matched:
        return True, int(matched.group(1)), rest, matched.group(2)
    if text.startswith("timed out after"):
        return True, None, rest, ""
    return False, None, text, ""


async def run_user_command(services: ToolTurn, conversation: dict, user_id: str | None, command: str,
                           emit: Emit) -> dict[str, Any]:
    """The person's command (module docstring); the terminal_result payload."""
    command = (command or "").strip()
    if not command or len(command) > MAX_COMMAND_CHARS:
        return {"ok": False, "ran": False, "exit_code": None, "output": "empty or too long command", "cwd": ""}
    tool = services.tools.get(TOOL)
    if tool is None:
        return {"ok": False, "ran": False, "exit_code": None, "output": "the chat terminal is not available", "cwd": ""}
    from engine.agents.tool_choice import toolbox
    if toolbox.blocks(toolbox.policy_for_conversation(services, conversation), "computer_access"):
        return {"ok": False, "ran": False, "exit_code": None, "cwd": "",
                "output": "the project of this chat turns computer access off"}
    context = terminal_context(services, conversation, user_id, emit)
    runner = UserTerminalCall(services, context, {TOOL: tool}, AGENT_LABEL)
    call = {"id": f"terminal-{new_id()}", "name": TOOL, "arguments": {"action": "run", "command": command}}
    prepare_arguments(runner, [call])
    result, denied = await runner._run_tool_safely(call)
    runner._record_audit(call, result, denied)
    ran, code, output, cwd = outcome(result)
    if ran and not denied:
        services.shells.note_user_run(conversation["id"], UserRun(command, code, output, cwd, time.time()))
    return {"ok": bool(result.ok), "ran": ran and not denied, "exit_code": code, "output": output, "cwd": cwd}


async def stop_process(services: SandboxJobs, conversation_id: str, name: str) -> bool:
    process = services.shells.background(conversation_id).get(name)
    if process is None:
        return False
    task = getattr(process, "task", None)
    registry = getattr(services, "background_tasks", None)
    if task is not None and registry is not None and task.running:
        return await registry.stop(conversation_id, task.id)
    return await services.shells.stop_background(conversation_id, name)
