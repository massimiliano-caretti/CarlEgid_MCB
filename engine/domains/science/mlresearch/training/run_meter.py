"""
Measures of a training run (standard library only; torch is passed in by the worker, never imported here).

  in the worker      RunMeter: trained tokens per second (the tokens with a label, never the padding), peak VRAM as
                     torch's max_memory_allocated AND as the device's own used memory (what other programs see),
                     peak RSS, training wall time, steps; the exact library versions of the training Python
  in the supervisor  EnergyMeter: energy in Wh integrated from the GPU power draw (nvidia-smi power.draw, trapezoids
                     between samples), "not measured" where no reading exists; the hottest temperature per kind
The worker appends one line per segment (between pauses) to metrics/segments.jsonl; the supervisor merges them with
its energy into metrics/run_metrics.json.
"""

from __future__ import annotations

import sys
import time
from importlib import metadata
from typing import Any, Callable

MB = 1024 * 1024
VERSION_PACKAGES = ("torch", "transformers", "peft", "accelerate", "bitsandbytes", "liger-kernel", "triton",
                    "safetensors", "datasets", "numpy", "psutil")
NOT_MEASURED = "not measured"


# --------------------------------------------------------------------------- #
# Process and device readings
# --------------------------------------------------------------------------- #

def peak_rss_mb() -> float | None:
    """The process's peak resident memory: getrusage on POSIX (KB on Linux, bytes on macOS), psutil elsewhere."""
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(peak / MB if sys.platform == "darwin" else peak / 1024, 1)
    except (ImportError, OSError, ValueError):
        pass
    try:
        import psutil

        info = psutil.Process().memory_info()
        return round(getattr(info, "peak_wset", info.rss) / MB, 1)
    except Exception:                               # psutil missing or denied: unknown, never a failure
        return None


def _backend(torch: Any, device: str) -> Any:
    """torch.cuda (CUDA and ROCm), torch.xpu or None for the device type."""
    if torch is None:
        return None
    if device == "cuda":
        return torch.cuda
    if device == "xpu":
        return getattr(torch, "xpu", None)
    return None


def device_memory_mb(torch: Any, device: str) -> tuple[float | None, float | None]:
    """(torch's peak allocated MB, the device's used MB now), None where the backend gives no such reading."""
    try:
        backend = _backend(torch, device)
        if backend is not None:
            allocated = backend.max_memory_allocated() / MB
            free, total = backend.mem_get_info()
            return round(allocated, 1), round((total - free) / MB, 1)
        if device == "mps" and torch is not None:
            return round(torch.mps.current_allocated_memory() / MB, 1), round(torch.mps.driver_allocated_memory() / MB, 1)
    except Exception:                               # a backend without that call: not measured
        pass
    return None, None


def runtime_versions(torch: Any = None) -> dict[str, str]:
    """Exact versions in THIS Python (importlib.metadata) and the accelerator runtime torch was built for."""
    found: dict[str, str] = {"python": sys.version.split()[0]}
    for name in VERSION_PACKAGES:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    version = getattr(torch, "version", None)
    for key, attribute in (("cuda", "cuda"), ("rocm", "hip")):
        value = getattr(version, attribute, None)
        if value:
            found[key] = str(value)
    try:
        cudnn = torch.backends.cudnn.version() if torch is not None else None
        if cudnn:
            found["cudnn"] = str(cudnn)
    except Exception:
        pass
    return found


# --------------------------------------------------------------------------- #
# The worker's meter
# --------------------------------------------------------------------------- #

class RunMeter:
    def __init__(self, torch: Any = None, device: str = "cpu", clock: Callable[[], float] = time.monotonic,
                 rss: Callable[[], float | None] = peak_rss_mb):
        self._torch, self.device, self._clock, self._rss = torch, device, clock, rss
        self.started = clock()
        self.tokens = self.steps = self.last_tokens = 0
        self.peak_allocated = self.peak_device = self.peak_rss = None
        self.last_allocated = self.last_used = None          # the last step's readings (UNS-10 training logs)

    @staticmethod
    def _max(current: float | None, value: float | None) -> float | None:
        if value is None:
            return current
        return value if current is None else max(current, value)

    def step(self, tokens: int) -> None:
        self.last_tokens = int(tokens)
        self.tokens += self.last_tokens
        self.steps += 1
        allocated, used = device_memory_mb(self._torch, self.device)
        self.last_allocated, self.last_used = allocated, used
        self.peak_allocated = self._max(self.peak_allocated, allocated)
        self.peak_device = self._max(self.peak_device, used)
        self.peak_rss = self._max(self.peak_rss, self._rss())

    def summary(self) -> dict:
        wall = max(1e-9, self._clock() - self.started)
        return {"device": self.device, "steps": self.steps, "tokens_trained": self.tokens,
                "tokens_per_s": round(self.tokens / wall, 2), "wall_s": round(wall, 3),
                "peak_vram_allocated_mb": self.peak_allocated if self.peak_allocated is not None else NOT_MEASURED,
                "peak_device_used_mb": self.peak_device if self.peak_device is not None else NOT_MEASURED,
                "peak_rss_mb": self.peak_rss if self.peak_rss is not None else NOT_MEASURED,
                "versions": runtime_versions(self._torch)}


# --------------------------------------------------------------------------- #
# The supervisor's meter (energy and temperatures)
# --------------------------------------------------------------------------- #

class EnergyMeter:
    def __init__(self, energy_wh: float = 0.0):
        self.energy_wh = float(energy_wh)          # carried over from the earlier segments of the run
        self.measured = energy_wh > 0
        self._last: tuple[float, float] | None = None
        self.power_peak_w: float | None = None
        self.temperatures: dict[str, float] = {}   # kind -> hottest °C seen

    def sample(self, now: float, power_w: float | None, temperatures: dict[str, float] | None = None) -> None:
        """One reading while the worker runs; power_w = None where no power reading exists."""
        for kind, value in (temperatures or {}).items():
            self.temperatures[kind] = max(value, self.temperatures.get(kind, value))
        if power_w is None:
            self._last = None
            return
        self.measured = True
        self.power_peak_w = max(power_w, self.power_peak_w or power_w)
        if self._last is not None:
            before_t, before_w = self._last
            self.energy_wh += (before_w + power_w) / 2 * max(0.0, now - before_t) / 3600
        self._last = (now, power_w)

    def gap(self) -> None:
        """The worker stopped (a pause): the next sample starts a new integration."""
        self._last = None

    def summary(self) -> dict:
        return {"energy_wh": round(self.energy_wh, 3) if self.measured else NOT_MEASURED,
                "power_peak_w": self.power_peak_w if self.power_peak_w is not None else NOT_MEASURED,
                "temperatures_max_c": dict(sorted(self.temperatures.items())) or NOT_MEASURED}


# --------------------------------------------------------------------------- #
# The whole run (the worker's segments between pauses + the supervisor's energy)
# --------------------------------------------------------------------------- #

def merge_segments(segments: list[dict], energy: dict, run_wall_s: float) -> dict:
    """metrics/run_metrics.json: every field over the segments of the run (sums, peaks, the last versions)."""
    def peak(key: str):
        values = [item[key] for item in segments if isinstance(item.get(key), (int, float))]
        return max(values) if values else NOT_MEASURED

    tokens = sum(int(item.get("tokens_trained") or 0) for item in segments)
    wall = sum(float(item.get("wall_s") or 0.0) for item in segments)
    return {"segments": len(segments), "steps": sum(int(item.get("steps") or 0) for item in segments),
            "tokens_trained": tokens, "tokens_per_s": round(tokens / wall, 2) if wall > 0 else NOT_MEASURED,
            "train_wall_s": round(wall, 3), "run_wall_s": round(run_wall_s, 3),
            "peak_vram_allocated_mb": peak("peak_vram_allocated_mb"), "peak_device_used_mb": peak("peak_device_used_mb"),
            "peak_rss_mb": peak("peak_rss_mb"), "device": segments[-1].get("device") if segments else NOT_MEASURED,
            "versions": segments[-1].get("versions", {}) if segments else {}, **energy}
