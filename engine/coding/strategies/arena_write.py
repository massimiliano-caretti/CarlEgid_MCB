"""
Writing a change of several files into the user's folder: all of them or none.

Each file is replaced atomically, but a full disk, a refused permission or an engine that stops between two files
would leave a folder that is neither the old version nor the new one. So:

  write_all   first records the intention in the Arena record (record.applying: the restore point, and for every
              file the hash it had and the one it gets), then saves each original in the restore point and writes the
              file. An error puts back the files already written and is raised again; at the end the intention goes.
  recover     an intention still recorded means the engine stopped in the middle: a file that holds exactly what was
              being written goes back to its original from the restore point; one that still holds the original needs
              nothing; any other was changed by somebody since and is never touched (it is named, and the usual
              conflict check then refuses the change). Called at the start of the engine and before the next write.

Without restore points (a store with none) nothing is recorded: an error still puts the files back from memory.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.core.atomic_write import atomic_write, remove_file
from engine.core.ids import utc_now_iso

if TYPE_CHECKING:
    from engine.coding.strategies.arena import ArenaRecord

logger = logging.getLogger(__name__)

Write = tuple[Path, "bytes | None", "str | None"]          # target, its bytes now, the new text (None = absent)
Save = Callable[["ArenaRecord"], None]
_writing: set[str] = set()                                  # the records this engine writes now


def _hash(data: bytes | None) -> str:
    return "" if data is None else hashlib.sha1(data).hexdigest()


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _put(target: Path, data: bytes | str | None) -> None:
    if data is None:
        remove_file(target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, data)


def write_all(checkpoints: Any, record: "ArenaRecord", root: Path, checkpoint_id: int | None, writes: list[Write],
              save: Save, finish: Callable[[], None]) -> list[str]:
    """The paths written, relative to root; OSError with every file as it was before (see the module docstring).
    finish: marks the record as applied; saved here, so that no recovery sees a finished write as an interrupted one."""
    if checkpoints is not None and len(writes) > 1:
        record.applying = {"checkpoint": checkpoint_id, "at": utc_now_iso(), "files": {
            str(target): [_hash(current), _hash(None if new is None else new.encode("utf-8"))]
            for target, current, new in writes}}
    _writing.add(record.id)
    done: list[Write] = []
    try:
        try:
            if record.applying:
                save(record)
            for target, current, new in writes:
                if checkpoints is not None:
                    checkpoints.save_original(record.conversation_id, target, current)
                done.append((target, current, new))
                _put(target, new)
        except BaseException:
            for target, current, new in reversed(done):
                if _read(target) == (None if new is None else new.encode("utf-8")):
                    _put(target, current)
            record.applying = None
            save(record)
            raise
        record.applying = None
        finish()
        save(record)
    finally:
        _writing.discard(record.id)
    return [target.relative_to(root).as_posix() for target, _, _ in writes]


def recover(checkpoints: Any, record: "ArenaRecord", save: Save) -> bool:
    """The files of a write the engine did not finish put back; False when there was none (or it runs now)."""
    intention = record.applying
    if not intention or checkpoints is None or record.id in _writing:
        return False
    restored, left = [], []
    for name, (before, after) in (intention.get("files") or {}).items():
        target = Path(name)
        now = _hash(_read(target))
        if now == before:
            continue
        known, original = checkpoints.original_of(record.conversation_id, intention.get("checkpoint"), target)
        if now != after or not known or _hash(original) != before:
            left.append(name)
            continue
        _put(target, original)
        restored.append(name)
    logger.warning("Arena record %s: a write was interrupted; %d file(s) put back%s", record.id, len(restored),
                   f", changed since and left as they are: {', '.join(left[:8])}" if left else "")
    record.applying = None
    record.message = "a write was interrupted by a stop: the files already written were put back" + (
        f"; changed since, left as they are: {', '.join(left[:8])}" if left else "")
    save(record)
    return True


__all__ = ["recover", "write_all"]
