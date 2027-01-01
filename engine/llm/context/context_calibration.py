"""
Context calibration: the REAL memory cost of the context window of a model, learned from what Ollama allocates.

The planner (engine/llm/residency/memory_planner/) first estimates the memory of a load from the architecture (weights +
KV cache + work buffers). The runtime can allocate more (hybrid/recurrent state, vision projector, compute graphs,
CUDA context) and keeps some VRAM free for itself: a context planned to "fit whole" may then leave layers on the
CPU, where every answer is several times slower. Observation is the source of truth:

  - after every load of a model, /api/ps tells the context, `size` (all of its memory) and `size_vram`;
  - loads ENTIRELY on the GPU lie on a straight line size(ctx) = intercept + bytes_per_token x ctx: two of them
    give the line; one gives a point that the analytic per-token cost extends; a load partly on the CPU gives a
    point with inflated size (CPU-side buffers), used only until a full load is seen:
        bytes per token = (size_at_ctx - size_at_min) / (ctx - min), size_at_min from the model file estimate;
  - the VRAM the runtime needs beyond `size` (its own buffers and the free margin it keeps, e.g. llama.cpp's fit
    target) is learned when the free VRAM before the load is known: a load partly on the CPU shows the runtime
    filled the GPU up to that margin (overhead = free before - size_vram); a whole load shows the buffers it uses
    beyond `size` (free before - free after - size).

Numbers measured on a real 8 GB GPU (qwen3.5:4b Q4_K_M, f16 cache, llama-server runner) that this module reproduces:
size 3187 / 3459 / 4003 / 4275 MB at 8k / 16k / 32k / 40k (all on the GPU: 34 KB per token), 85% on the GPU at 48k,
77% at 64k; 909 MB used beyond `size`; whole up to 40k with 6.1 GB free.

Entries are per model + quantization + KV cache type (the file size and the parallel requests are checked: a
re-pulled model or another OLLAMA_NUM_PARALLEL starts again). Kept in data/context_calibration.json.
Nothing here is tuned for one machine: every number is either measured on the current one or the documented
fallback below.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MB = 1024 * 1024
FULL_SHARE = 0.99                 # size_vram / size at or above this: the whole model is on the GPU
MAX_POINTS = 8                    # observations kept per entry (one per context, the latest)
# Uncalibrated hybrid / recurrent (or unreadable) architectures: their analytic KV cost counts 1 / 0.6 (~1.67x),
# i.e. when the VRAM binds the context is about 0.6x the analytic one until a real load calibrates it
UNCALIBRATED_HYBRID_FACTOR = 0.6
# Kept beyond a learned overhead (measurement noise): 2% of the VRAM, at least 128 MB
SAFETY_RATIO = 0.02
SAFETY_MIN_MB = 128
# A slope derived from one partial load is never taken below this share of the analytic one (a sanity bound)
MIN_SLOPE_SHARE = 0.25
# A "buffers beyond size" reading above this share of the size is not plausible (other programs changed the VRAM)
MAX_EXTRA_SHARE = 0.5


def calibration_key(model: str, quantization: str | None, cache_type: str) -> str:
    return f"{model}|{quantization or '?'}|{cache_type or 'f16'}"


def safety_mb(total_vram_mb: float) -> float:
    return max(SAFETY_MIN_MB, total_vram_mb * SAFETY_RATIO)


@dataclass
class CostModel:
    """Memory of a load as a function of the context: size(ctx) + the VRAM the runtime needs beyond it."""
    source: str                    # "calibrated" (measured on this machine) | "estimated" (from the architecture)
    intercept_mb: float = 0.0
    bytes_per_token: float = 0.0
    overhead_mb: float | None = None   # learned VRAM needed beyond `size`; None = the planner's default reserve
    points: int = 0

    def size_mb(self, context: int) -> float:
        return self.intercept_mb + self.bytes_per_token * context / MB

    def describe(self) -> dict:
        return {"cost_source": self.source, "cost_kb_per_token": round(self.bytes_per_token / 1024, 1),
                "cost_points": self.points,
                "cost_overhead_mb": None if self.overhead_mb is None else int(round(self.overhead_mb))}


def fit_line(points: list[dict], *, analytic_bytes_per_token: float, analytic_size_min_mb: float,
             min_ctx: int) -> tuple[float, float] | None:
    """
    (intercept MB, bytes per token) of size(ctx) from the observations (None = no observation).
    Whole loads are exact points of the line; a partial load overstates the size, which errs on the safe side.
    """
    if not points:
        return None
    full = sorted((p for p in points if p["vram_mb"] >= FULL_SHARE * p["size_mb"]), key=lambda p: p["ctx"])
    partial = sorted((p for p in points if p["vram_mb"] < FULL_SHARE * p["size_mb"]), key=lambda p: p["ctx"])
    if len({p["ctx"] for p in full}) >= 2:
        n = len(full)
        mean_x = sum(p["ctx"] for p in full) / n
        mean_y = sum(p["size_mb"] for p in full) / n
        var = sum((p["ctx"] - mean_x) ** 2 for p in full)
        slope_mb = sum((p["ctx"] - mean_x) * (p["size_mb"] - mean_y) for p in full) / var
        if slope_mb > 0:
            return mean_y - slope_mb * mean_x, slope_mb * MB
        full = full[-1:]                                # noise: one point and the analytic slope
    if full:
        # One whole load: the line through it with the analytic slope or, when a partial load lies above it, the
        # growth up to that load if steeper (overstated by its CPU-side buffers: safe for the larger contexts, the
        # ones a plan is unsure about; the smaller ones fit anyway, like the whole load)
        anchor = full[-1]
        slope = analytic_bytes_per_token
        above = [p for p in partial if p["ctx"] > anchor["ctx"]]
        if above:
            slope = max(slope, (above[0]["size_mb"] - anchor["size_mb"]) * MB / (above[0]["ctx"] - anchor["ctx"]))
        return anchor["size_mb"] - slope * anchor["ctx"] / MB, slope
    # Partial loads only: the line from the size estimated at the minimal context to the lowest one measured (its
    # size is overstated by the CPU-side buffers: the line errs on the safe side)
    lowest = partial[0]
    slope = analytic_bytes_per_token
    if lowest["ctx"] > min_ctx:
        measured = (lowest["size_mb"] - analytic_size_min_mb) * MB / (lowest["ctx"] - min_ctx)
        slope = max(measured, analytic_bytes_per_token * MIN_SLOPE_SHARE)
    return analytic_size_min_mb - slope * min_ctx / MB, slope


class CalibrationStore:
    """Observed loads and learned overheads per model + quantization + cache type, persisted in a JSON file."""

    def __init__(self, file: Path | None = None):
        self._file = file
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        if not self._file:
            return {}
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in (data if isinstance(data, dict) else {}).items() if isinstance(v, dict)}

    def _save(self) -> None:
        if not self._file:
            return
        try:
            from engine.core.atomic_write import atomic_write

            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, json.dumps(self._entries, indent=2, sort_keys=True))   # never half-written
        except OSError as exc:
            logger.warning("Context calibration not saved: %s", exc)

    def entry(self, key: str, file_mb: int = 0, parallel: int = 1) -> dict | None:
        """The entry of a model, None when unknown or measured on another file / number of parallel requests."""
        entry = self._entries.get(key)
        if not entry:
            return None
        if (file_mb and entry.get("file_mb") and abs(int(entry["file_mb"]) - file_mb) > 1) \
                or int(entry.get("parallel") or 1) != parallel:
            return None
        return entry

    def record(self, key: str, *, ctx: int, size_mb: float, vram_mb: float, file_mb: int = 0, parallel: int = 1,
               extra_mb: float | None = None, overhead_mb: float | None = None, keep_whole: bool = False) -> dict:
        """One observed load (and what it taught about the runtime's needs beyond `size`). keep_whole: a load partly on
        the CPU never takes the place of a whole one (engine/llm/residency/shared_card.py)."""
        with self._lock:
            entry = self.entry(key, file_mb, parallel)
            if entry is None:
                entry = {"points": [], "file_mb": file_mb, "parallel": parallel}
                self._entries[key] = entry
            def full(point: dict) -> bool:
                return point["vram_mb"] >= FULL_SHARE * point["size_mb"]

            new = {"ctx": int(ctx), "size_mb": round(float(size_mb), 1), "vram_mb": round(float(vram_mb), 1),
                   "t": int(time.time())}
            kept = keep_whole and not full(new) and any(p.get("ctx") == ctx and full(p) for p in entry.get("points", []))
            points = [p for p in entry.get("points", []) if kept or p.get("ctx") != ctx] + ([] if kept else [new])
            # The oldest go first; with keep_whole the split ones before any whole one
            points.sort(key=lambda p: (keep_whole and full(p), p["t"]))
            entry["points"] = points[-MAX_POINTS:]
            if extra_mb is not None:
                entry["extra_mb"] = round(float(extra_mb), 1)
            if overhead_mb is not None:
                entry["overhead_mb"] = round(float(overhead_mb), 1)
            entry["updated"] = int(time.time())
            self._save()
            return dict(entry)

    def entries(self) -> dict[str, dict]:
        return {key: dict(value) for key, value in self._entries.items()}


def learned_overhead(entry: dict | None, default_mb: float) -> float | None:
    """
    VRAM the runtime needs beyond `size` from the measurements (None = nothing learned): the overhead of a partial
    load, or the buffers measured beside a whole load plus the default free margin; the larger when both exist.
    """
    if not entry:
        return None
    candidates = []
    if entry.get("overhead_mb") is not None:
        candidates.append(float(entry["overhead_mb"]))
    if entry.get("extra_mb") is not None:
        candidates.append(float(entry["extra_mb"]) + default_mb)
    return max(candidates) if candidates else None


def plausible_extra(extra_mb: float, size_mb: float) -> bool:
    return 0 <= extra_mb <= size_mb * MAX_EXTRA_SHARE


def as_dict(cost: CostModel) -> dict:
    return asdict(cost)
