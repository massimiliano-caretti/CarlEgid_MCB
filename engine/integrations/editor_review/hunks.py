"""The hunks of a change and reverting one."""

from __future__ import annotations

import difflib


from engine.integrations.editor_review.common import LINE, ReviewError


# --------------------------------------------------------------------------- #
# Hunks (pure)
# --------------------------------------------------------------------------- #

def split_lines(text: str | None) -> list[str]:
    """Lines with their endings (only "\\n" separates lines: "\\r\\n" stays at the end of its line)."""
    return LINE.findall(text or "")


def fnv1a(text: str) -> str:
    value = 0x811C9DC5
    for byte in text.encode("utf-8"):
        value ^= byte
        value = (value * 0x01000193) & 0xFFFFFFFF
    return f"{value:08x}"


def hunk_id(old_start: int, removed: list[str], added: list[str]) -> str:
    return fnv1a(f"{old_start}\0{''.join(removed)}\0{''.join(added)}")


def compute_hunks(original: str | None, current: str | None) -> list[dict]:
    """Hunks that turn the original into the current text (no context lines)."""
    old, new = split_lines(original), split_lines(current)
    hunks = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        removed, added = old[i1:i2], new[j1:j2]
        hunks.append({"id": hunk_id(i1 + 1, removed, added), "old_start": i1 + 1, "old_lines": i2 - i1,
                      "new_start": j1 + 1, "new_lines": j2 - j1, "removed": removed, "added": added})
    return hunks


def keep_hunks(original: str | None, current: str | None, chosen: set[str] | frozenset[str]) -> str | None:
    """The original with only the chosen hunks (ids of compute_hunks) of the change applied: PC-8.13, a project's
    patch applied hunk by hunk. A new file is all or nothing (None = it stays absent), so is a deleted one (the
    original back when not chosen)."""
    if original is None or current is None:
        whole = compute_hunks(original, current)
        return current if whole and whole[0]["id"] in chosen else original
    old, new = split_lines(original), split_lines(current)
    kept: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            kept += old[i1:i2]
        else:
            kept += new[j1:j2] if hunk_id(i1 + 1, old[i1:i2], new[j1:j2]) in chosen else old[i1:i2]
    return "".join(kept)


def revert_hunk(original: str | None, current: str | None, hunk: dict) -> str:
    """The current text with this hunk back to the original lines. ReviewError when the hunk does not match."""
    old, new = split_lines(original), split_lines(current)
    removed, added = list(hunk.get("removed") or []), list(hunk.get("added") or [])
    try:
        old_start, new_start = int(hunk["old_start"]), int(hunk["new_start"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ReviewError("Invalid hunk", 400) from exc
    if old[old_start - 1:old_start - 1 + len(removed)] != removed or old_start < 1:
        raise ReviewError("The hunk does not match the original of the restore point: refresh the review")
    if new[new_start - 1:new_start - 1 + len(added)] != added or new_start < 1:
        raise ReviewError("The file changed since the review was loaded: refresh the review")
    return "".join(new[:new_start - 1] + removed + new[new_start - 1 + len(added):])
