"""
Tool-call reliability per model and machine: how often a model that was offered tools actually calls one.

Found in the turn traces (2026-10-12): qwen3-coder:30b made a tool call in 89% of the steps that offered tools,
qwen3.5:4b in 82%, the abliterated 35B in 23%: that model narrates the tool use ("I now call the agent...") instead
of calling, and no prompt changes that. The hand-off of a delegation fails on such a model, so the model of a
delegated run is chosen by this MEASURED statistic (engine/agents/delegation/budget.py, agent.run_model_by_reliability,
off until its A/B) and the Agent Gate reads it (tool_call_reliability, preferred_run_model).

One sample per model STEP that offered tools (main loop and sub-agents alike; side questions, the initial analysis and
the compactions are not steps):

  called   1 when at least one usable tool call came back (a telemetry outcome that is not invalid, or a call fixed by
           the constrained recovery), else 0. The final answer of a turn is a legitimate 0: the number is a RELATIVE
           measure between the models of the same machine, never an absolute quality.
  invalid  the invalid calls of the step the loop did not recover (unknown tool, unreadable JSON, backend parse error,
           truncated... engine/agents/tool_choice/tool_telemetry.py INVALID, less the constrained recovery's fixes).

The samples live in a rolling window (agent.tool_reliability_window: the last 200 steps) per "model|machine" in
data/tool_reliability.json, the pattern of tool_call_stats.json; the machine key is the one of the speed store
(engine/llm/speeds/store.py machine_key). Reliability = called / steps, None below
agent.tool_reliability_min_calls (10) steps.

First use on a machine: the existing turn traces (data/traces/*/*.jsonl, read only; malformed lines and unreadable
files skipped) are read once and their steps fill the windows, so the statistic starts from what this machine has
already seen; the store remembers that the backfill was done. agent.tool_call_telemetry = false records nothing.

Nothing here changes a prompt: measuring, plus the model of a delegated run when its setting is on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

STATS_FILE = "tool_reliability.json"
TRACES_DIR = "traces"
DEFAULT_WINDOW = 200              # steps kept per model and machine (agent.tool_reliability_window)
DEFAULT_MIN_CALLS = 10            # steps measured before a reliability is given (agent.tool_reliability_min_calls)
DEFAULT_MIN_RELIABILITY = 0.6     # the least reliability of a model chosen for a delegated run (agent.run_model_min_reliability)
MAX_ENTRIES = 300                 # model x machine pairs kept (least recently used dropped)
SAVE_EVERY_S = 30.0               # the file is written at most this often (and at the end of a turn)
MAX_TRACE_FILES = 2000            # traces read by the backfill at most (newest first)
STEP_KIND = "step"                # the trace record kind of a model step (turn_trace.record_call default)
# A model call that failed on the model's own tool call (the backend could not parse it): an invalid call. Other
# errors (a disconnected server, a timeout) say nothing about the model and are not sampled.
TOOL_CALL_ERROR = re.compile(r"xml syntax|tool.?call|parse|json|unexpected token", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def _settings(services: SettingsView | None = None) -> Any:
    settings = getattr(services, "settings", None)
    if settings is not None:
        return settings
    try:
        from engine.core.settings import get_settings
        return get_settings()
    except Exception as exc:                            # no configuration at hand: the defaults
        logger.debug("Settings not read for the tool-call reliability: %s", exc)
        return None


def _agent(settings: Any) -> Any:
    return getattr(settings, "agent", None)


def _int_setting(settings: Any, name: str, default: int) -> int:
    try:
        value = int(getattr(_agent(settings), name, default) or 0)
    except (TypeError, ValueError):
        value = default
    return value if value > 0 else default


def window_size(settings: Any) -> int:
    return _int_setting(settings, "tool_reliability_window", DEFAULT_WINDOW)


def min_calls(settings: Any) -> int:
    return _int_setting(settings, "tool_reliability_min_calls", DEFAULT_MIN_CALLS)


def recording_enabled(settings: Any) -> bool:
    """The measuring switch of the tool-call telemetry covers this statistic too."""
    return bool(getattr(_agent(settings), "tool_call_telemetry", True))


def by_reliability_enabled(settings: Any) -> bool:
    """agent.run_model_by_reliability: the model of a delegated run follows the measured reliability (default off)."""
    value = getattr(_agent(settings), "run_model_by_reliability", False)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "on", "yes", "1")
    return bool(value)


def configured_model(settings: Any, agent: str) -> str:
    """agent.specialists.<name>.model: the owner fixed the model of this agent ("" = none)."""
    specialists = getattr(_agent(settings), "specialists", None) or {}
    try:
        return str((specialists.get(agent) or {}).get("model") or "")
    except AttributeError:
        return ""


# --------------------------------------------------------------------------- #
# The store: rolling windows per model and machine
# --------------------------------------------------------------------------- #

class ReliabilityStore:
    """{"entries": {"model|machine": {model, machine, window: [[called, invalid], ...], updated_at}}, "backfill": {...}}."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict | None = None
        self._dirty = False
        self._saved_at = 0.0

    @staticmethod
    def key(model: str, machine: str) -> str:
        return f"{model}|{machine}"

    def _load(self) -> dict:
        if self._data is None:
            self._data = {"entries": {}, "backfill": None}
            if self.path and self.path.is_file():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    entries = loaded.get("entries") if isinstance(loaded, dict) else None
                    if isinstance(entries, dict):
                        self._data["entries"] = {str(k): v for k, v in entries.items()
                                                 if isinstance(v, dict) and isinstance(v.get("window"), list)}
                        backfill = loaded.get("backfill")
                        self._data["backfill"] = backfill if isinstance(backfill, dict) else None
                except (OSError, ValueError) as exc:
                    logger.info("Tool-call reliability not readable, starting again: %s", exc)
        return self._data

    def _record_locked(self, model: str, machine: str, called: bool, invalid: int, window: int) -> None:
        entries = self._load()["entries"]
        entry = entries.setdefault(self.key(model, machine), {"model": model, "machine": machine, "window": []})
        entry["window"].append([1 if called else 0, max(0, int(invalid or 0))])
        if len(entry["window"]) > window:
            del entry["window"][:len(entry["window"]) - window]
        entry["updated_at"] = time.time()
        if len(entries) > MAX_ENTRIES:
            for name in sorted(entries, key=lambda k: entries[k].get("updated_at", 0))[:len(entries) - MAX_ENTRIES]:
                entries.pop(name, None)
        self._dirty = True

    def record(self, model: str, machine: str, called: bool, invalid: int = 0, window: int = DEFAULT_WINDOW) -> None:
        """One step of `model` on `machine` that offered tools (never a temporary chat's)."""
        from engine.core.temporary_scope import keeps_nothing
        if not model or keeps_nothing():
            return
        with self._lock:
            self._record_locked(model, machine, called, invalid, window)
        self.save(force=False)

    def save(self, force: bool = True) -> None:
        if not self.path:
            return
        with self._lock:
            if not self._dirty or (not force and time.monotonic() - self._saved_at < SAVE_EVERY_S):
                return
            text = json.dumps(self._data or {}, ensure_ascii=False, sort_keys=True)
            self._dirty = False
            self._saved_at = time.monotonic()
        try:
            from engine.core.atomic_write import atomic_write
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, text)
        except Exception as exc:                        # statistics: never a reason to fail a turn
            logger.info("Tool-call reliability not saved: %s", exc)

    def entry(self, model: str, machine: str) -> dict:
        with self._lock:
            found = self._load()["entries"].get(self.key(model, machine)) or {}
            return json.loads(json.dumps(found)) if found else {}

    def latest_machine(self, model: str) -> str | None:
        """The machine of the model's most recent entry (the sync readers before the GPU of this process is known)."""
        with self._lock:
            entries = [e for e in self._load()["entries"].values() if e.get("model") == model]
        if not entries:
            return None
        return str(max(entries, key=lambda e: e.get("updated_at", 0)).get("machine") or "")

    def summary(self, model: str, machine: str, minimum: int = DEFAULT_MIN_CALLS, window: int = DEFAULT_WINDOW) -> dict:
        """{calls, called, invalid, reliability (None below `minimum` steps), measured, min_calls, window}."""
        samples = [s for s in self.entry(model, machine).get("window") or [] if isinstance(s, list) and len(s) == 2]
        calls = len(samples)
        called = sum(1 for c, _ in samples if c)
        invalid = sum(int(i or 0) for _, i in samples)
        measured = calls >= max(1, minimum)
        return {"calls": calls, "called": called, "invalid": invalid,
                "reliability": round(called / calls, 4) if measured else None,
                "invalid_share": round(invalid / calls, 4) if calls else None,
                "measured": measured, "min_calls": minimum, "window": window}

    def reliability(self, model: str, machine: str, minimum: int = DEFAULT_MIN_CALLS) -> float | None:
        return self.summary(model, machine, minimum)["reliability"]

    # ------------------------------------------------------------------ backfill from the traces
    def backfilled(self) -> bool:
        with self._lock:
            return self._load()["backfill"] is not None

    def backfill(self, traces_root: Path | None, machine: str, window: int = DEFAULT_WINDOW) -> dict:
        """
        Reads the existing turn traces ONCE (never written) and fills the windows with their steps, oldest first so the
        window keeps the latest. Done at most once per store, whatever it finds. Returns what was read.
        """
        if self.backfilled():
            return dict(self._data["backfill"])
        # The traces (up to MAX_TRACE_FILES) are parsed OUTSIDE the lock: a reader on the event loop (entry, summary)
        # never waits for the parse; a concurrent backfill that finished first wins below (review 2026-10-29)
        files = _trace_files(traces_root)
        samples = []
        for path in files:
            try:
                samples.extend(samples_from_trace(path))
            except Exception as exc:                     # one bad file never stops the others
                logger.debug("Trace %s skipped by the backfill: %s", path, exc)
        with self._lock:
            data = self._load()
            if data["backfill"] is not None:
                return dict(data["backfill"])
            steps = 0
            for model, called, invalid in samples:
                self._record_locked(model, machine, bool(called), invalid, window)
                steps += 1
            data["backfill"] = {"done_at": time.time(), "files": len(files), "steps": steps, "machine": machine}
            self._dirty = True
        self.save(force=True)
        if files:
            logger.info("Tool-call reliability backfilled from %d turn traces (%d steps with tools)", len(files), steps)
        return dict(self._data["backfill"])

    def all_entries(self) -> list[dict]:
        with self._lock:
            return [json.loads(json.dumps(entry)) for entry in self._load()["entries"].values()]


def _trace_files(root: Path | None) -> list[Path]:
    """The trace files, oldest first (their names start with the time of the turn), capped to the newest."""
    if root is None:
        return []
    try:
        files = sorted(Path(root).glob("*/*.jsonl"), key=lambda p: p.name)
    except OSError:
        return []
    return files[-MAX_TRACE_FILES:]


def _empty_tools_hash() -> str:
    from engine.core.ids import digest
    return digest([])


def samples_from_trace(path: Path) -> list[tuple[str, int, int]]:
    """
    (model, called, invalid) of every step of a trace file that offered tools: a record of type "call" and kind
    "step" whose tools hash is not the empty list's. A "tool_call_telemetry" event that follows a step (before the
    next call) gives its invalid calls; a step whose calls were all invalid did not call. A call that failed on the
    backend's parsing of the model's tool call counts as a step with one invalid call and no call; other errors are
    not sampled. Unreadable lines are skipped; an unreadable file gives [].
    """
    empty = _empty_tools_hash()
    samples: list[list] = []
    current: list | None = None
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                kind = record.get("type")
                if kind == "call":
                    current = None
                    if record.get("kind", STEP_KIND) != STEP_KIND or record.get("tools_hash") in (None, empty):
                        continue
                    model = str(record.get("model") or "")
                    if not model:
                        continue
                    error = str(record.get("error") or "")
                    if error:
                        if TOOL_CALL_ERROR.search(error):
                            samples.append([model, 0, 1])
                        continue
                    calls = record.get("tool_calls") or []
                    current = [model, 1 if calls else 0, 0, len(calls) if isinstance(calls, list) else 0]
                    samples.append(current)
                elif kind == "event" and record.get("kind") == "tool_call_telemetry" and current is not None:
                    if record.get("model") not in (None, current[0]):
                        continue
                    try:
                        invalid = max(0, int(record.get("invalid") or 0))
                    except (TypeError, ValueError):
                        invalid = 0
                    current[2] += invalid
                    if current[3] and current[2] >= current[3]:
                        current[1] = 0                   # every call of the step was invalid: it did not call
    except (OSError, ValueError) as exc:                 # unreadable file: nothing from it
        logger.debug("Trace %s not read for the reliability: %s", path, exc)
        return []
    return [(model, called, invalid) for model, called, invalid, *_ in samples]


# --------------------------------------------------------------------------- #
# The engine's store and the machine
# --------------------------------------------------------------------------- #

_stores: dict[str, ReliabilityStore] = {}
_stores_lock = threading.Lock()


def store_for(services: SettingsView | None = None) -> ReliabilityStore:
    """The engine's store (data_dir/tool_reliability.json); in memory only without a data folder."""
    settings = _settings(services)
    try:
        directory = Path(settings.paths.data_dir)
    except (AttributeError, TypeError):
        directory = None
    key = str(directory or "")
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = ReliabilityStore(directory / STATS_FILE if directory else None)
        return store


def forget_stores() -> None:
    """Tests: the next store_for() reads the file again."""
    with _stores_lock:
        _stores.clear()


def _known_machine() -> str | None:
    """The machine key of this process once the GPU was probed (strategy_budget.current_machine), else None."""
    from engine.llm.speeds import machine
    return machine._MACHINE[0] if machine._MACHINE else None


def _traces_root(settings: Any) -> Path | None:
    try:
        return Path(settings.paths.data_dir) / TRACES_DIR
    except (AttributeError, TypeError):
        return None


def _ensure_backfilled(store: ReliabilityStore, settings: Any, machine: str) -> None:
    if not store.backfilled():
        try:
            store.backfill(_traces_root(settings), machine, window_size(settings))
        except Exception as exc:                        # the backfill is a help: never a reason to fail
            logger.info("Tool-call reliability backfill skipped: %s", exc)


async def _machine(services: ModelAccess) -> str:
    from engine.llm.speeds.machine import current_machine
    return await current_machine(services)


# --------------------------------------------------------------------------- #
# Recording (engine/agents/loop/model_call.py)
# --------------------------------------------------------------------------- #

def step_sample(outcomes: list[tuple[str, str]], calls: list[dict] | None, recovered: Iterable[str] = ()) -> tuple[bool, int]:
    """
    (called, invalid) of one step from its telemetry outcomes (model_call._call_outcomes: the unparsed calls first,
    then one per call) and the ids of the calls the constrained recovery fixed.
    """
    from engine.llm.catalogue import tool_telemetry

    calls = list(calls or [])
    fixed = set(recovered or ())
    aligned = [None] * max(0, len(outcomes) - len(calls)) + calls
    called = False
    invalid = 0
    for call, (outcome, _) in zip(aligned, outcomes):
        if outcome not in tool_telemetry.INVALID or (call is not None and call.get("id") in fixed):
            called = True
        else:
            invalid += 1
    return called, invalid


async def record_step(services: ModelAccess, model: str, outcomes: list[tuple[str, str]], *, offered: bool,
                      calls: list[dict] | None = None, recovered: Iterable[str] = ()) -> None:
    """One model step: sampled when tools were offered. Never raises."""
    if not offered or not model:
        return
    try:
        settings = _settings(services)
        if not recording_enabled(settings):
            return
        called, invalid = step_sample(outcomes, calls, recovered)
        machine = await _machine(services)
        store = store_for(services)
        await asyncio.to_thread(_ensure_backfilled, store, settings, machine)   # parses traces + fsync (review 2026-10-29)
        await asyncio.to_thread(store.record, model, machine, called, invalid, window_size(settings))  # its save
        #                                                       fsyncs (10-13 ms measured 2026-10-28): off the loop
    except Exception as exc:                            # statistics never break a turn
        logger.debug("Tool-call reliability not recorded: %s", exc)


async def record_failed_step(services: ModelAccess, model: str) -> None:
    """A model call that failed on the backend's parsing of the model's own tool call: a step with one invalid call."""
    from engine.llm.catalogue.tool_telemetry import BACKEND_PARSE_ERROR
    await record_step(services, model, [(BACKEND_PARSE_ERROR, "")], offered=True)


def flush(services: SettingsView) -> None:
    """End of a turn: the samples reach the file."""
    try:
        store_for(services).save(force=True)
    except Exception as exc:
        logger.debug("Tool-call reliability not flushed: %s", exc)


# --------------------------------------------------------------------------- #
# Reading (the Agent Gate, the delegation, the model card, the classification line)
# --------------------------------------------------------------------------- #

def summary_for(services: SettingsView | None, model: str, machine: str | None = None) -> dict:
    """The model card section: the window's numbers on `machine` (default: this machine, else the model's latest)."""
    settings = _settings(services)
    store = store_for(services)
    machine = machine or _known_machine()
    if machine:
        _ensure_backfilled(store, settings, machine)
    else:
        machine = store.latest_machine(model) or ""
    return {**store.summary(model, machine, min_calls(settings), window_size(settings)), "machine": machine}


def tool_call_reliability(model: str, services: SettingsView | None = None) -> float | None:
    """
    The measured tool-call reliability of `model` on this machine (0..1), None when fewer than
    agent.tool_reliability_min_calls steps were measured (or nothing is known). Synchronous: the machine key is the one
    probed by this process; before that probe the model's latest entry is read.
    """
    if not model:
        return None
    try:
        return summary_for(services, model)["reliability"]
    except Exception as exc:                            # a reader: never a reason to fail
        logger.debug("Tool-call reliability of %s not read: %s", model, exc)
        return None


async def reliability_for(services: ModelAccess, model: str) -> float | None:
    """tool_call_reliability with the machine key probed now (the async callers)."""
    try:
        machine = await _machine(services)
        return (await asyncio.to_thread(summary_for, services, model, machine))["reliability"]   # its backfill: off the loop (review 2026-10-29)
    except Exception as exc:
        logger.debug("Tool-call reliability of %s not read: %s", model, exc)
        return None


def preferred_run_model(agent: Any, candidates: list[str], *, loaded: Iterable[str] | None = None,
                        fits: Iterable[str] | None = None, chat_model: str | None = None,
                        services: SettingsView | None = None) -> str | None:
    """
    The model to run a DELEGATED agent on, among `candidates` (the gate passes the loaded + available chat models, in
    its order of preference), or None = keep today's choice:

      - None when agent.run_model_by_reliability is off, or the agent has a fixed model (agent.specialists.<name>.model);
      - a candidate needs a measured reliability >= agent.run_model_min_reliability (default 0.6);
      - an already loaded model is preferred (`loaded`, plus the chat's model: it is loaded during the turn), then one
        that fits next to the loaded ones (`fits`: no eviction); a model that would evict the chat's model is chosen only
        with agent.run_model_may_evict (default false);
      - within a tier the highest reliability wins, ties keep the candidates' order.

    `agent` is the agent's name or an object with a `name`.
    """
    settings = _settings(services)
    if not by_reliability_enabled(settings):
        return None
    name = agent if isinstance(agent, str) else str(getattr(agent, "name", "") or "")
    if configured_model(settings, name):
        return None
    try:
        minimum = float(getattr(_agent(settings), "run_model_min_reliability", DEFAULT_MIN_RELIABILITY))
    except (TypeError, ValueError):
        minimum = DEFAULT_MIN_RELIABILITY
    may_evict = bool(getattr(_agent(settings), "run_model_may_evict", False))
    resident = set(loaded or ()) | ({chat_model} if chat_model else set())
    alongside = set(fits or ())
    ranked: list[tuple[int, float, int, str]] = []
    for index, candidate in enumerate(dict.fromkeys(c for c in candidates or [] if c)):
        score = tool_call_reliability(candidate, services)
        if score is None or score < minimum:
            continue
        if candidate in resident:
            tier = 0
        elif candidate in alongside:
            tier = 1
        elif may_evict:
            tier = 2
        else:
            continue
        ranked.append((tier, -score, index, candidate))
    return min(ranked)[3] if ranked else None


def table(services: SettingsView | None = None) -> list[dict]:
    """Every entry's numbers (diagnostics, scripts): model, machine, calls, called, invalid, reliability."""
    settings = _settings(services)
    rows = []
    for entry in store_for(services).all_entries():
        summary = store_for(services).summary(entry["model"], entry["machine"], min_calls(settings), window_size(settings))
        rows.append({"model": entry["model"], "machine": entry["machine"], **summary})
    return sorted(rows, key=lambda row: (-row["calls"], row["model"]))
