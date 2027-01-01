"""
Measured quality of every MCP connector (MCP-W, 2026-10-24): calls, failures, timeouts and the duration of its tool
calls, so the owner sees in Settings > Connectors which servers answer well (and CarlEgid can tell a slow or failing
one from a good one).

  record(server, seconds, ok, timeout=False)   after every tools/call (engine/integrations/mcp_remote_tool.py)
  summary(server) -> {calls, failures, timeouts, failure_rate, median_ms, p95_ms, last_error_at, recent_calls,
                      recent_failure_rate} | None
Kept in memory (the last RECENT durations and outcomes per server: recent_failure_rate says how a connector answers
NOW, failure_rate since it was first measured; a file written before the outcomes were kept has none, so its
recent_failure_rate starts from the next call) and written to <data_dir>/mcp/stats.json at most every
SAVE_EVERY_S (atomic, never on the call's path: a failure to write is ignored); loaded once at the first use.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

RECENT = 100
SAVE_EVERY_S = 30.0
_lock = threading.Lock()
_stats: dict[str, dict[str, Any]] = {}
_state = {"path": None, "loaded": False, "saved_at": 0.0}


def configure(data_dir: Path | str) -> None:
    _state["path"] = Path(data_dir) / "mcp" / "stats.json"
    _state["loaded"] = False


def _load() -> None:
    if _state["loaded"]:
        return
    _state["loaded"] = True
    path = _state["path"]
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        data = {}
    for server, item in (data if isinstance(data, dict) else {}).items():
        if isinstance(item, dict):
            _stats.setdefault(server, {"calls": int(item.get("calls") or 0), "failures": int(item.get("failures") or 0),
                                       "timeouts": int(item.get("timeouts") or 0),
                                       "durations": [float(d) for d in item.get("durations") or []][-RECENT:],
                                       "outcomes": [1 if o else 0 for o in item.get("outcomes") or []][-RECENT:],
                                       "last_error_at": item.get("last_error_at")})


def record(server: str, seconds: float, ok: bool, timeout: bool = False) -> None:
    with _lock:
        _load()
        item = _stats.setdefault(server, {"calls": 0, "failures": 0, "timeouts": 0, "durations": [], "outcomes": [],
                                          "last_error_at": None})
        item["calls"] += 1
        item["durations"] = (item["durations"] + [round(float(seconds), 4)])[-RECENT:]
        item["outcomes"] = (item.get("outcomes", []) + [1 if ok else 0])[-RECENT:]
        if not ok:
            item["failures"] += 1
            item["last_error_at"] = time.time()
        if timeout:
            item["timeouts"] += 1
        due = time.monotonic() - _state["saved_at"] >= SAVE_EVERY_S
    if due:
        _save()


def _save() -> None:
    path = _state["path"]
    if path is None:
        return
    with _lock:
        _state["saved_at"] = time.monotonic()
        data = json.dumps(_stats)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(data, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass


def summary(server: str) -> dict[str, Any] | None:
    with _lock:
        _load()
        item = _stats.get(server)
        if not item or not item["calls"]:
            return None
        durations = sorted(item["durations"])
        outcomes = list(item.get("outcomes", []))
    pick = lambda share: round(1000 * durations[min(len(durations) - 1, int(share * (len(durations) - 1)))]) if durations else None  # noqa: E731
    return {"calls": item["calls"], "failures": item["failures"], "timeouts": item["timeouts"],
            "failure_rate": round(item["failures"] / item["calls"], 3), "median_ms": pick(0.5), "p95_ms": pick(0.95),
            "last_error_at": item["last_error_at"], "recent_calls": len(outcomes),
            "recent_failure_rate": round(outcomes.count(0) / len(outcomes), 3) if outcomes else None}


def forget() -> None:
    """Tests: nothing measured."""
    with _lock:
        _stats.clear()
        _state.update(loaded=True, saved_at=0.0)


__all__ = ["configure", "forget", "record", "summary"]
