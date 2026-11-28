"""
Her own media playing (HS1): the interface's player panel (engine/assistant/media_player.py) sends its state with
every chat message; while it plays, a scream may be a film's. note() keeps only WHEN it is expected to stop (the
remaining duration, else DEFAULT_S), in memory: no title, no source. playing() is what sounds.py reads.
"""

from __future__ import annotations

import time

DEFAULT_S = 15 * 60.0              # playing with no known duration: assumed to go on this long after the message
MAX_S = 4 * 3600.0                 # never longer than this (a live stream, a wrong duration)

_until: dict[str, float] = {"at": 0.0}


def note(state: dict | None, now: float | None = None) -> None:
    """The player state of a chat message (None = no player open: it stops being 'playing')."""
    now = time.time() if now is None else now
    if not state or not state.get("playing"):
        _until["at"] = 0.0
        return
    duration, position = state.get("duration"), state.get("position")
    left = float(duration) - float(position or 0) if isinstance(duration, (int, float)) and duration else DEFAULT_S
    _until["at"] = now + max(0.0, min(left, MAX_S))


def playing(now: float | None = None) -> bool:
    return (time.time() if now is None else now) < _until["at"]


def reset() -> None:
    _until["at"] = 0.0


__all__ = ["note", "playing", "reset"]
