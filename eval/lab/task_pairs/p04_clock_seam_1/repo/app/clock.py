"""The one source of the current time (UTC): tests replace now()."""
from datetime import datetime, timezone


def now() -> datetime:
    return datetime.now(timezone.utc)
