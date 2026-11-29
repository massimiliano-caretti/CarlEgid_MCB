"""
FEAT-1: the history of a fine-tuning run for the live charts (the worker writes <run>/metrics/history.jsonl,
scripts/training/lora_scalars.py HistorySink; GET /api/training/runs/{handle}/history reads it).

  read(run_dir, since)   the points written after byte `since` and the offset to ask from next time: a page polling
                         every few seconds reads only what is new (no re-read of a long run); a line the worker is
                         still writing is left for the next read. At most MAX_BYTES per read; a first read of a long
                         run is thinned to MAX_POINTS (every evaluation point is kept, the training points evenly).

Standard library only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HISTORY = "history.jsonl"
MAX_BYTES = 4 * 1024 * 1024
MAX_POINTS = 2000


def thinned(points: list[dict[str, Any]], limit: int = MAX_POINTS) -> list[dict[str, Any]]:
    """At most `limit` points: every evaluation point, the training points evenly spaced (the last one kept)."""
    if len(points) <= limit:
        return points
    evaluations = [index for index, point in enumerate(points) if "eval/loss" in point]
    others = [index for index in range(len(points)) if "eval/loss" not in points[index]]
    room = max(1, limit - len(evaluations))
    stride = max(1, -(-len(others) // room))
    kept = set(evaluations) | set(others[::stride]) | ({others[-1]} if others else set())
    return [points[index] for index in sorted(kept)]


def read(run_dir: Path | str, since: int = 0) -> dict[str, Any]:
    path = Path(run_dir) / "metrics" / HISTORY
    try:
        size = path.stat().st_size
    except OSError:
        return {"points": [], "next": 0}
    since = max(0, min(int(since or 0), size))
    with open(path, "rb") as handle:
        handle.seek(since)
        chunk = handle.read(MAX_BYTES)
    end = chunk.rfind(b"\n")
    if end < 0:
        return {"points": [], "next": since}                 # only a line still being written
    points = []
    for line in chunk[:end].splitlines():
        try:
            point = json.loads(line)
        except ValueError:
            continue                                         # a damaged line never hides the others
        if isinstance(point, dict) and isinstance(point.get("step"), int):
            points.append(point)
    return {"points": thinned(points) if since == 0 else points, "next": since + end + 1}


__all__ = ["HISTORY", "read", "thinned"]
