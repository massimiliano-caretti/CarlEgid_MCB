"""
The temporary chat a piece of work runs for (a ContextVar: the turn's task and every task it starts share it; once a
temporary turn ran, a thread or a pool task started in it too, engine/storage/temporary_chat/process_hooks.py). Kept
in engine.core so every layer can ask it; the layout, the guard and the removal are engine/storage/temporary_chat.

    current() / active()   the layout of the running temporary chat (root, tmp_dir, conversation_id), or None / False
    keeps_nothing()        True while a temporary chat runs: memories, measures and traces are not written
    open_projects(folders) the project folders the turn has open (its project, its /add-dir folders), set by the turn's
    projects()             preparation: the write guard lets the turn change them even inside the system's temporary
                           folder, as anywhere else (engine/coding/workspace/project.py allows a project there)
    subprocess_env()       TMPDIR / TEMP / TMP for a program started now ({} outside a temporary chat)
    running_tool()         around a tool's run(): a write it may not make fails the tool (outside a tool it is skipped);
                           it yields the notes the run left with tell(), which the caller adds to the tool's result
    tell(text)             a temporary chat's note for the tool's result (a copy a service kept that could not be
                           removed now): the model tells the person; outside a tool's run it is only logged
    enter() / leave()      used by engine/storage/temporary_chat.turn only
    work_lease() / hold()  a thread started for the chat works for it only while the work that started it runs
                           (engine/storage/temporary_chat/process_hooks.py): a service thread started lazily in a
                           temporary turn is ordinary again once that turn's task ends, never bound for good
    outside()              a service started on first use (an MCP server, a voice, ComfyUI, llama-server) serves every
                           chat: what starts inside (tasks, threads, programs) is ordinary work, never the chat's
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar, Token
from typing import Any, Iterator

_CURRENT: ContextVar[Any] = ContextVar("carlegid_temporary_chat", default=None)
_TOOL: ContextVar[str] = ContextVar("carlegid_temporary_chat_tool", default="")
_NOTES: ContextVar["list[str] | None"] = ContextVar("carlegid_temporary_chat_notes", default=None)
_PROJECTS: ContextVar[tuple[str, ...]] = ContextVar("carlegid_temporary_chat_projects", default=())


class Lease:
    """How long a thread works for a temporary chat: while it and every lease above it are open."""

    __slots__ = ("open", "parent")

    def __init__(self, parent: "Lease | None" = None) -> None:
        self.open, self.parent = True, parent

    def alive(self) -> bool:
        lease: Lease | None = self
        while lease is not None:
            if not lease.open:
                return False
            lease = lease.parent
        return True

    def close(self, *_ignored: Any) -> None:
        self.open = False


_LEASE: ContextVar[Lease | None] = ContextVar("carlegid_temporary_chat_lease", default=None)   # threads only
_TURN_END: ContextVar[Lease | None] = ContextVar("carlegid_temporary_chat_turn", default=None)  # closed by leave()


def current() -> Any:
    layout = _CURRENT.get()
    if layout is None:
        return None
    lease = _LEASE.get()
    return layout if lease is None or lease.alive() else None


def active() -> bool:
    return current() is not None


def keeps_nothing() -> bool:
    """A temporary chat's work: no memory, measure, index, trace or learnt item may be written."""
    return current() is not None


def open_projects(folders) -> None:
    """The project folders the running temporary turn has open (None entries skipped); nothing outside one."""
    if current() is not None:
        _PROJECTS.set(tuple(str(folder) for folder in folders if folder))


def projects() -> tuple[str, ...]:
    """The project folders the running temporary turn has open (() outside one, and until its preparation sets them)."""
    return _PROJECTS.get() if current() is not None else ()


def tool_running() -> str:
    """The tool whose run() is executing now ("" outside a tool): its refused writes fail the tool, which says so."""
    return _TOOL.get()


@contextlib.contextmanager
def running_tool(name: str) -> Iterator[list[str]]:
    """Around a tool's run() (the agent loop and invoke_tool); yields the run's notes (tell())."""
    notes: list[str] = []
    token, notes_token = _TOOL.set(name or "tool"), _NOTES.set(notes)
    try:
        yield notes
    finally:
        _NOTES.reset(notes_token)
        _TOOL.reset(token)


def tell(text: str) -> None:
    """A note for the running tool's result (module docstring)."""
    notes = _NOTES.get()
    if notes is not None:
        notes.append(text)
        return
    import logging
    logging.getLogger(__name__).warning("Temporary chat: %s", text)


def enter(layout: Any) -> tuple[Token, Token, Token, Lease]:
    turn_end = Lease()
    return _CURRENT.set(layout), _TURN_END.set(turn_end), _PROJECTS.set(()), turn_end


def leave(entered: tuple[Token, Token, Token, Lease]) -> None:
    current_token, turn_token, projects_token, turn_end = entered
    turn_end.close()                                   # the threads it started with no task of their own end here
    _PROJECTS.reset(projects_token)
    _TURN_END.reset(turn_token)
    _CURRENT.reset(current_token)


def work_lease() -> Lease:
    """
    The lease of a thread started now: it ends with the asyncio task that starts it (the turn, a tool's task, an
    after-turn task), else with the thread or pool task that starts it, else with the turn. Asyncio tasks themselves
    keep the scope for their whole life (the after-turn work of the chat stays the chat's); a service started on first
    use is started outside() instead.
    """
    import asyncio

    parent = _LEASE.get()
    lease = Lease(parent)
    try:
        task = asyncio.current_task()
    except RuntimeError:                               # no event loop in this thread
        task = None
    if task is not None:
        task.add_done_callback(lease.close)
    elif parent is None:
        lease.parent = _TURN_END.get()
    return lease


def hold(lease: Lease) -> None:
    """Called inside the copied context of a new thread: its scope ends with `lease`."""
    _LEASE.set(lease)


@contextlib.contextmanager
def outside() -> Iterator[None]:
    """
    Around the start of something that serves every chat (an MCP server's session, a voice process, ComfyUI,
    llama-server): the tasks, threads and programs started inside run as ordinary work, with this process's own
    temporary and cache folders (a temporary chat's folder goes with the chat). Nothing changes outside a temporary
    chat.
    """
    if _CURRENT.get() is None:
        yield
        return
    tokens = (_CURRENT.set(None), _TOOL.set(""), _LEASE.set(None), _TURN_END.set(None))
    try:
        yield
    finally:
        for var, token in zip((_CURRENT, _TOOL, _LEASE, _TURN_END), tokens):
            var.reset(token)


# The caches and settings a program keeps by itself, each in its own folder of the chat's tmp/ (the variables the
# libraries and toolchains read; a program that ignores them: docs/TEMPORARY_CHAT.md)
PROGRAM_FOLDERS = {
    "XDG_CACHE_HOME": "cache", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data", "XDG_STATE_HOME": "state",
    "MPLCONFIGDIR": "matplotlib", "HF_HOME": "huggingface", "TRANSFORMERS_CACHE": "huggingface/transformers",
    "TORCH_HOME": "torch", "TEXMFVAR": "texmf-var", "TEXMFCACHE": "texmf-cache", "PIP_CACHE_DIR": "pip",
    "UV_CACHE_DIR": "uv", "NPM_CONFIG_CACHE": "npm", "NUMBA_CACHE_DIR": "numba", "PYTHONPYCACHEPREFIX": "pycache",
}


def subprocess_env() -> dict[str, str]:
    """
    A program started for a temporary chat: its temporary folder (TMPDIR / TEMP / TMP) and every cache / settings
    folder of PROGRAM_FOLDERS inside the chat's tmp/ (created now). {} otherwise: the environment as before.
    """
    layout = current()
    if layout is None:
        return {}
    import os

    folder = str(layout.tmp_dir)
    found = {"TMPDIR": folder, "TEMP": folder, "TMP": folder}
    for name, part in PROGRAM_FOLDERS.items():
        path = os.path.join(folder, part)
        os.makedirs(path, exist_ok=True)
        found[name] = path
    return found
