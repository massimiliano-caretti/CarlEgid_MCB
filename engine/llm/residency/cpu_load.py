"""
Who keeps the processor busy (slow_mode.py's diagnosis). A model partly on the CPU, and the CPU half of every GPU step,
slow down when other programs hold the cores; the note named only the GPU's programs, so a busy machine read as an
unexplained slowness. Two readings of the processes' CPU times SAMPLE_S apart: CarlEgid's own processes and the model
servers (Ollama, llama-server) are not "others". Nothing is stopped and no priority is changed (measured 2026-12-26 at a
load of 34 on 20 cores: `nice` moved nothing, each session has its own scheduler group).
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

from engine.llm.residency.contention import MAX_PROGRAMS, OWN_PROCESS_NAMES, own_pids

logger = logging.getLogger(__name__)

SAMPLE_S = 0.5
BUSY_SHARE = 0.5            # others on at least this share of the cores: worth saying
LEAST_CORES = 0.5           # a program below this is not named


@dataclass
class CpuLoad:
    cores: int
    busy: float                                   # cores the other programs use together
    programs: list[tuple[str, float]] = field(default_factory=list)      # (name, cores), the largest first

    @property
    def contended(self) -> bool:
        return self.busy >= BUSY_SHARE * self.cores


def _times() -> dict[int, tuple[str, float]]:
    import psutil
    found = {}
    for process in psutil.process_iter(["pid", "name", "cpu_times"]):
        times = process.info.get("cpu_times")
        if times is not None:
            found[process.info["pid"]] = (str(process.info.get("name") or "?"), times.user + times.system)
    return found


def between(before: dict, after: dict, seconds: float, own: set[int], cores: int) -> CpuLoad:
    """Pure: the cores used by the others between two readings; programs of the same name count together."""
    used: dict[str, float] = {}
    for pid, (name, spent) in after.items():
        was = before.get(pid)
        if was is None or pid in own or any(server in name.lower() for server in OWN_PROCESS_NAMES):
            continue
        used[name] = used.get(name, 0.0) + max(0.0, spent - was[1]) / max(seconds, 1e-6)
    ranked = sorted(used.items(), key=lambda item: item[1], reverse=True)
    return CpuLoad(cores, min(float(cores), sum(used.values())), [item for item in ranked if item[1] >= LEAST_CORES])


def read(sample_s: float = SAMPLE_S) -> CpuLoad | None:
    """Blocking (sample_s): call it off the event loop. None = not known here (no psutil)."""
    try:
        started, before = time.monotonic(), _times()
        time.sleep(sample_s)
        after = _times()
        return between(before, after, time.monotonic() - started, own_pids(), os.cpu_count() or 1)
    except Exception as exc:                      # a diagnosis: never breaks a call
        logger.debug("Processor load not read: %s", exc)
        return None


def names(load: CpuLoad) -> str:
    more = len(load.programs) - MAX_PROGRAMS
    return ", ".join(name for name, _ in load.programs[:MAX_PROGRAMS]) + (f", +{more}" if more > 0 else "")


__all__ = ["CpuLoad", "between", "names", "read"]
