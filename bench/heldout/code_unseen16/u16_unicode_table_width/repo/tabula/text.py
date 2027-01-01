"""Padding and truncation of cell texts."""

from __future__ import annotations

ELLIPSIS = "…"


def truncate(text: str, max_width: int) -> str:
    """The text cut to max_width columns, with an ellipsis when something was cut."""
    if max_width < 1:
        raise ValueError("max_width must be at least 1")
    if len(text) <= max_width:
        return text
    return text[: max_width - 1] + ELLIPSIS


def pad(text: str, width: int, align: str = "left") -> str:
    if align == "right":
        return text.rjust(width)
    if align == "center":
        return text.center(width)
    return text.ljust(width)
