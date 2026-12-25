"""
Files changed by the commands of a turn (run_shell, run_python, shell and python sessions).

The edit tools tell the verification session which file they changed (loop_hooks.observe -> note_edit); a `sed -i`,
a heredoc, `git checkout`, a formatter or a script did not: the change was invisible, the older green run still
counted as "after the last edit" and a turn made only of commands was never verified (11 of 95 recorded turns).

  CommandWatch            size, mtime and inode of the project's code files: scanned before the first command, then
                          compared after every command and at the end of the turn (background processes)
  start(session, calls)   before a batch of tool calls with a command in it
  observe_call(loop, ..)  after a tool call: loop_hooks.observe, then the files its command changed
  sync(loop)              the comparison alone (the end-of-turn gate)

A changed file becomes an edit of the turn (session.note_command_changes) with its original taken from the turn's
snapshot before the commands (command_snapshot.py), so a failure is told apart as a regression or as pre-existing on
the original code. When no baseline was measured before the change, none is measured after it: tests failing for a
command's change must not be called "already failing". Only code files and project manifests count: data and output
files are what programs write when they run. Files that git ignores, caches and build folders are left out.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

from engine.coding.verification.impact import FULL_SUITE_FILES, FULL_SUITE_PREFIXES
from engine.coding.verification.redgreen import CODE_SUFFIXES
from engine.coding.workspace.worktrees import EXCLUDED_DIRS
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

COMMAND_TOOLS = frozenset({"run_shell", "run_python", "shell_session", "python_session"})
WATCHED_SUFFIXES = frozenset(CODE_SUFFIXES) | {".pyi", ".pyx", ".cc", ".cxx", ".hh", ".hxx", ".kts",
                                               ".vue", ".svelte", ".html", ".css", ".scss", ".sql", ".sh",
                                               ".swift", ".dart", ".scala", ".lua", ".ex", ".exs", ".zig"}
MANIFESTS = frozenset(FULL_SUITE_FILES) | {"Makefile", "CMakeLists.txt", "pom.xml", "build.gradle", "build.gradle.kts",
                                           "composer.json", "Gemfile", "pubspec.yaml"}
MAX_NOTED = 200                       # changed files noted one by one (a branch switch): the tests run again anyway
Stamp = tuple[int, int, int]


def watched(name: str) -> bool:
    """By file name (without its folders)."""
    return (os.path.splitext(name)[1].lower() in WATCHED_SUFFIXES or name in MANIFESTS
            or name.startswith(FULL_SUITE_PREFIXES))


def _stamp(path: Path) -> Stamp | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


class CommandWatch:
    """The project's code files as last seen; None until the first command of the turn."""

    def __init__(self, root: Path):
        self.root = root
        self.table: dict[str, Stamp] | None = None

    def scan(self) -> dict[str, Stamp]:
        """Run after every command: plain strings and one stat per code file (10,400 files on a busy
        machine: 0.2 s, with Path objects 2.3 s)."""
        found: dict[str, Stamp] = {}
        folders = [""]
        while folders:
            prefix = folders.pop()
            try:
                entries = list(os.scandir(self.root / prefix))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if name not in EXCLUDED_DIRS and not name.endswith(".egg-info") \
                                and not foreign_dirs.foreign(entry.path):
                            folders.append(f"{prefix}{name}/")
                    elif watched(name) and entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        found[prefix + name] = stat.st_size, stat.st_mtime_ns, stat.st_ino
                except OSError:                               # gone meanwhile
                    continue
        return found

    def absorb(self) -> None:
        """The project as it is now is known (after a run of the session's own tests: what they write is no edit)."""
        if self.table is not None:
            self.table = self.scan()

    def refresh(self, relative: str) -> None:
        """One file changed by an edit tool: already noted, not a command's change."""
        if self.table is None or not watched(relative.rsplit("/", 1)[-1]):
            return
        stamp = _stamp(self.root / relative)
        if stamp is None:
            self.table.pop(relative, None)
        else:
            self.table[relative] = stamp

    def changed(self) -> list[str]:
        """The files that differ from the last look (created, changed, deleted), sorted; the look is updated."""
        if self.table is None:
            return []
        before, self.table = self.table, self.scan()
        return sorted(path for path in before.keys() | self.table.keys() if before.get(path) != self.table.get(path))


def _not_ignored(root: Path, paths: list[str]) -> list[str]:
    from engine.coding.workspace.command_snapshot import _git
    try:
        done = _git(root, "-c", "core.quotepath=off", "check-ignore", "--", *paths)
    except (OSError, ValueError) as exc:
        logger.debug("Ignored files not told apart: %s", exc)
        return paths
    ignored = set(done.stdout.splitlines()) if done.returncode == 0 else set()
    return [path for path in paths if path not in ignored]


def collect(session: Any) -> tuple[list[str], dict[str, str | None]]:
    """(files the commands changed, their originals when known: None = the file did not exist). Reads files and git."""
    from engine.coding.workspace.command_snapshot import originals, turn_snapshot
    paths = session.command_watch.changed()[:MAX_NOTED]
    if not paths:
        return [], {}
    paths = _not_ignored(session.root, paths)
    known: dict[str, str | None] = {}
    wanted = [path for path in paths if path not in session.changed]
    if wanted:
        snapshot = turn_snapshot(session.checkpoints, session.conversation_id)
        known = originals(snapshot, session.root, wanted) if snapshot else {}
    # rewritten with the same content (touch, a formatter with nothing to do): not a change
    same = {path for path, text in known.items() if text == _text(session.root / path)}
    return [path for path in paths if path not in same], known


def _text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


async def start(session: Any, calls: list[dict]) -> None:
    watch = getattr(session, "command_watch", None)
    if watch is None or watch.table is not None or not session.enabled \
            or not any(call.get("name") in COMMAND_TOOLS for call in calls):
        return
    watch.table = await asyncio.to_thread(watch.scan)


async def sync(loop: Any) -> list[str]:
    """The files the commands changed since the last look, noted as edits of the turn. Never raises."""
    session = getattr(loop, "verification", None)
    watch = getattr(session, "command_watch", None)
    if watch is None or watch.table is None:
        return []
    try:
        from engine.coding.workspace.scratch import is_scratch_path
        paths, known = await asyncio.to_thread(collect, session)
        paths = [path for path in paths if not is_scratch_path(session.root / path, loop._ctx)]
        if not paths:
            return []
        session.note_command_changes(paths, known)
        loop.tests_after_last_edit = False
        files = getattr(loop, "modified_files", None)
        if files is not None:
            files += [path for path in (session.root / p for p in paths) if path.is_file() and path not in files]
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("command_changes", f"files changed by commands: {', '.join(paths[:6])}", problem=False)
        return paths
    except Exception as exc:                                  # a help: never breaks the tool call
        logger.warning("Files changed by the commands not checked: %s", exc)
        return []


async def observe_call(loop: Any, call: dict, result: Any) -> None:
    from engine.coding.verification.loop_hooks import observe
    # the command's own test run is recorded first: whether it ran before or after its change is unknown, so the tests
    # run again on the final files
    observe(loop, call, result)
    if call.get("name") in COMMAND_TOOLS:
        await sync(loop)
    elif call.get("name") == "run_tests":                     # files the tests write are not edits
        watch = getattr(getattr(loop, "verification", None), "command_watch", None)
        if watch is not None and watch.table is not None:
            await asyncio.to_thread(watch.absorb)


__all__ = ["COMMAND_TOOLS", "CommandWatch", "collect", "observe_call", "start", "sync", "watched"]
