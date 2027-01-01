"""
data/cloud_spend.json: what the cloud step spent, day by day (the owner's local day), counted from the provider's
reported usage and the prices the owner declared (config.price). Owner-only file (mode 600), written whole and
atomically (a temporary file renamed over it), the last KEEP_DAYS days kept:

    {"version": 1, "days": {"2026-12-09": {"currency": "USD", "spent": 0.42, "calls": 3, "turns": 1,
                                            "input_tokens": 41234, "output_tokens": 2890, "estimated_calls": 0,
                                            "models": {"<model>@<provider>": {"spent": 0.42, "calls": 3}}}}}

A file that cannot be read counts as empty for the reading, and is replaced only by the next write; a broken file is
logged. The calls are few (one per cloud step of a turn): every function reads and writes the whole small file under
one lock.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FILE = "cloud_spend.json"
VERSION = 1
KEEP_DAYS = 62
_lock = threading.Lock()


def today() -> str:
    """The owner's local day (YYYY-MM-DD)."""
    return date.today().isoformat()


def path_of(data_dir: Any) -> Path:
    return Path(str(data_dir)) / FILE


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": VERSION, "days": {}}
    except (OSError, ValueError) as exc:
        logger.warning("%s not read (counted as empty until the next cloud call rewrites it): %s", path, exc)
        return {"version": VERSION, "days": {}}
    days = data.get("days") if isinstance(data, dict) else None
    return {"version": VERSION, "days": days if isinstance(days, dict) else {}}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(temporary, path)


def _empty(currency: str) -> dict:
    return {"currency": currency, "spent": 0.0, "calls": 0, "turns": 0, "input_tokens": 0, "output_tokens": 0,
            "estimated_calls": 0, "models": {}}


def day(data_dir: Any, when: str | None = None, currency: str = "USD") -> dict:
    """One day's record ({"date", "currency", "spent", ...}; zero when nothing was spent)."""
    with _lock:
        found = _read(path_of(data_dir))["days"].get(when or today())
    record = {**_empty(currency), **(found if isinstance(found, dict) else {})}
    return {"date": when or today(), **record}


def add(data_dir: Any, *, model: str, currency: str, input_tokens: int, output_tokens: int, cost: float,
        new_turn: bool = False, estimated: bool = False) -> dict:
    """Counts one call into today's record and returns that record (with "date"). A day first counted in another
    currency keeps it: the new call goes into the record anyway, marked by `mixed_currency` (the budget check reads
    such a day as used up)."""
    when = today()
    path = path_of(data_dir)
    with _lock:
        data = _read(path)
        record = {**_empty(currency), **(data["days"].get(when) or {})}
        if record.get("currency") != currency:
            record["mixed_currency"] = True
        record["spent"] = round(float(record.get("spent") or 0) + max(0.0, float(cost)), 6)
        record["calls"] = int(record.get("calls") or 0) + 1
        record["turns"] = int(record.get("turns") or 0) + int(bool(new_turn))
        record["input_tokens"] = int(record.get("input_tokens") or 0) + max(0, int(input_tokens))
        record["output_tokens"] = int(record.get("output_tokens") or 0) + max(0, int(output_tokens))
        record["estimated_calls"] = int(record.get("estimated_calls") or 0) + int(bool(estimated))
        models = record.get("models") if isinstance(record.get("models"), dict) else {}
        entry = models.get(model) if isinstance(models.get(model), dict) else {"spent": 0.0, "calls": 0}
        models[model] = {"spent": round(float(entry.get("spent") or 0) + max(0.0, float(cost)), 6),
                         "calls": int(entry.get("calls") or 0) + 1}
        record["models"] = models
        data["days"][when] = record
        oldest = (datetime.strptime(when, "%Y-%m-%d").date() - timedelta(days=KEEP_DAYS)).isoformat()
        data["days"] = {key: value for key, value in data["days"].items() if key >= oldest}
        try:
            _write(path, data)
        except OSError as exc:                         # the spend is still returned: the caller's budget holds
            logger.warning("Cloud spend not saved in %s: %s", path, exc)
    return {"date": when, **record}


def recent(data_dir: Any, days: int = 7) -> list[dict]:
    """The last `days` days that have a record, newest first: [{"date", "spent", "currency", "calls"}]."""
    with _lock:
        stored = _read(path_of(data_dir))["days"]
    rows = [{"date": key, "spent": float((value or {}).get("spent") or 0), "currency": (value or {}).get("currency"),
             "calls": int((value or {}).get("calls") or 0)} for key, value in stored.items() if isinstance(value, dict)]
    return sorted(rows, key=lambda row: row["date"], reverse=True)[:max(0, days)]


__all__ = ["FILE", "KEEP_DAYS", "add", "day", "path_of", "recent", "today"]
