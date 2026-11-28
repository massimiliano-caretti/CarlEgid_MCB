from __future__ import annotations

from datetime import datetime


def now() -> datetime:
    """Current time in UTC."""
    return datetime.utcnow()


def from_epoch(seconds: float) -> datetime:
    return datetime.utcfromtimestamp(seconds)
