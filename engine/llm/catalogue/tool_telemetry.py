"""
Tool-call telemetry per model: how often a model gets the format of its tool calls right.

Every call the agent loop reads from a model gets ONE outcome (the first that applies, in this order):

  unknown_tool         a native call naming a tool the agent does not have
  invalid_json         arguments that could not be read even after repair (the model gets an error)
  schema               arguments readable but not matching the tool's parameters (a required one missing,
                       a wrong type, a value outside its enum): the tool still runs and decides (measured only)
  repaired_arguments   a native call whose JSON needed repair (trailing comma, Python-style dict)
  text_format          a call written in the text of the answer and recovered (detail: which format)
  native               a native call with clean arguments

and three outcomes that are not a single readable call:

  backend_parse_error  the backend refused to parse the model's tool call (the step is retried)
  truncated            a call cut by the length limit of the answer (never executed)
  unnamed              a native call without a tool name

Counts are kept per model AND machine (the same model on other hardware is measured again: quantisation, context
and speed differ) in data/tool_call_stats.json, and every model call with tool calls leaves a "tool_call_telemetry"
event in the run (Run page, scripts/bench/profile_runs.py). Measuring only: nothing here changes what the agent does or
the prompts it sends; the adaptive policies read the measures through validity() (engine/llm/catalogue/model_card.py) once MIN_SAMPLES are known.
agent.tool_call_telemetry = false turns the recording off.

Here (engine.llm, moved down in G:001.0075, C4): the outcomes, the counts per model and machine, their rates; the
classification of each call (it reads the tools' schemas and the loop's repair steps) stays in
engine/agents/tool_choice/tool_telemetry.py, which records into this store.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess, SettingsView


logger = logging.getLogger(__name__)

STATS_FILE = "tool_call_stats.json"
MAX_ENTRIES = 300                 # model x machine pairs kept (least recently used dropped)
SAVE_EVERY_S = 30.0               # the file is written at most this often (and at the end of a turn)
MIN_SAMPLES = 30                  # calls of a model before its measured rates are used by a policy

UNKNOWN_TOOL, INVALID_JSON, SCHEMA = "unknown_tool", "invalid_json", "schema"
REPAIRED_ARGUMENTS, TEXT_FORMAT, NATIVE = "repaired_arguments", "text_format", "native"
BACKEND_PARSE_ERROR, TRUNCATED, UNNAMED = "backend_parse_error", "truncated", "unnamed"
OUTCOMES = (NATIVE, REPAIRED_ARGUMENTS, TEXT_FORMAT, SCHEMA, INVALID_JSON, UNKNOWN_TOOL, BACKEND_PARSE_ERROR,
            TRUNCATED, UNNAMED)
CLEAN = (NATIVE,)
REPAIRED = (REPAIRED_ARGUMENTS, TEXT_FORMAT)
INVALID = (SCHEMA, INVALID_JSON, UNKNOWN_TOOL, BACKEND_PARSE_ERROR, TRUNCATED, UNNAMED)



def rates(counts: dict[str, int]) -> dict[str, float | int]:
    """Valid / repaired / invalid shares of a set of outcome counts (calls: their total)."""
    total = sum(int(counts.get(outcome) or 0) for outcome in OUTCOMES)
    share = lambda group: round(sum(int(counts.get(o) or 0) for o in group) / total, 4) if total else 0.0   # noqa: E731
    return {"calls": total, "native": share(CLEAN), "repaired": share(REPAIRED), "invalid": share(INVALID)}


# --------------------------------------------------------------------------- #
# Persistent counts per model and machine
# --------------------------------------------------------------------------- #

class TelemetryStore:
    """Outcome counts per "model|machine" (and the text formats seen), in a small JSON file (thread-safe)."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()             # snapshot + write in order: an older one never lands last
        self._data: dict[str, dict] | None = None
        self._dirty = False
        self._saved_at = 0.0

    @staticmethod
    def key(model: str, machine: str) -> str:
        return f"{model}|{machine}"

    def _load(self) -> dict[str, dict]:
        if self._data is None:
            self._data = {}
            if self.path and self.path.is_file():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        self._data = {str(k): v for k, v in loaded.items() if isinstance(v, dict)}
                except (OSError, ValueError) as exc:
                    logger.info("Tool-call statistics not readable, starting again: %s", exc)
        return self._data

    def record(self, model: str, machine: str, outcomes: list[tuple[str, str]]) -> None:
        from engine.core.temporary_scope import keeps_nothing      # a temporary chat's calls are not counted
        if not model or not outcomes or keeps_nothing():
            return
        with self._lock:
            data = self._load()
            entry = data.setdefault(self.key(model, machine), {"model": model, "machine": machine, "outcomes": {}, "formats": {}})
            for outcome, detail in outcomes:
                entry["outcomes"][outcome] = int(entry["outcomes"].get(outcome) or 0) + 1
                if outcome == TEXT_FORMAT and detail:
                    entry["formats"][detail] = int(entry["formats"].get(detail) or 0) + 1
            entry["updated_at"] = time.time()
            if len(data) > MAX_ENTRIES:
                for name in sorted(data, key=lambda k: data[k].get("updated_at", 0))[:len(data) - MAX_ENTRIES]:
                    data.pop(name, None)
            self._dirty = True
        self.save(force=False)

    def save(self, force: bool = True) -> None:
        if not self.path:
            return
        # The write is serialised with its snapshot: two saves racing outside the data lock let the older snapshot
        # overwrite the newer file (review 2026-10-29); nothing due: no wait for another thread's write
        with self._lock:
            if not self._dirty or (not force and time.monotonic() - self._saved_at < SAVE_EVERY_S):
                return
        with self._write_lock:
            with self._lock:
                if not self._dirty or (not force and time.monotonic() - self._saved_at < SAVE_EVERY_S):
                    return
                text = json.dumps(self._data or {}, ensure_ascii=False, sort_keys=True, indent=1)
                self._dirty = False
                self._saved_at = time.monotonic()
            try:
                from engine.core.atomic_write import atomic_write
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(self.path, text)
            except Exception as exc:                    # statistics: never a reason to fail a turn
                logger.info("Tool-call statistics not saved: %s", exc)

    def entry(self, model: str, machine: str) -> dict:
        with self._lock:
            found = self._load().get(self.key(model, machine)) or {}
            return json.loads(json.dumps(found)) if found else {}

    def validity(self, model: str, machine: str, min_samples: int = MIN_SAMPLES) -> dict | None:
        """The model's rates on this machine ({calls, native, repaired, invalid, formats}); None below min_samples."""
        entry = self.entry(model, machine)
        measured = rates(entry.get("outcomes") or {})
        if measured["calls"] < max(1, min_samples):
            return None
        return {**measured, "outcomes": dict(entry.get("outcomes") or {}), "formats": dict(entry.get("formats") or {})}

    def all_entries(self) -> list[dict]:
        with self._lock:
            return [json.loads(json.dumps(entry)) for entry in self._load().values()]


_stores: dict[str, TelemetryStore] = {}
_stores_lock = threading.Lock()


def store_for(services: "SettingsView") -> TelemetryStore:
    """The engine's store (data_dir/tool_call_stats.json); in memory only without a data folder."""
    try:
        directory = Path(services.settings.paths.data_dir)
    except (AttributeError, TypeError):
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = TelemetryStore(directory / STATS_FILE if directory else None)
        return store


def forget_stores() -> None:
    """Tests: the next store_for() reads the file again."""
    with _stores_lock:
        _stores.clear()


def enabled(services: "SettingsView") -> bool:
    return bool(getattr(getattr(getattr(services, "settings", None), "agent", None), "tool_call_telemetry", True))


async def record_outcomes(services: "ModelAccess", trace: Any, model: str, outcomes: list[tuple[str, str]]) -> None:
    """
    The outcomes of one model call: counted for the model on this machine, and one "tool_call_telemetry" event in
    the turn's trace (the run's task_store receives it through its observer). Never raises.
    """
    if not outcomes or not enabled(services):
        return
    try:
        from engine.llm.speeds.machine import current_machine

        machine = await current_machine(services)
        store_for(services).record(model, machine, outcomes)
        counts: dict[str, int] = {}
        for outcome, _ in outcomes:
            counts[outcome] = counts.get(outcome, 0) + 1
        bad = sum(count for outcome, count in counts.items() if outcome in INVALID)
        details = sorted({detail for outcome, detail in outcomes if detail and outcome != NATIVE})[:8]
        if trace is not None and hasattr(trace, "event"):
            trace.event("tool_call_telemetry", f"{len(outcomes)} call(s): " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())),
                        problem=bad > 0, model=model, machine=machine, calls=len(outcomes), invalid=bad,
                        outcomes=[f"{k}:{v}" for k, v in sorted(counts.items())], details=details)
    except Exception as exc:                            # telemetry never breaks a turn
        logger.debug("Tool-call telemetry not recorded: %s", exc)


def flush(services: "SettingsView") -> None:
    """End of a turn: the counts reach the file."""
    try:
        store_for(services).save(force=True)
    except Exception as exc:
        logger.debug("Tool-call statistics not flushed: %s", exc)
