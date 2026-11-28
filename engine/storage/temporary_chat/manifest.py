"""
The per-chat manifest: every path a temporary chat's turn CREATED (never one it changed) OUTSIDE its own folder, so that
its end (wipe.py: the CANC button, the delete route, the expiry sweep, the cleanup command) removes exactly those.

Where: <chat folder>/.carlegid/outside.txt, inside the chat's own folder like everything of it, in the one part of it
that the chat's turn cannot write (the write guard refuses its writes there, its sandboxed programs get only tmp/ and
the workspace): nothing the chat runs can add a path for its end to remove. This module writes it as trusted.
When some path cannot be removed at the chat's end, its folder stays with only this manifest, and the next sweep
(the expiry's, the cleanup command's) tries those paths again before it removes the folder.
One entry per line, "<kind>\t<absolute path>":

    made   a file, link or folder the turn created (the write guard saw it): a file or link is removed, a folder only
           when empty
    tree   a folder made for the chat alone by a service that writes from its own process (ComfyUI's outputs, inputs
           and previews of a temporary turn), named TREE_PREFIX + 32 hex digits: removed with what is inside

A chat made before this version kept its manifest as <chat folder>/manifest.txt (bare paths): read as `legacy`, removed
only inside the data folder, as then.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

FILE_NAME = "manifest.txt"                 # the legacy manifest inside the chat's folder (its turn could write it)
FOLDER = ".carlegid"                       # CarlEgid's own part of the chat's folder (write_guard.refused)
RECORD = "outside.txt"
MADE, TREE, LEGACY = "made", "tree", "legacy"
KINDS = (MADE, TREE)
TREE_PREFIX = "carlegid_tmp_"
TREE_NAME = re.compile(rf"^{TREE_PREFIX}[0-9a-f]{{32}}$")
_lock = threading.Lock()


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def file_of(root: Path | str) -> Path:
    """The manifest of the chat whose folder is `root`."""
    return Path(root) / FOLDER / RECORD


def own_part(root: Path | str) -> Path:
    """The part of the chat's folder only CarlEgid writes (the write guard refuses the chat's turn there)."""
    return Path(root) / FOLDER


def note(layout, target: str, kind: str = MADE) -> None:
    """Appends `target` (made absolute) unless it is inside the chat's own folder. Never raises."""
    if kind not in KINDS:
        raise ValueError(f"unknown manifest kind {kind!r}")
    path = os.path.abspath(target)
    if _inside(os.path.realpath(path), os.path.realpath(layout.root)):
        return
    from engine.storage.temporary_chat.write_guard import trusted

    record = file_of(layout.root)
    try:
        with trusted(), _lock:
            record.parent.mkdir(parents=True, exist_ok=True)
            with open(record, "a", encoding="utf-8") as handle:
                handle.write(f"{kind}\t{path.replace(chr(10), ' ')}\n")
    except OSError:
        pass


def entries(root: Path | str) -> list[tuple[str, str]]:
    """(kind, path) of every entry noted for the chat, each once, in order; the legacy manifest's first."""
    found: list[tuple[str, str]] = [(LEGACY, path) for path in _lines(Path(root) / FILE_NAME)]
    for line in _lines(file_of(root)):
        kind, _, path = line.partition("\t")
        if kind in KINDS and os.path.isabs(path):
            found.append((kind, path))
    return list(dict.fromkeys(found))


def paths(root: Path | str) -> list[str]:
    """The paths noted for the chat (each once, in order)."""
    return list(dict.fromkeys(path for _, path in entries(root)))


def keep_only(root: Path | str, kept: list[tuple[str, str]]) -> None:
    """After the chat's end: the manifest keeps the entries still on disk (a later sweep retries them), else goes."""
    record = file_of(root)
    kept = [(kind, path) for kind, path in kept if kind != LEGACY]     # a legacy path outside: reported once, as then
    from engine.storage.temporary_chat.write_guard import trusted

    with trusted(), _lock:
        try:
            if not kept:
                record.unlink(missing_ok=True)
                return
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text("".join(f"{kind}\t{path}\n" for kind, path in kept),
                              encoding="utf-8")
        except OSError:
            pass


def pending(root: Path | str) -> bool:
    """The manifest still names paths to remove (they are tried again before the chat's folder goes)."""
    return any(kind != LEGACY for kind, _ in entries(root))


def _lines(path: Path) -> list[str]:
    try:
        with open(path, encoding="utf-8") as handle:
            return [line.rstrip("\n") for line in handle if line.strip()]
    except OSError:
        return []
