"""
RT-9 (engines.param_autocalibration, off by default): the backend's side of the bounded search (param_space.py). Its
states, one per identity, in data/engines/param_tuning.json:

    identity   the llama-server build (path, size, time), the weights (identity.token: a quick fingerprint of the GGUF)
               and the GPU (machine_key and its total memory): another build, other weights or another GPU is another
               state, so a set measured on one is never used on the other (today's options there until measured);
    state      param_space's search: the last good set (its metrics), what was tried and why, the history.

At a start of a model (backend.param_tuner, throughput.attach; None = today's options, never imported) the options
come from, in this order: the set calibration_params.py forces for its measure (force()), else the last good set of
the state of THIS identity, else nothing (today's). A start that fails or a server that crashes with a stored set
rolls the state back to today's options (param_space.rollback: that set is never used again). Nothing here measures
or starts anything: the search runs only when RT-10 or the calibration invokes calibration_params.py with the GPU free.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from engine.llm.engines.param_space import Params, good, rollback

logger = logging.getLogger(__name__)

FILE_NAME = "param_tuning.json"
VERSION = 1
MAX_ENTRIES = 32


def build_of(binary: str | None) -> str:
    try:
        found = os.stat(binary) if binary else None
    except OSError:
        found = None
    return f"{binary}:{found.st_size}:{int(found.st_mtime)}" if found else ""


def identity_of(binary: str | None, gguf: str | None, total_mb: int) -> dict[str, str]:
    """The build, the weights and the GPU a state belongs to ("" fields: not known, never matched)."""
    from engine.llm.engines import identity
    from engine.llm.speeds.store import machine_key

    weights = identity.token(identity.weights_of_file(gguf)) if gguf else ""
    return {"build": build_of(binary), "weights": weights,
            "gpu": f"{machine_key(int(total_mb or 0))}:{int(total_mb or 0)}" if int(total_mb or 0) > 0 else ""}


def key_of(model: str, found: dict[str, str]) -> str | None:
    if not all(found.get(name) for name in ("build", "weights", "gpu")):
        return None
    return f"{model}|{found['build']}|{found['weights']}|{found['gpu']}"


class ParamTuner:
    def __init__(self, data_dir: Path | str):
        self._file = Path(data_dir) / "engines" / FILE_NAME
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = self._load()
        self._forced: dict[str, Params] = {}
        self._active: dict[str, tuple[str | None, Params]] = {}     # model -> (state key, the set of its start)

    # ------------------------------------------------------------------ the file
    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Option search states unreadable (%s): today's options", exc)
            return {}
        if not isinstance(data, dict) or int(data.get("version") or 0) > VERSION:
            self._newer = True                   # written by a newer CarlEgid: read nothing, never overwritten
            return {}
        return {str(k): v for k, v in (data.get("entries") or {}).items() if isinstance(v, dict)}

    def _save(self) -> None:
        if getattr(self, "_newer", False):
            return
        from engine.core.atomic_write import atomic_write

        with self._lock:
            for stale in sorted(self._entries, key=lambda k: float(self._entries[k].get("at") or 0))[
                    :max(0, len(self._entries) - MAX_ENTRIES)]:
                self._entries.pop(stale, None)
            text = json.dumps({"version": VERSION, "entries": self._entries}, indent=1, sort_keys=True)
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, text)
        except OSError as exc:
            logger.warning("Option search states not saved: %s", exc)

    def state(self, key: str) -> dict | None:
        with self._lock:
            found = self._entries.get(key)
            return json.loads(json.dumps(found)) if found is not None else None

    def put(self, key: str, state: dict, found: dict[str, str]) -> None:
        with self._lock:
            self._entries[key] = {**state, "identity": dict(found), "at": time.time()}
        self._save()

    # ------------------------------------------------------------------ a start
    def force(self, model: str, params: Params | None) -> None:
        """calibration_params.py: the next starts of `model` with `params` (None = the stored set again)."""
        if params is None:
            self._forced.pop(model, None)
        else:
            self._forced[model] = params

    async def prepare(self, backend: Any, model: str, binary: str, gguf: str | None) -> Params:
        """The set of this start of `model` (see the module docstring); remembered for the hooks below."""
        forced = self._forced.get(model)
        key, chosen = None, Params()
        try:
            gpu = await backend._gpu()
            key = key_of(model, identity_of(binary, gguf, int(getattr(gpu, "total_mb", 0) or 0)))
            stored = self.state(key) if key else None
            chosen = forced if forced is not None else (good(stored) if stored else Params())
        except Exception as exc:                  # never stops a start: today's options
            logger.debug("Option set of %s not read: %s", model, exc)
            chosen = forced if forced is not None else Params()
        self._active[model] = (key, chosen)
        if chosen != Params():
            logger.info("llama-server for %s starts with %s (%s)", model, chosen.label,
                        "a measure of the option search" if forced is not None else "the last good set measured")
        return chosen

    def _set(self, model: str) -> Params:
        return self._active.get(model, (None, Params()))[1]

    def applied(self, model: str) -> str:
        return self._set(model).label

    def cache_type(self, model: str) -> str | None:
        return self._set(model).cache_type or None

    def flash(self, model: str, today: bool) -> bool:
        value = self._set(model).flash_attn
        return today if not value else value == "on"

    def choice(self, model: str, choice: Any) -> Any:
        """P3-17's -t / -tb / -ub of this start with the set's values where it has them."""
        params = self._set(model)
        changes = {name: getattr(params, name) for name in ("threads", "threads_batch", "ubatch")
                   if getattr(params, name)}
        return replace(choice, config=replace(choice.config, **changes)) if changes else choice

    def extra_args(self, model: str, features: Any) -> list[str]:
        """-b, the split over the cards and flash attention off (the rest goes through the usual options)."""
        params, args = self._set(model), []
        if params.batch and features.has("--batch-size"):
            args += ["--batch-size", str(params.batch)]
        if params.split_mode and features.has("--split-mode"):
            args += ["--split-mode", params.split_mode]
        if params.flash_attn == "off" and features.has("--flash-attn") and features.flash_attn_takes_value:
            args += ["--flash-attn", "off"]
        return args

    def cpu_layers(self, model: str, layers: int, block_count: int) -> int:
        """The expert layers in RAM of a MoE whose experts do not all fit, moved by the set's split."""
        offset = self._set(model).split
        if not offset or not layers:
            return layers
        return max(0, min(int(block_count or layers), int(layers) + offset))

    def failed(self, model: str, why: str) -> None:
        """A start or a server with the STORED set failed: the state goes back to today's options."""
        key, params = self._active.get(model, (None, Params()))
        if key is None or params == Params() or model in self._forced:
            return
        state = self.state(key)
        if state is None or good(state) != params:
            return
        rollback(state, why)
        self.put(key, state, state.get("identity") or {})
        self._active[model] = (key, Params())
        logger.warning("llama-server for %s failed with %s (%s): back to today's options", model, params.label,
                       str(why)[:120])

    def status(self) -> dict:
        """Read only: per state its last good set, whether settled, its last events."""
        with self._lock:
            return {key: {"good": good(state).label, "settled": bool(state.get("settled")),
                          "history": (state.get("history") or [])[-5:]} for key, state in self._entries.items()}


__all__ = ["ParamTuner", "build_of", "identity_of", "key_of"]
