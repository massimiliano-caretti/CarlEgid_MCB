"""
A refused edit kept on the server (agent.edit_keep_rejected, off): when the syntax guard refuses an edit, its whole
result stays here and the next edit_file(fix_rejected=true, start_line, end_line, new_text) patches that text by line.
Small models regenerated the whole block on every retry, 300-500 s each, for one wrong bracket; the refusal already
shows the numbered lines of the refused text. One text per chat and file, only while the file is unchanged.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from pathlib import Path
from typing import Any

MAX_KEPT = 64

HINT = ("\nThe refused text is kept: do not write it again. To correct it call edit_file with fix_rejected=true, "
        "start_line, end_line (inclusive, numbered as above) and new_text (the replacement for exactly those lines).")

# (conversation, path) -> (digest of the file the edit started from, the refused text)
_kept: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _key(context: Any, path: Path) -> tuple[str, str]:
    return context.conversation_id or "", str(path)


def enabled(context: Any) -> bool:
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "edit_keep_rejected", False))


def keep(context: Any, path: Path, before: str, after: str) -> str:
    """Keeps the refused text; the sentence for the refusal ("" with the setting off)."""
    if not enabled(context):
        return ""
    key = _key(context, path)
    _kept[key] = (_digest(before), after)
    _kept.move_to_end(key)
    while len(_kept) > MAX_KEPT:
        _kept.popitem(last=False)
    return HINT


def kept(context: Any, path: Path, before: str) -> str | None:
    """The refused text of this file, None when there is none or the file changed since."""
    found = _kept.get(_key(context, path))
    return found[1] if found is not None and found[0] == _digest(before) else None


def forget(context: Any, path: Path) -> None:
    _kept.pop(_key(context, path), None)
