"""Padding and truncation of cell texts, by display width."""

from __future__ import annotations

from tabula.width import char_width, display_width

ELLIPSIS = "…"


def _cut(text: str, limit: int) -> str:
    """The longest start of text that fits in `limit` columns; combining marks stay with their letter."""
    kept, used, base_kept = [], 0, False
    for ch in text:
        width = char_width(ch)
        if width == 0:
            if base_kept:
                kept.append(ch)
            continue
        if used + width > limit:
            break
        kept.append(ch)
        used += width
        base_kept = True
    return "".join(kept)


def truncate(text: str, max_width: int) -> str:
    """The text cut to max_width columns, with an ellipsis when something was cut."""
    if max_width < 1:
        raise ValueError("max_width must be at least 1")
    if display_width(text) <= max_width:
        return text
    return _cut(text, max_width - display_width(ELLIPSIS)) + ELLIPSIS


def pad(text: str, width: int, align: str = "left") -> str:
    missing = max(0, width - display_width(text))
    if align == "right":
        return " " * missing + text
    if align == "center":
        left = missing // 2 + (missing & width & 1)          # the same split as str.center
        return " " * left + text + " " * (missing - left)
    return text + " " * missing
