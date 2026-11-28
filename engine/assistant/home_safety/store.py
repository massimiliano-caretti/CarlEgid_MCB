"""
The home-safety store, one folder per data folder: <data_dir>/home_safety/

    state.json      {"armed": bool, "changed_at": epoch s, "by": "owner" | "panel" | ..., "away": bool}
                    (away: armed "home empty", nobody should be home: the intrusion sense reads only then, HS7)
    events.jsonl    one decision per line (model.py rows, plus "alert" on alarms and the arm / disarm marks):
                    labels and numbers only, never a frame or a sound

Retention: rows older than home_safety.retention_days and beyond home_safety.max_events are dropped. The rewrite
is amortised (only once the file holds PRUNE_SLACK rows too many, or its oldest row is past the retention), so an
append stays one short write. Thread-safe; nothing is created until the first write.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

FOLDER = "home_safety"
STATE_FILE = "state.json"
EVENTS_FILE = "events.jsonl"
DAY = 86400.0


def prune_slack(max_events: int) -> int:
    return max(50, max_events // 10)


class SafetyStore:
    def __init__(self, data_dir: Path | str):
        self.folder = Path(data_dir) / FOLDER
        self._lock = threading.Lock()
        self._count: int | None = None            # rows in events.jsonl (read once, then kept)
        self._oldest: float | None = None

    # -- the armed state ---------------------------------------------------------------------------------------

    def state(self) -> dict:
        try:
            found = json.loads((self.folder / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            found = {}
        return {"armed": found.get("armed") is True, "changed_at": found.get("changed_at"), "by": found.get("by"),
                "away": found.get("armed") is True and found.get("away") is True}

    def set_armed(self, armed: bool, at: float, by: str, away: bool = False) -> dict:
        state = {"armed": bool(armed), "changed_at": at, "by": by, "away": bool(armed and away)}
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            temporary = self.folder / f".{STATE_FILE}.tmp"
            temporary.write_text(json.dumps(state), encoding="utf-8")
            os.replace(temporary, self.folder / STATE_FILE)
        return state

    # -- the decisions -----------------------------------------------------------------------------------------

    def _read(self) -> list[dict]:
        rows = []
        try:
            text = (self.folder / EVENTS_FILE).read_text(encoding="utf-8")
        except OSError:
            return rows
        for line in text.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue                           # a torn last line never breaks the log
            if isinstance(item, dict):
                rows.append(item)
        return rows

    def _rewrite(self, rows: list[dict]) -> None:
        temporary = self.folder / f".{EVENTS_FILE}.tmp"
        temporary.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
        os.replace(temporary, self.folder / EVENTS_FILE)
        self._count = len(rows)
        self._oldest = float(rows[0].get("at") or 0) if rows else None

    def _kept(self, rows: list[dict], now: float, retention_days: float, max_events: int) -> list[dict]:
        floor = now - float(retention_days) * DAY if retention_days > 0 else None
        kept = [row for row in rows if floor is None or float(row.get("at") or 0) >= floor]
        return kept[-max_events:] if max_events > 0 else kept

    def append(self, rows: list[dict], now: float, retention_days: float = 30, max_events: int = 2000) -> None:
        if not rows:
            return
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            if self._count is None:
                existing = self._read()
                self._count = len(existing)
                self._oldest = float(existing[0].get("at") or 0) if existing else None
            with open(self.folder / EVENTS_FILE, "a", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
            self._count += len(rows)
            if self._oldest is None:
                self._oldest = float(rows[0].get("at") or now)
            too_many = max_events > 0 and self._count > max_events + prune_slack(max_events)
            too_old = retention_days > 0 and self._oldest < now - float(retention_days) * DAY
            if too_many or too_old:
                self._rewrite(self._kept(self._read(), now, retention_days, max_events))

    def events(self, limit: int = 50, now: float | None = None, retention_days: float = 30,
               max_events: int = 2000) -> list[dict]:
        """The newest decisions first, within the retention (what is read is what is kept)."""
        with self._lock:
            rows = self._kept(self._read(), time.time() if now is None else now, retention_days, max_events)
        return list(reversed(rows))[:max(0, int(limit))]


def describe(store: SafetyStore) -> dict[str, Any]:
    """Where the store is (the exam and the panel say it)."""
    return {"folder": str(store.folder), "exists": store.folder.is_dir()}


__all__ = ["SafetyStore", "describe", "prune_slack"]
