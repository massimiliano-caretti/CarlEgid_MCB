"""
Per-model outcomes of the edit tools (data/edit_stats.json): successes and failures of edit_file, multi_edit,
apply_patch, replace_symbol, write_file and the near-match rescues (edit_file_near), recorded by the agent loop after
every edit call. Read by the edit format (engine/coding/assist/edit_format.py, which re-exports these names) and by the
model card's loop fit (model_card.py): a measurement of the model, so it lives with the model catalogue. A temporary
chat's edits are not measured (docs/TEMPORARY_CHAT.md).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from engine.core.service_views import SettingsView
from engine.core.temporary_scope import keeps_nothing

logger = logging.getLogger(__name__)

EDIT_STAT_TOOLS = ("edit_file", "multi_edit", "apply_patch", "replace_symbol", "write_file")
NEAR_MATCH_OUTCOME = "edit_file_near"            # an edit applied to the block old_text almost matched (near_match.py)
EDIT_STAT_OUTCOMES = EDIT_STAT_TOOLS + (NEAR_MATCH_OUTCOME,)
SEARCH_REPLACE = ("edit_file", "multi_edit")
WHOLE_BLOCK = ("replace_symbol", "write_file")
DEFAULT_MIN_SAMPLES = 8          # outcomes of a tool (group) before its measured failure rate counts
HIGH_FAILURE = 0.5               # above this a format / tool is dropped for the model
LOW_FAILURE = 0.25               # below this a small model's search/replace edits are trusted
MAX_MODELS = 200                 # models kept in the statistics file (least recently used dropped)
STATS_FILE = "edit_stats.json"


class EditStats:
    """Per-model success / failure counts of the edit tools, persisted as a small JSON file (thread-safe)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict[str, dict] | None = None

    def _load(self) -> dict[str, dict]:
        if self._data is None:
            self._data = {}
            if self.path and self.path.is_file():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        self._data = {str(k): v for k, v in loaded.items() if isinstance(v, dict)}
                except (OSError, ValueError) as exc:
                    logger.info("Edit statistics not readable, starting again: %s", exc)
        return self._data

    def _save(self) -> None:
        if not self.path:
            return
        try:
            from engine.core.atomic_write import atomic_write
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps(self._data, ensure_ascii=False, sort_keys=True))
        except Exception as exc:                        # statistics: never a reason to fail an edit
            logger.info("Edit statistics not saved: %s", exc)

    def record(self, model: str, tool: str, ok: bool) -> None:
        if not model or tool not in EDIT_STAT_OUTCOMES or keeps_nothing():
            return                                    # a temporary chat's edit: not counted (a later save keeps it)
        with self._lock:
            data = self._load()
            entry = data.setdefault(model, {})
            counts = entry.setdefault(tool, [0, 0])           # [successes, failures]
            counts[0 if ok else 1] += 1
            entry["_used"] = time.time()
            if len(data) > MAX_MODELS:
                oldest = sorted(data, key=lambda name: data[name].get("_used", 0))[:len(data) - MAX_MODELS]
                for name in oldest:
                    data.pop(name, None)
            self._save()

    def counts(self, model: str, tools: tuple[str, ...] | list[str]) -> tuple[int, int]:
        """(successes, failures) of the model summed over the tools."""
        with self._lock:
            entry = self._load().get(model) or {}
            ok = sum(int((entry.get(tool) or [0, 0])[0]) for tool in tools)
            failed = sum(int((entry.get(tool) or [0, 0])[1]) for tool in tools)
        return ok, failed

    def failure_rate(self, model: str, tools, min_samples: int = DEFAULT_MIN_SAMPLES) -> float | None:
        """Share of failed calls, None until there are min_samples outcomes."""
        ok, failed = self.counts(model, tuple(tools))
        total = ok + failed
        return failed / total if total >= max(1, min_samples) else None

    def snapshot(self, model: str) -> dict[str, list[int]]:
        with self._lock:
            entry = self._load().get(model) or {}
            return {tool: list(entry[tool]) for tool in EDIT_STAT_OUTCOMES if tool in entry}


_stores: dict[str, EditStats] = {}
_stores_lock = threading.Lock()


def stats_for(services: SettingsView) -> EditStats:
    """The statistics store of the engine (data_dir/edit_stats.json); in memory only without settings."""
    try:
        directory = Path(services.settings.paths.data_dir)
    except AttributeError:
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = EditStats(directory / STATS_FILE if directory else None)
        return store


def record_outcome(services: SettingsView, model_name: str, tool: str, ok: bool) -> None:
    """Called by the agent loop after an edit call (never raises); `tool` may also be NEAR_MATCH_OUTCOME."""
    if tool not in EDIT_STAT_OUTCOMES:
        return
    try:
        stats_for(services).record(model_name, tool, ok)
    except Exception as exc:
        logger.debug("Edit outcome not recorded: %s", exc)


__all__ = ["DEFAULT_MIN_SAMPLES", "EDIT_STAT_OUTCOMES", "EDIT_STAT_TOOLS", "EditStats", "HIGH_FAILURE", "LOW_FAILURE",
           "MAX_MODELS", "NEAR_MATCH_OUTCOME", "SEARCH_REPLACE", "STATS_FILE", "WHOLE_BLOCK", "record_outcome",
           "stats_for"]
