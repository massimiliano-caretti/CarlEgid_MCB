"""Numbers of a draw.io page: coordinates bounded to MAX_COORDINATE and finite, so a NaN, an infinity or a 1e12
position (whose dashed edge took hours to draw) counts as an unreadable number (review 2026-10-29)."""

from __future__ import annotations

import math

MAX_COORDINATE = 1e6                       # |x|, |y|, width, height of a cell, in draw.io points


def _coordinate(text: str | None) -> float:
    """A draw.io number; NaN, infinity and values beyond MAX_COORDINATE raise ValueError like any unreadable
    number, so the callers skip them (review 2026-10-29)."""
    value = float(text or 0)
    if not math.isfinite(value) or abs(value) > MAX_COORDINATE:
        raise ValueError(f"coordinate out of range: {text}")
    return value


def _float(text: str | None) -> float:
    try:
        return _coordinate(text)
    except ValueError:
        return 0.0


def _geometry(cell) -> tuple[float, float, float, float] | None:
    geometry = cell.find("mxGeometry")
    if geometry is None:
        return None
    try:
        return (_coordinate(geometry.get("x", 0)), _coordinate(geometry.get("y", 0)),
                _coordinate(geometry.get("width", 0)), _coordinate(geometry.get("height", 0)))
    except ValueError:
        return None
