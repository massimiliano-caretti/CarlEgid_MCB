"""
What an ordinary chat's ComfyUI run could not remove yet, written down BEFORE the run so that a crash, a timeout or a
stopped engine never leaves it behind for good (a temporary chat's run uses the chat's own manifest instead:
engine/storage/temporary_chat/manifest.py). One file, <data>/run/comfyui_leftovers.txt, written only by CarlEgid; one
entry per line, "<kind>\t<where>\t<what>":

    tree     <ComfyUI folder>   <its run folder>   a folder named manifest.TREE_PREFIX + 32 hex digits, removed whole
    made     <ComfyUI folder>   <a file>           a preview the run left elsewhere in that folder
    prompt   <ComfyUI address>  <prompt id>        the prompt still in ComfyUI's queue or history

sweep() tries every entry again (at the start of each run, by the checkup exam and by the cleanup command) and keeps
only what is still there. A path is removed only inside the ComfyUI folder its entry names, never one that holds
CarlEgid's data, the home or the root folder.
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from engine.storage.temporary_chat import manifest

logger = logging.getLogger(__name__)

FILE = Path("run") / "comfyui_leftovers.txt"
TREE, MADE, PROMPT = "tree", "made", "prompt"
KINDS = (TREE, MADE, PROMPT)
_lock = threading.Lock()


def file_of(data_dir: Path | str) -> Path:
    return Path(data_dir) / FILE


def entries(data_dir: Path | str) -> list[tuple[str, str, str]]:
    try:
        lines = file_of(data_dir).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        parts = line.split("\t")
        if len(parts) == 3 and parts[0] in KINDS:
            found.append((parts[0], parts[1], parts[2]))
    return list(dict.fromkeys(found))


def note(data_dir: Path | str, kind: str, where: str, what: str) -> None:
    """Appends one entry (never raises: a ledger that cannot be written is logged, the run goes on)."""
    if kind not in KINDS:
        raise ValueError(f"unknown leftover kind {kind!r}")
    record = file_of(data_dir)
    try:
        with _lock:
            record.parent.mkdir(parents=True, exist_ok=True)
            with open(record, "a", encoding="utf-8") as handle:
                handle.write("\t".join(str(part).replace("\t", " ").replace("\n", " ") for part in (kind, where, what))
                             + "\n")
    except OSError as exc:
        logger.warning("ComfyUI leftovers ledger not written (%s)", type(exc).__name__)


def drop(data_dir: Path | str, done: list[tuple[str, str, str]]) -> None:
    """The entries in `done` leave the ledger (the file goes when nothing is left)."""
    record = file_of(data_dir)
    gone = set(done)
    with _lock:
        kept = [entry for entry in entries(data_dir) if entry not in gone]
        try:
            if not kept:
                record.unlink(missing_ok=True)
                return
            partial = record.with_name(record.name + ".partial")
            partial.write_text("".join("\t".join(entry) + "\n" for entry in kept), encoding="utf-8")
            partial.replace(record)
        except OSError as exc:
            logger.warning("ComfyUI leftovers ledger not rewritten (%s)", type(exc).__name__)


def _forbidden(root: Path) -> bool:
    """A folder that may never be emptied by an entry (the root, the home, CarlEgid's data folder)."""
    from engine.storage.media_home import data_dir

    found = data_dir()
    protected = {Path("/"), Path.home().resolve(), *((found.resolve(),) if found else ())}
    return root in protected or any(root == guarded or guarded.is_relative_to(root) for guarded in protected)


def remove(kind: str, where: str, what: str) -> bool:
    """One tree or file entry removed; True when it is gone (a prompt entry: False, the client forgets it)."""
    if kind == PROMPT:
        return False
    root, path = Path(os.path.abspath(where)), Path(os.path.abspath(what))
    if _forbidden(root) or not str(path).startswith(str(root) + os.sep):
        return not os.path.lexists(path)                 # never touched; "gone" only when it is
    if kind == TREE:
        if os.path.lexists(path) and not path.is_symlink() and manifest.TREE_NAME.match(path.name):
            shutil.rmtree(path, ignore_errors=True)
        return not os.path.lexists(path)
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
    except OSError as exc:
        logger.info("ComfyUI file not removed now (%s)", type(exc).__name__)
    return not os.path.lexists(path)


async def sweep(data_dir: Path | str | None, client: Any = None) -> list[tuple[str, str, str]]:
    """Every entry tried again; the entries still left (a prompt is forgotten only with a client)."""
    if data_dir is None:
        return []
    done, left = [], []
    for entry in entries(data_dir):
        kind, where, what = entry
        if kind == PROMPT:
            gone = client is not None and str(getattr(client, "base_url", "")) == where \
                and await client.forget_prompt(what)
        else:
            gone = remove(kind, where, what)
        (done if gone else left).append(entry)
    if done:
        drop(data_dir, done)
    if left:
        logger.warning("ComfyUI still holds %d leftover(s) of CarlEgid's runs (%s): tried again later",
                       len(left), file_of(data_dir))
    return left


__all__ = ["FILE", "KINDS", "MADE", "PROMPT", "TREE", "drop", "entries", "file_of", "note", "remove", "sweep"]
