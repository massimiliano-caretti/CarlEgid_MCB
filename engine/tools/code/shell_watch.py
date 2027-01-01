"""
shell_session action='watch' / 'unwatch': a streaming watch of a background process's output or of a file of the
project (engine/agents/runs/output_watch.py), registered as a background task of the chat (kind "watch"), so it is
listed with them (GET /api/chat/{id}/background-tasks) and stopped through the same route.

  watch    name (a background process of the chat terminal: its log from the start) or path (a file inside the
           project or the chat's working folder: what is written from now on); `on` (regex: lines told) and / or
           `until` (regex: its line is told and the watch ends); timeout (s, default 600, at most 3600). A new watch
           of the same target replaces the running one; at most MAX_WATCHES_PER_CHAT run at once.
  unwatch  stops the watch of that name / path (stopping the process ends its watch too, silently).
"""

from __future__ import annotations

from pathlib import Path

from engine.agents.runs.background_registry import KIND_WATCH, STOPPED, BackgroundTaskRegistry
from engine.agents.runs.output_watch import DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S, OutputWatch, compile_pattern
from engine.tools.framework.base import ToolContext, ToolResult, resolve_target

MAX_WATCHES_PER_CHAT = 8


# --------------------------------------------------------------------------- #
# The target: a background process or a file of the project
# --------------------------------------------------------------------------- #

def _file_target(raw: str, context: ToolContext) -> Path:
    """The file to watch, inside the project or the chat's working folder (ValueError otherwise)."""
    from engine.tools.files.files import is_sensitive_path

    path = resolve_target(raw, context.code_root)
    roots = [Path(root).resolve() for root in (context.code_root, context.workspace) if root]
    if not any(path == root or path.is_relative_to(root) for root in roots):
        raise ValueError("watch only files inside the project or the chat's working folder")
    if is_sensitive_path(str(path)):
        raise ValueError("a sensitive file cannot be watched")
    if path.is_dir():
        raise ValueError(f"{path} is a folder: watch a file")
    return path


def label_of(name: str, path: str) -> str:
    return f"watch:{name}" if name else f"watch:{Path(path).name}"


def running_watch(registry: BackgroundTaskRegistry, conversation_id: str, label: str):
    return next((task for task in registry.tasks(conversation_id)
                 if task.kind == KIND_WATCH and task.running and task.label == label), None)


# --------------------------------------------------------------------------- #
# The actions
# --------------------------------------------------------------------------- #

async def watch(arguments: dict, context: ToolContext, manager, registry: BackgroundTaskRegistry | None,
                name: str) -> ToolResult:
    if registry is None:
        return ToolResult.failure("background tasks are not available here")
    raw_path = str(arguments.get("path") or "").strip()
    if bool(name) == bool(raw_path):
        return ToolResult.failure("give the background process (name) or a file (path) to watch, one of them")
    try:
        on, until = compile_pattern(arguments.get("on")), compile_pattern(arguments.get("until"))
    except ValueError as exc:
        return ToolResult.failure(str(exc))
    if on is None and until is None:
        return ToolResult.failure("give a regex: 'on' (lines to be told) and / or 'until' (ends the watch)")
    try:
        timeout = min(max(float(arguments.get("timeout") or DEFAULT_TIMEOUT_S), 5.0), MAX_TIMEOUT_S)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_S
    conversation = context.conversation_id
    label = label_of(name, raw_path)
    if name:
        process = manager.background(conversation).get(name)
        if process is None:
            running = ", ".join(manager.background(conversation))
            return ToolResult.failure(f"no background process named {name}"
                                      + (f" (running: {running})" if running else " (start one with action='start')"))
        source = process.task
        observer = OutputWatch(label, process.log_path, on=on, until=until, timeout_s=timeout, from_start=True,
                               returncode=lambda: process.process.returncode,
                               source_stopped=lambda: source is not None and source.status == STOPPED)
    else:
        if context.restricted:
            return ToolResult.failure("watching a file needs access to this computer")
        try:
            path = _file_target(raw_path, context)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        observer = OutputWatch(label, path, on=on, until=until, timeout_s=timeout)
    replaced = running_watch(registry, conversation, label)
    if replaced is not None:
        await registry.stop(conversation, replaced.id)
    if sum(1 for task in registry.tasks(conversation) if task.kind == KIND_WATCH and task.running) \
            >= MAX_WATCHES_PER_CHAT:
        return ToolResult.failure(f"{MAX_WATCHES_PER_CHAT} watches already run in this chat: unwatch one first")

    async def stop() -> bool:
        observer.stop()
        return True

    task = registry.register(conversation, KIND_WATCH, label, command=observer.describe(),
                             output_path=observer.path, user_id=context.user_id,
                             restricted=bool(getattr(context, "restricted", False)), notify_on_exit=False,
                             wait=observer.run, stop=stop, events=observer)
    observer.on_events = lambda: registry.report_events(task)
    target = f"the output of '{name}'" if name else str(observer.path)
    return ToolResult(f"Watching {target} ({observer.describe()}, up to {round(timeout)} s)"
                      + (" in place of the earlier watch" if replaced is not None else "")
                      + ". Each new matching line comes as a note at your next step (or wakes this chat when it is "
                      "idle); the watch ends when 'until' matches, the process exits or the time is up "
                      "(action='unwatch' stops it). Keep working meanwhile.")


async def unwatch(arguments: dict, context: ToolContext, registry: BackgroundTaskRegistry | None,
                  name: str) -> ToolResult:
    raw_path = str(arguments.get("path") or "").strip()
    if registry is None or not (name or raw_path):
        return ToolResult.failure("give the name or the path of the watch")
    label = label_of(name, raw_path)
    task = running_watch(registry, context.conversation_id, label)
    if task is None:
        return ToolResult.failure(f"no running watch {label}")
    await registry.stop(context.conversation_id, task.id)
    return ToolResult(f"Watch {label} stopped.")


def watch_lines(registry: BackgroundTaskRegistry | None, conversation_id: str) -> list[str]:
    """The chat's watches for action='list'."""
    if registry is None:
        return []
    return [f"- {task.label}: {task.status if not task.running else 'watching'} {task.output_path} ({task.command})"
            for task in registry.tasks(conversation_id) if task.kind == KIND_WATCH]
