"""
RT-9 (engines.adaptive_parallel, off by default): llama-server's slots per GPU from what was measured, never guessed.

Today a server starts with llamacpp.parallel slots (1 by default). With the switch, a start of a model may get more,
only from the measures of the LAST start of the same model on the same machine, build and KV cache type
(data/engines/adaptive_slots.json, written after each start is ready):
  kv_mb_per_token   the KV cache llama.cpp allocated (its "KV buffer size" lines on the GPU, the drafter's included)
                    over the tokens of that cache (-c);
  free_after_mb     the VRAM still free once that start was ready (nvidia-smi before minus what the start took);
  slots, context    the slots and the per-request context of that start.
The next start adds a slot for each full slot's KV cache the measured headroom holds beyond the reserve CarlEgid keeps
on the GPU (a slot costs its context of KV, or the light slot's reserve inside a unified pool), after the KV a larger
context would add to the slots already there; at most MAX_SLOTS, never fewer than llamacpp.parallel. Unknown (no
start measured, no KV line printed, no GPU measured) = llamacpp.parallel, as before.

Only where VRAM is really spare: a model whose experts or layers fill the GPU leaves about the reserve free after its
start, so it gets no extra slot (its decode speed is never traded for slots). Rollback: a start that fails or runs
out of memory, or a server that crashes, with more slots than llamacpp.parallel, marks that count as failed for that
key: the following starts use fewer (back to llamacpp.parallel when the first extra one failed), until another build.

Batching: llama.cpp's continuous batching stays on (its default); -b / -ub are param_tuner.py's (a measured search).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from engine.llm.backends.llamacpp.kv_pool import KvPool

logger = logging.getLogger(__name__)

FILE_NAME = "adaptive_slots.json"
VERSION = 1
MAX_SLOTS = 4
MAX_ENTRIES = 64
GPU_DEVICE = r"(?:CUDA|ROCm|HIP|Vulkan|SYCL|Metal|MUSA|CANN)\d*"
KV_LINE = re.compile(rf"\b{GPU_DEVICE} KV buffer size\s*=\s*([\d.]+) MiB")


def kv_mb(output: str) -> float:
    """The KV cache a run allocated on the GPU(s) (MiB, every device, its drafter's too; 0 = not printed)."""
    return round(sum(float(size) for size in KV_LINE.findall(output or "")), 2)


def planned_slots(record: dict | None, base: KvPool, context: int, reserve_mb: int) -> tuple[int, str]:
    """(slots, why) of a start of `context` from the last measured start (`record`); base.slots when unknown."""
    if not record:
        return base.slots, "not measured yet"
    per_token, free_after = record.get("kv_mb_per_token"), record.get("free_after_mb")
    if not isinstance(per_token, (int, float)) or per_token <= 0 or not isinstance(free_after, (int, float)):
        return base.slots, "not measured yet"
    measured_slots = max(1, int(record.get("slots") or 1))
    measured_context = max(1, int(record.get("context") or context))
    per_slot = (base.reserve if base.unified else int(context)) * per_token
    if per_slot <= 0:
        return base.slots, "a slot costs no measured KV"
    grown = 0.0 if base.unified else max(0, int(context) - measured_context) * per_token * measured_slots
    spare = float(free_after) - float(reserve_mb) - grown
    extra = int(spare // per_slot) if spare > 0 else 0
    slots = min(MAX_SLOTS, measured_slots + extra)
    failed = [int(n) for n in record.get("failed") or []]       # a failure at today's count: none added either
    if failed:
        slots = min(slots, min(failed) - 1)
    slots = max(base.slots, slots)
    return slots, (f"{spare:.0f} MB spare after the last start, {per_slot:.0f} MB of KV per slot"
                   + (f", {min(failed)} slots failed before" if failed else ""))


class SlotPlanner:
    """The backend's side (backend.slot_planner, throughput.attach)."""

    def __init__(self, data_dir: Path | str):
        self._file = Path(data_dir) / "engines" / FILE_NAME
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Adaptive slots: %s unreadable (%s): measured again", self._file.name, exc)
            return {}
        if not isinstance(data, dict) or int(data.get("version") or 0) > VERSION:
            return {}                                 # written by a newer CarlEgid: as before, never overwritten
        return {str(k): v for k, v in (data.get("entries") or {}).items() if isinstance(v, dict)}

    def _save(self) -> None:
        from engine.core.atomic_write import atomic_write

        with self._lock:
            if len(self._entries) > MAX_ENTRIES:
                for stale in sorted(self._entries, key=lambda k: float(self._entries[k].get("at") or 0))[
                        :len(self._entries) - MAX_ENTRIES]:
                    self._entries.pop(stale, None)
            text = json.dumps({"version": VERSION, "entries": self._entries}, indent=1, sort_keys=True)
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, text)
        except OSError as exc:
            logger.warning("Adaptive slots not saved: %s", exc)

    @staticmethod
    def key(model: str, machine: str, cache_type: str, binary: str) -> str:
        return f"{model}|{machine}|{cache_type}|{binary}"

    def get(self, key: str) -> dict | None:
        with self._lock:
            found = self._entries.get(key)
            return dict(found) if found is not None else None

    # ------------------------------------------------------------------ a start
    def pool(self, backend: Any, model: str, pool: KvPool, features: Any, context: int, machine: str,
             total_mb: int) -> KvPool:
        """The KV layout of this start: `pool` (llamacpp.parallel's) unless the last start measured room for more."""
        self._pending = None
        if not features.has("--parallel"):
            return pool
        try:
            key = self.key(model, machine, backend._cache_type(model), backend.binary() or "")
            slots, why = planned_slots(self.get(key), pool, int(context), backend._reserve_mb(int(total_mb or 0)))
        except Exception as exc:                      # never stops a start
            logger.debug("Adaptive slots of %s not planned: %s", model, exc)
            return pool
        self._pending = (key, pool.slots)
        if slots == pool.slots:
            return pool
        logger.info("llama-server for %s starts with %d slots instead of %d (%s)", model, slots, pool.slots, why)
        return KvPool(slots, pool.unified, pool.reserve)

    def started(self, server: Any) -> None:
        """The start this planner chose for is the backend's server: its key and today's slots go with it."""
        pending = getattr(self, "_pending", None)
        if pending is not None:
            server.slot_key, server.slot_base = pending

    def measured(self, server: Any, free_before_mb: int) -> None:
        """A start is ready: its KV per token and the VRAM it left free (never raises)."""
        key, pool = getattr(server, "slot_key", None), getattr(server, "kv_pool", None)
        try:
            if not key or pool is None or not int(free_before_mb or 0):
                return
            kv = kv_mb(server.run_output())
            tokens = pool.total(int(server.context))
            if kv <= 0 or tokens <= 0:
                return
            with self._lock:
                record = self._entries.setdefault(key, {})
                record.update(kv_mb_per_token=round(kv / tokens, 6), slots=pool.slots, context=int(server.context),
                              free_after_mb=int(free_before_mb) - int(getattr(server, "vram_mb", 0) or 0),
                              at=time.time())
            self._save()
        except Exception as exc:
            logger.debug("Adaptive slots not measured: %s", exc)

    def failed(self, server: Any, why: str) -> None:
        """An out-of-memory, a failed start or a crash of a start with more slots than today's: that count failed."""
        key, pool = getattr(server, "slot_key", None), getattr(server, "kv_pool", None)
        base = int(getattr(server, "slot_base", 0) or 0)
        if not key or pool is None or pool.slots <= base:
            return
        with self._lock:
            record = self._entries.setdefault(key, {})
            record["failed"] = sorted({*(int(n) for n in record.get("failed") or []), int(pool.slots)})
            record["failed_why"], record["at"] = str(why)[:200], time.time()
        logger.warning("llama-server for %s with %d slots failed (%s): back to fewer slots", server.model, pool.slots,
                       str(why)[:120])
        self._save()


__all__ = ["MAX_SLOTS", "SlotPlanner", "kv_mb", "planned_slots"]
