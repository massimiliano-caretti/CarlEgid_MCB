"""
The safety net of a temporary chat, installed by the first temporary turn of the process (never before: a process
that runs no temporary chat is untouched):

  - tempfile: every tempfile.* call made while a temporary chat runs (mkstemp, mkdtemp, NamedTemporaryFile,
    TemporaryDirectory, gettempdir) gets <data>/TEMPORARY_CHAT/<chat>/tmp instead of the system's temporary folder;
  - writes: an audit hook (sys.addaudithook) refuses, with PermissionError, every file created or changed by this
    process for a temporary chat inside CarlEgid's data folder or the system's temporary folder but outside the
    chat's own TEMPORARY_CHAT folder, or inside that folder's .carlegid/ (its manifest, written only as trusted())
    (open for writing, mkdir, rename / replace, copy, link, truncate); the project the turn has open is changed even
    inside the system's temporary folder (temporary_scope.open_projects). The writers of the engine catch OSError: what
    they would have kept is simply not kept. Reads are never refused, removals only of that .carlegid/ (or of a folder
    holding it).

Outside a temporary chat both hooks answer exactly as Python does. SQLite writes do not pass through open(): the
stores gate them themselves (scope.keeps_nothing), and the chat's own rows are removed with the chat.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import sys
import tempfile
import threading

from engine.core import temporary_scope
from engine.storage.temporary_chat import registry, scope

logger = logging.getLogger(__name__)

REASON = "temporary chat: nothing is written outside its TEMPORARY_CHAT folder"
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
WATCHED = frozenset({"open", "os.mkdir", "os.rename", "os.symlink", "os.link", "os.truncate",
                     "shutil.copyfile", "shutil.copytree", "shutil.move", "sqlite3.connect"})
REMOVALS = frozenset({"os.remove", "os.rmdir", "shutil.rmtree"})      # refused only in the chat's .carlegid/

_lock = threading.Lock()
_installed = False
_original_gettempdir = tempfile._gettempdir
_inside = threading.local()
_told: set[tuple[str, str]] = set()


def install() -> None:
    """Every hook, once per process (idempotent)."""
    global _installed
    with _lock:
        if _installed:
            return
        tempfile._gettempdir = _scoped_gettempdir
        sys.addaudithook(_audit)
        from engine.storage.temporary_chat import process_hooks
        process_hooks.install()                      # programs, threads (process_hooks.py)
        _installed = True


@contextlib.contextmanager
def trusted():
    """CarlEgid's own bookkeeping of the chat (its manifest beside the chat folders): never refused, never noted."""
    before = getattr(_inside, "on", False)
    _inside.on = True
    try:
        yield
    finally:
        _inside.on = before


def _scoped_gettempdir():
    layout = scope.current()
    if layout is None:
        return _original_gettempdir()
    return str(layout.tmp_dir)


def system_temp_dir() -> str:
    """The temporary folder Python would use outside a temporary chat."""
    return os.fsdecode(_original_gettempdir())


# --------------------------------------------------------------------------- #
# The audit hook
# --------------------------------------------------------------------------- #

def _audit(event: str, args: tuple) -> None:
    if event not in WATCHED and event not in REMOVALS:
        return
    layout = scope.current()
    if layout is None or getattr(_inside, "on", False):
        return
    _inside.on = True
    try:
        if event in REMOVALS:                        # its manifest stays: its end needs it to clean what it made
            _keep_own_part(_text(args[0]) if args else "", layout.root)
            return
        for target in _targets(event, args):
            created = not os.path.lexists(target)       # before the operation: a new path, not a changed one
            if refused(target, layout.root):
                _tell(layout.conversation_id, target)
                raise PermissionError(errno.EACCES, REASON, target)
            from engine.storage.temporary_chat import manifest
            if created:
                manifest.note(layout, target)        # made outside its folder: remembered for its end (wipe.py)
    finally:
        _inside.on = False


def _keep_own_part(target: str, root) -> None:
    from engine.storage.temporary_chat.manifest import own_part

    folder = os.path.realpath(own_part(root))
    resolved = os.path.realpath(target) if target else ""
    if resolved and (_inside_of(resolved, folder) or _inside_of(folder, resolved)):
        raise PermissionError(errno.EACCES, REASON, target)


def _targets(event: str, args: tuple) -> list[str]:
    """The paths an event creates or changes (relative ones from the current folder; descriptors left out)."""
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
            (isinstance(flags, int) and bool(flags & WRITE_FLAGS))
        return [_text(path)] if writes and _text(path) else []
    if event == "os.mkdir":
        path = _text(args[0])
        return [path] if path and not os.path.lexists(path) else []
    if event == "os.rename":
        return [p for p in (_text(args[0]), _text(args[1])) if p]
    if event in ("os.symlink", "os.link", "shutil.copyfile", "shutil.copytree", "shutil.move"):
        return [p for p in (_text(args[1]),) if p]
    if event == "os.truncate":
        return [p for p in (_text(args[0]),) if p]
    if event == "sqlite3.connect":                   # SQLite creates a missing file itself (no open() to see)
        path = _text(args[0])
        return [path] if path and path != ":memory:" and not path.startswith("file:") and not os.path.exists(path) \
            else []
    return []


def _text(path) -> str:
    if isinstance(path, int) or path is None:
        return ""
    try:
        return os.fsdecode(os.fspath(path))
    except TypeError:
        return ""


def _inside_of(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def refused(target: str, root) -> bool:
    """
    True for a path in a protected folder (the data folder, the system's temporary folder) outside `root`, and for
    CarlEgid's own part of `root` (its manifest: manifest.own_part, written only as trusted()). A project the turn has
    open inside the system's temporary folder (temporary_scope.open_projects) is changed there as anywhere else.
    """
    resolved = os.path.realpath(target)
    if _inside_of(resolved, os.path.realpath(root)):
        from engine.storage.temporary_chat.manifest import own_part
        return _inside_of(resolved, os.path.realpath(own_part(root)))
    if registry.data_dir() is not None and _inside_of(resolved, os.path.realpath(registry.data_dir())):
        return True
    temp = os.path.realpath(system_temp_dir())
    return _inside_of(resolved, temp) and not _in_open_project(resolved, temp)


def _in_open_project(resolved: str, temp: str) -> bool:
    """Inside a project folder the turn has open that lies inside (never is, nor holds) the system's temporary folder."""
    for folder in temporary_scope.projects():
        project = os.path.realpath(folder)
        if project != temp and _inside_of(project, temp) and _inside_of(resolved, project):
            return True
    return False


def _tell(conversation_id: str, target: str) -> None:
    """One log line per refused path and chat: the path is CarlEgid's own place, never the chat's content."""
    key = (conversation_id, target)
    if key in _told:
        return
    if len(_told) > 1000:
        _told.clear()
    _told.add(key)
    logger.info("Temporary chat %s: a write outside its folder was refused (%s)", conversation_id, target)
