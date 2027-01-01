"""
A refused edit kept on the server (agent.edit_keep_rejected, off): when the syntax guard refuses an edit, its whole
result stays here and the next edit_file(fix_rejected=true, start_line, end_line, new_text) patches that text by line.
Small models regenerated the whole block on every retry, 300-500 s each, for one wrong bracket; the refusal already
shows the numbered lines of the refused text. One text per chat and file, only while the file is unchanged.

Whatever the setting, the text is kept and a plain edit_file reaches it (refused_target, EditFileTool.run): when its
old_text is not in the file, or a write_file refused for a syntax error left no file at all, it is looked for in the
refused text, and the file is written as soon as the corrected text passes the same guard. Rematch traces
2026-12-23..25: 6 of 11 runs of v2/14 lost a whole new test file for one bracket and 74-174 s to write it again, and
an edit_file sent to correct it answered "file does not exist". Nothing broken is ever written.

The first part of a write_file cut at the output limit is kept here too (keep_cut, agent.cut_write_resume): cut_text.py
joins the rest to it. For a new file it is also corrected like a refused text; for an existing file only cut_text.py
reaches it (cut_kept), so an edit of the file never puts half a text in its place.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from pathlib import Path
from typing import Any

MAX_KEPT = 64

HINT = ("\nThe refused text is kept: do not write it again. To correct it call edit_file with fix_rejected=true, "
        "start_line, end_line (inclusive, numbered as above) and new_text (the replacement for exactly those lines).")

NEW_FILE_HINT = ("\nThe refused text is kept: do not send the whole file again. Correct it with edit_file on {name}: "
                 "old_text = the wrong lines copied from the text above, new_text = the right ones. The file is written "
                 "as soon as it has no syntax error.")

# (conversation, path) -> (digest of the file the edit started from, the refused text)
_kept: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()
_cut: set[tuple[str, str]] = set()             # the ones that are only the first part of a file


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _key(context: Any, path: Path) -> tuple[str, str]:
    return context.conversation_id or "", str(path)


def enabled(context: Any) -> bool:
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "edit_keep_rejected", False))


def keep(context: Any, path: Path, before: str | None, after: str) -> str:
    """Keeps the refused text; the sentence for the refusal ("" for an existing file with the setting off)."""
    key = _key(context, path)
    if key in _cut and after.startswith(_kept[key][1].rstrip()):      # the cut part went on: still not a whole file
        return keep_cut(context, path, before, after)
    _cut.discard(key)
    _store(key, before, after)
    if before is None:
        return NEW_FILE_HINT.format(name=path.name)
    return HINT if enabled(context) else ""


def _store(key: tuple[str, str], before: str | None, after: str) -> None:
    _kept[key] = (_digest(before or ""), after)
    _kept.move_to_end(key)
    while len(_kept) > MAX_KEPT:
        _cut.discard(_kept.popitem(last=False)[0])


def keep_cut(context: Any, path: Path, before: str | None, after: str) -> str:
    """Keeps the first part of a file; the sentence for a refusal of it: wrong, or only not finished yet."""
    from engine.tools.files.cut_text import go_on

    key = _key(context, path)
    _cut.add(key)
    _store(key, before, after)
    return (f"\nThis text is kept, do not send it again. If {path.name} is only not finished yet: {go_on(path.name, after)} "
            "If a line of it is wrong, correct that line with edit_file.")


def _found(context: Any, path: Path, before: str | None) -> str | None:
    found = _kept.get(_key(context, path))
    return found[1] if found is not None and found[0] == _digest(before or "") else None


def kept(context: Any, path: Path, before: str | None) -> str | None:
    """The refused text of this file, None when there is none or the file changed since."""
    if before is not None and _key(context, path) in _cut:
        return None                                      # half of an existing file: only cut_text.py goes on from it
    return _found(context, path, before)


def cut_kept(context: Any, path: Path, before: str | None) -> str | None:
    """The kept first part of a cut write_file, None when there is none or the file changed since."""
    return _found(context, path, before) if _key(context, path) in _cut else None


def forget(context: Any, path: Path) -> None:
    key = _key(context, path)
    _kept.pop(key, None)
    _cut.discard(key)
