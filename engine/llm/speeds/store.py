"""The measured speeds of each model per machine (SpeedStore) and the cost of a step they give (Speeds)."""

from __future__ import annotations

import json
import os
import platform
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

from engine.llm.speeds.identity import plain, unplaced

from engine.llm.speeds.constants import (
    AGENTLESS_CONTEXT_TOKENS,
    AGENTLESS_PATCH_TOKENS,
    AGENTLESS_REPRO_TOKENS,
    AGENTLESS_VALIDATION_S,
    DEFAULT_FIRST_PROMPT_TOKENS,
    DEFAULT_OVERHEAD_S,
    DEFAULT_STEP_EVAL_TOKENS,
    DEFAULT_STEP_PROMPT_TOKENS,
    DEFAULT_TURN_STEPS,
    EMA,
    FILE_NAME,
    GENERATION_FILL,
    LOAD_S,
    MIN_EVAL_TOKENS,
    MIN_PREFILL_TOKENS,
    MIN_SAMPLES,
    SAVE_EVERY_S,
    _STORES,
    _STORES_LOCK,
    logger,
)


# --------------------------------------------------------------------------- #
# Machine facts and the persisted measurements
# --------------------------------------------------------------------------- #

def _ram_gb() -> int:
    try:
        return int(round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30))
    except (ValueError, OSError, AttributeError):
        try:
            import psutil
            return int(round(psutil.virtual_memory().total / 2 ** 30))
        except Exception:
            return 0


def machine_key(gpu_total_mb: int = 0) -> str:
    """Hardware facts the speed depends on: another machine (or another GPU) starts its measurements again."""
    gpu = int(round((gpu_total_mb or 0) / 1024))
    return f"cpu{os.cpu_count() or 0}-ram{_ram_gb()}g-gpu{gpu}g-{platform.machine() or '?'}"


def _ema(previous: float | None, value: float) -> float:
    return value if previous is None else (1 - EMA) * previous + EMA * value


class SpeedStore:
    """Measured speeds and turn profiles per model + machine, persisted in a small JSON file."""

    def __init__(self, file: Path | None = None):
        self._file = Path(file) if file else None
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = self._load()
        self._saved_at, self._dirty = time.monotonic(), False

    @staticmethod
    def key(model: str, machine: str) -> str:
        return f"{model}|{machine}"

    def _load(self) -> dict[str, dict]:
        if not self._file:
            return {}
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in (data if isinstance(data, dict) else {}).items() if isinstance(v, dict)}

    def save(self, force: bool = True) -> None:
        if not self._file or not self._dirty or (not force and time.monotonic() - self._saved_at < SAVE_EVERY_S):
            return
        with self._lock:
            text = json.dumps(self._entries, indent=2, sort_keys=True)
            self._dirty = False
            self._saved_at = time.monotonic()
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._file.with_suffix(".tmp")
            temporary.write_text(text, encoding="utf-8")
            temporary.replace(self._file)
        except OSError as exc:
            logger.warning("Strategy speeds not saved: %s", exc)

    def entry(self, model: str, machine: str) -> dict | None:
        entry = self._entries.get(self.key(model, machine)) or self._entries.get(self.key(plain(model), machine))
        if entry is None and model == plain(model):
            # asked by its plain name (the escalation's target): the newest identity of that model on this machine
            # (review 2026-10-29: never found, so the cost guard never fired)
            found = [value for key, value in self._entries.items()
                     if key.endswith(f"|{machine}") and plain(key.rsplit("|", 1)[0]) == model]
            entry = max(found, key=lambda value: float(value.get("at") or value.get("updated_at") or 0.0),
                        default=None)
        return dict(entry) if entry else None

    def _entry(self, model: str, machine: str) -> dict:
        new = self.key(model, machine)
        for old in (self.key(unplaced(model), machine), self.key(plain(model), machine)):
            if new != old and new not in self._entries and old in self._entries:  # older measures: moved once
                self._entries[new] = self._entries.pop(old)
        return self._entries.setdefault(new, {"prefill_samples": 0, "gen_samples": 0, "turns": 0})

    def record_call(self, model: str, machine: str, prompt_tokens: int, prompt_s: float, eval_tokens: int,
                    eval_s: float, step: bool = True, new_prompt_tokens: int | None = None,
                    load_s: float = 0.0) -> None:
        """
        One real model call (Ollama prompt_eval_count / prompt_eval_duration, eval_count / eval_duration).
        new_prompt_tokens: the part of the prompt Ollama really read (engine/llm/residency/prefill_cache.py; None = unknown):
        it alone measures the reading speed ("cold_prefill_tps"). prompt_eval_count over prompt_eval_duration
        ("prefill_tps", kept as before) is inflated by every cache hit. load_s: Ollama's load_duration of the call.
        """
        if not model:
            return
        with self._lock:
            entry = self._entry(model, machine)
            changed = False
            if prompt_tokens >= MIN_PREFILL_TOKENS and prompt_s > 0:
                entry["prefill_tps"] = _ema(entry.get("prefill_tps"), prompt_tokens / prompt_s)
                entry["prefill_samples"] = int(entry.get("prefill_samples", 0)) + 1
                changed = True
            if new_prompt_tokens is not None and new_prompt_tokens >= MIN_PREFILL_TOKENS and prompt_s > 0:
                entry["cold_prefill_tps"] = _ema(entry.get("cold_prefill_tps"), new_prompt_tokens / prompt_s)
                entry["cold_prefill_samples"] = int(entry.get("cold_prefill_samples", 0)) + 1
                changed = True
            if step and new_prompt_tokens is not None and (prompt_s > 0 or eval_s > 0):
                entry["step_new_prompt_tokens"] = _ema(entry.get("step_new_prompt_tokens"), max(0, new_prompt_tokens))
                changed = True
            if load_s >= LOAD_S:
                entry["load_s"] = _ema(entry.get("load_s"), load_s)
                changed = True
            if eval_tokens >= MIN_EVAL_TOKENS and eval_s > 0:
                entry["gen_tps"] = _ema(entry.get("gen_tps"), eval_tokens / eval_s)
                entry["gen_samples"] = int(entry.get("gen_samples", 0)) + 1
                changed = True
            if step and (prompt_s > 0 or eval_s > 0):         # a backend without durations teaches nothing
                entry["step_prompt_tokens"] = _ema(entry.get("step_prompt_tokens"), max(0, prompt_tokens))
                entry["step_eval_tokens"] = _ema(entry.get("step_eval_tokens"), max(0, eval_tokens))
                changed = True
            if changed:
                entry["updated_at"] = time.time()
                self._dirty = True
        self.save(force=False)

    def recent_models(self, limit: int = 20) -> list[str]:
        """The plain names of the models measured here, the most recently updated first (the engine calibration)."""
        with self._lock:
            rows = sorted(((float(value.get("updated_at") or 0.0), key.rsplit("|", 1)[0])
                           for key, value in self._entries.items()), reverse=True)
        return list(dict.fromkeys(plain(identity) for _, identity in rows if identity))[:max(0, limit)]

    def recent_gen_speeds(self, model: str, machine: str) -> list[float]:
        """The generation speeds of the model's latest calls on this machine (slow-mode detection)."""
        with self._lock:
            entry = self._entries.get(self.key(model, machine)) or {}
            return [float(v) for v in entry.get("gen_recent") or [] if isinstance(v, (int, float))]

    def add_gen_speed(self, model: str, machine: str, tokens_per_s: float, keep: int) -> None:
        """One more measured generation speed (only the last `keep` are kept)."""
        if not model or tokens_per_s <= 0:
            return
        with self._lock:
            entry = self._entry(model, machine)
            entry["gen_recent"] = (list(entry.get("gen_recent") or []) + [round(float(tokens_per_s), 2)])[-keep:]
            self._dirty = True
        self.save(force=False)

    def record_turn(self, model: str, machine: str, *, steps: int, wall_s: float, model_s: float,
                    first_prompt_tokens: int = 0) -> None:
        """A finished coding turn: its steps, the non-model seconds per step, its cold first prompt."""
        if not model or steps <= 0 or wall_s <= 0:
            return
        with self._lock:
            entry = self._entry(model, machine)
            entry["turn_steps"] = _ema(entry.get("turn_steps"), steps)
            entry["overhead_s"] = _ema(entry.get("overhead_s"), max(0.0, wall_s - model_s) / steps)
            if first_prompt_tokens >= MIN_PREFILL_TOKENS:
                entry["first_prompt_tokens"] = _ema(entry.get("first_prompt_tokens"), first_prompt_tokens)
            entry["turns"] = int(entry.get("turns", 0)) + 1
            entry["updated_at"] = time.time()
            self._dirty = True
        self.save()

    def record_load(self, model: str, machine: str, profile: dict, keep: int = 20) -> None:
        """A model load measured (RT-5, engine/llm/engines/load_profile.py) under "loads": the last `keep`, one per
        load id (its first request completes the same id later). The entry's speeds and dates are left as they are
        (an older CarlEgid ignores the key)."""
        if not model or not machine or not profile.get("id"):
            return
        with self._lock:
            entry = self._entry(model, machine)
            rows = [row for row in entry.get("loads") or [] if isinstance(row, dict) and row.get("id") != profile["id"]]
            entry["loads"] = (rows + [dict(profile)])[-max(1, keep):]
            self._dirty = True
        self.save()

    def loads(self, machine: str = "") -> list[dict]:
        """Every load profile kept (this machine's only when given), oldest first."""
        with self._lock:
            rows = [dict(row) for key, entry in self._entries.items() if not machine or key.endswith(f"|{machine}")
                    for row in entry.get("loads") or [] if isinstance(row, dict)]
        return sorted(rows, key=lambda row: float(row.get("at") or 0.0))

    def record_strategy(self, model: str, machine: str, name: str, seconds: float) -> None:
        """Measured cost of a strategy that ran (e.g. the safe mode per sample)."""
        if not model or seconds <= 0:
            return
        with self._lock:
            entry = self._entry(model, machine)
            strategies = dict(entry.get("strategies") or {})
            strategies[name] = _ema(strategies.get(name), seconds)
            entry["strategies"] = strategies
            self._dirty = True
        self.save()


def store_for(services: "SettingsView") -> SpeedStore:
    """The store of the engine's data folder (one per file; an in-memory one without a data folder)."""
    try:
        file = Path(services.settings.paths.data_dir) / FILE_NAME
    except Exception:
        file = None
    name = str(file) if file else ""
    with _STORES_LOCK:
        store = _STORES.get(name)
        if store is None:
            store = _STORES[name] = SpeedStore(file)
        return store


def store_in(data_dir: Path | str) -> SpeedStore:
    """The store of a data folder (the same one store_for gives for it)."""
    from types import SimpleNamespace

    return store_for(SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=data_dir))))


def forget_stores() -> None:
    """Drops the cached stores (tests: a new store reads the file again, as after a restart)."""
    with _STORES_LOCK:
        _STORES.clear()


# --------------------------------------------------------------------------- #
# Cost model
# --------------------------------------------------------------------------- #

@dataclass
class Speeds:
    """Measured speeds of one model on this machine and the learned profile of its turns (defaults until learned)."""
    prefill_tps: float
    gen_tps: float
    step_prompt_tokens: float = DEFAULT_STEP_PROMPT_TOKENS
    step_eval_tokens: float = DEFAULT_STEP_EVAL_TOKENS
    first_prompt_tokens: float = DEFAULT_FIRST_PROMPT_TOKENS
    overhead_s: float = DEFAULT_OVERHEAD_S
    turn_steps: float = DEFAULT_TURN_STEPS
    strategies: dict = field(default_factory=dict)
    load_s: float | None = None            # measured load time of the model (None = not measured yet)

    @classmethod
    def from_entry(cls, entry: dict | None, cold: bool = False) -> "Speeds | None":
        """
        None until the model has enough measured calls (the estimator then changes nothing). cold
        (performance.cold_prefill_stats): the reading speed and the new prompt tokens per step measured on the uncached
        part of the prompts only; otherwise the whole prompt over the reading time (as before).
        """
        prefill_key, samples_key, step_key = ("cold_prefill_tps", "cold_prefill_samples", "step_new_prompt_tokens") \
            if cold else ("prefill_tps", "prefill_samples", "step_prompt_tokens")
        if not entry or int(entry.get(samples_key, 0)) < MIN_SAMPLES or int(entry.get("gen_samples", 0)) < MIN_SAMPLES:
            return None
        if not entry.get(prefill_key) or not entry.get("gen_tps"):
            return None

        def learned(name: str, default: float) -> float:
            value = entry.get(name)
            return float(value) if isinstance(value, (int, float)) and value > 0 else default

        return cls(prefill_tps=float(entry[prefill_key]), gen_tps=float(entry["gen_tps"]),
                   step_prompt_tokens=learned(step_key, DEFAULT_STEP_PROMPT_TOKENS),
                   step_eval_tokens=learned("step_eval_tokens", DEFAULT_STEP_EVAL_TOKENS),
                   first_prompt_tokens=learned("first_prompt_tokens", DEFAULT_FIRST_PROMPT_TOKENS),
                   overhead_s=float(entry["overhead_s"]) if isinstance(entry.get("overhead_s"), (int, float))
                   else DEFAULT_OVERHEAD_S,
                   turn_steps=learned("turn_steps", DEFAULT_TURN_STEPS),
                   strategies=dict(entry.get("strategies") or {}),
                   load_s=float(entry["load_s"]) if isinstance(entry.get("load_s"), (int, float)) else None)

    def step_s(self) -> float:
        """One agent step: the new prompt tokens read, the tokens written, the tools / tests around it."""
        return (self.step_prompt_tokens / self.prefill_tps + self.step_eval_tokens / self.gen_tps
                + max(0.0, self.overhead_s))

    def cold_start_s(self) -> float:
        """The whole first prompt of a new attempt (a fresh copy: nothing cached)."""
        return self.first_prompt_tokens / self.prefill_tps

    def run_s(self, steps: float) -> float:
        return self.cold_start_s() + max(1.0, steps) * self.step_s()

    def agentless_s(self, samples: int) -> float:
        """The safe mode with `samples` patches: measured per sample when it ran before, else from the speeds."""
        measured = self.strategies.get("agentless_per_sample")
        if isinstance(measured, (int, float)) and measured > 0:
            return float(measured) * max(1, samples)
        prefill = 2 * AGENTLESS_CONTEXT_TOKENS / self.prefill_tps        # reproduction prompt + first patch prompt
        written = (AGENTLESS_REPRO_TOKENS + samples * AGENTLESS_PATCH_TOKENS) * GENERATION_FILL / self.gen_tps
        return prefill + written + (samples + 1) * AGENTLESS_VALIDATION_S

    def describe(self) -> dict:
        return {"prefill_tps": round(self.prefill_tps, 1), "gen_tps": round(self.gen_tps, 1),
                "step_s": round(self.step_s(), 1), "turn_steps": round(self.turn_steps, 1)}
