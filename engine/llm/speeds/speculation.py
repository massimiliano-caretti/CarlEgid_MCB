"""
Draft acceptance and generation speed per request kind and speculation mode (INF-6, data/speculation_speeds.json).

One row per model + machine, one cell per "<kind>/<mode>" (kind: edit | quote | chat | none; mode: what the server
runs, e.g. ngram-mod, draft-mtp, none), with plain totals so every ratio stays exact:

    requests   answered requests
    drafted    draft tokens proposed (llama-server timings.draft_n)
    accepted   draft tokens the model kept (timings.draft_n_accepted)
    tokens     tokens written (timings.predicted_n)
    seconds    seconds writing them (timings.predicted_ms / 1000)

acceptance = accepted / drafted, tokens/s = tokens / seconds. A cell whose kind does not match its mode (an edit
turn on a server started without n-grams) is the cost of never restarting for the mode.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

FILE_NAME = "speculation_speeds.json"
FIELDS = ("requests", "drafted", "accepted", "tokens", "seconds")
_STATS: dict[str, "SpeculationStats"] = {}
_LOCK = threading.Lock()


def cell(kind: str | None, mode: str) -> str:
    return f"{kind or 'none'}/{mode or 'none'}"


class SpeculationStats:
    """Totals per model + machine + kind/mode, written at once after every request (small file, off the event loop)."""

    def __init__(self, file: Path | None = None):
        self._file = Path(file) if file else None
        self._lock = threading.Lock()
        self._rows: dict[str, dict[str, dict]] = self._load()

    def _load(self) -> dict[str, dict[str, dict]]:
        if not self._file:
            return {}
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in (data if isinstance(data, dict) else {}).items() if isinstance(v, dict)}

    def record(self, model: str, machine: str, kind: str | None, mode: str, timings: dict) -> bool:
        """One answered request from llama-server's timings; False when they hold nothing to count."""
        tokens, ms = timings.get("predicted_n"), timings.get("predicted_ms")
        if not model or not isinstance(tokens, (int, float)) or not isinstance(ms, (int, float)) or tokens <= 0:
            return False
        added = {"requests": 1, "drafted": int(timings.get("draft_n") or 0),
                 "accepted": int(timings.get("draft_n_accepted") or 0), "tokens": int(tokens),
                 "seconds": max(0.0, float(ms) / 1000.0)}
        with self._lock:
            row = self._rows.setdefault(f"{model}|{machine}", {})
            totals = row.setdefault(cell(kind, mode), dict.fromkeys(FIELDS, 0))
            for name, value in added.items():
                totals[name] = round(totals.get(name, 0) + value, 3)
            text = json.dumps(self._rows, indent=1, sort_keys=True)
        self._save(text)
        return True

    def _save(self, text: str) -> None:
        if not self._file:
            return
        try:
            from engine.core.atomic_write import atomic_write

            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, text)
        except OSError as exc:
            logger.warning("Speculation speeds not saved: %s", exc)

    def summary(self) -> dict[str, dict[str, dict]]:
        """{model|machine: {kind/mode: totals + acceptance + tokens_per_s}} (None where nothing was measured)."""
        with self._lock:
            rows = json.loads(json.dumps(self._rows))
        for row in rows.values():
            for totals in row.values():
                drafted, seconds = totals.get("drafted") or 0, totals.get("seconds") or 0
                totals["acceptance"] = round(totals.get("accepted", 0) / drafted, 4) if drafted else None
                totals["tokens_per_s"] = round(totals.get("tokens", 0) / seconds, 2) if seconds else None
        return rows


def stats_at(data_dir: Path | str | None) -> SpeculationStats:
    """The stats of an engine data folder (one per file; in memory without a folder)."""
    file = Path(data_dir) / FILE_NAME if data_dir else None
    name = str(file) if file else ""
    with _LOCK:
        stats = _STATS.get(name)
        if stats is None:
            stats = _STATS[name] = SpeculationStats(file)
        return stats


def forget() -> None:
    """Tests: a new SpeculationStats reads the file again."""
    with _LOCK:
        _STATS.clear()
