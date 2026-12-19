"""dumps(): JSON with dates and datetimes as ISO 8601 text (json.dumps fails on them)."""
import json
from datetime import date


def _default(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def dumps(value) -> str:
    return json.dumps(value, default=_default, sort_keys=True)
