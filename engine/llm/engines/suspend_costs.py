"""
The measured costs of giving the GPU back and of getting it again, per engine and model (RT-8, engines.native_suspend;
native_suspend.py reads them to choose).

  data/engines/native_suspend.json   {"version": 1, "costs": {"<engine>|<model>": {<kind>: [seconds ...], ...}}}
                                     the last KEPT samples of each kind, newest last; a new file (an older CarlEgid
                                     never reads it), rewritten whole (atomic), a file it cannot read is started again
    suspend_s / unload_s / stop_s    the action itself, from the call to its confirmation
    wake_suspend_s / wake_unload_s   back to serving after it: llama-server's and Strata's model loaded again by the
                                     next request (polled); vLLM is only stopped (owner, 2026-12-19)
    residual_mb                      what a suspended process still held on the GPU (nvidia-smi, per process)
    short_mb                         a need its suspend did NOT free (the coordinator had to stop it after all)

A cold start (the stop's way back) is not stored here: it is RT-5's measured load (load_profile.recent, the median of
the ok loads of that engine and model). A cost nobody measured is None, never 0: the choice then falls back to what
CarlEgid did before RT-8.
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
from pathlib import Path
from typing import Any, Callable

from engine.core.atomic_write import atomic_write

logger = logging.getLogger(__name__)

FILE, VERSION, KEPT = "native_suspend.json", 1, 10
KINDS = ("suspend_s", "unload_s", "stop_s", "wake_suspend_s", "wake_unload_s", "residual_mb", "short_mb")
COLD_KEPT = 10                                  # RT-5's last ok loads read for a cold start


def key(engine: str, model: str) -> str:
    return f"{engine}|{model}"


def rt5_cold(data_dir: Path) -> Callable[[str, str], float | None]:
    """RT-5's measured cold start of a model on an engine (median of its last ok loads; None = never measured)."""
    def cold(engine: str, model: str) -> float | None:
        try:
            from engine.llm.engines.load_profile import recent

            times = [float(row["load_s"]) for row in recent(data_dir)
                     if row.get("ok") and row.get("engine") == engine and row.get("model") == model
                     and isinstance(row.get("load_s"), (int, float))]
        except Exception as exc:                 # a store that cannot be read: not measured
            logger.debug("RT-5 loads not read: %s", exc)
            return None
        return float(statistics.median(times[-COLD_KEPT:])) if times else None
    return cold


class Costs:
    def __init__(self, folder: Path | str, cold: Callable[[str, str], float | None] | None = None):
        self.path = Path(folder) / FILE
        self._cold = cold if cold is not None else rt5_cold(Path(folder).parent)
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, list[float]]] | None = None

    def _load(self) -> dict[str, dict[str, list[float]]]:
        if self._data is None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                costs = raw.get("costs") if isinstance(raw, dict) and int(raw.get("version") or 0) >= 1 else None
            except (OSError, ValueError, TypeError):
                costs = None
            self._data = {name: {kind: [float(value) for value in values if isinstance(value, (int, float))][-KEPT:]
                                 for kind, values in entry.items() if kind in KINDS and isinstance(values, list)}
                          for name, entry in (costs or {}).items() if isinstance(entry, dict)}
        return self._data

    def record(self, engine: str, model: str, kind: str, value: float) -> None:
        if kind not in KINDS or value is None or value < 0 or not engine:
            return
        with self._lock:
            entry = self._load().setdefault(key(engine, model), {})
            entry[kind] = (entry.get(kind, []) + [round(float(value), 3)])[-KEPT:]
            body = json.dumps({"version": VERSION, "costs": self._data}, indent=1, sort_keys=True)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, body)
        except OSError as exc:                    # a measure never breaks a release
            logger.warning("Native suspend costs not saved: %s", exc)

    def samples(self, engine: str, model: str, kind: str) -> list[float]:
        with self._lock:
            return list(self._load().get(key(engine, model), {}).get(kind, []))

    def median(self, engine: str, model: str, kind: str) -> float | None:
        values = self.samples(engine, model, kind)
        return float(statistics.median(values)) if values else None

    def cold(self, engine: str, model: str) -> float | None:
        return self._cold(engine, model)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {name: {kind: {"median": round(statistics.median(values), 3), "n": len(values)}
                           for kind, values in entry.items() if values}
                    for name, entry in self._load().items()}


_SHARED: dict[str, Costs] = {}


def costs_in(folder: Path | str) -> Costs:
    """One store per folder (the coordinator's choice and the llama.cpp backend's share it)."""
    name = str(Path(folder).resolve())
    found = _SHARED.get(name)
    if found is None:
        found = _SHARED[name] = Costs(folder)
    return found


__all__ = ["Costs", "FILE", "KEPT", "KINDS", "VERSION", "costs_in", "key", "rt5_cold"]
