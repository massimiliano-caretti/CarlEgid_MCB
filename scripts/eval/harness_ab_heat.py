"""
The thermal pause of the harness A/B, before each block: when the CPU package is at pause_at_c or more, the A/B waits
until it is below resume_at_c (a hot CPU throttles, so a run started hot measures the heat, not the arm). The
22/11 run lost a large share of its wall clock waiting for 80 °C while other work kept the machine hot, so every
part is settable (harness_ab.py --heat-pause-c / --heat-resume-c / --heat-max-wait-minutes / --no-heat-pause):

    pause_at_c      a pause starts at this temperature or above (default 92, as scripts/bench/blueprints_ab.py)
    resume_at_c     the pause ends below this temperature (default 80)
    max_wait_s      the longest single pause; then the block starts hot and the pause says so (0 = until cool)
    enabled         False = never pause (the temperature is not read)

A pause never runs past the A/B's deadline (limit_s). The seconds waited are returned and counted in the summary.

The GPU pause of the long learning runs (LRN-0): gpu_temperature() reads nvidia-smi (the hottest GPU; None without
nvidia-smi or a driver: the check is skipped), gpu_cool_down() waits while it is above limit_c and says None when
the deadline came first (a run never starts on a hot GPU). gpu_limit() is the card's own "GPU Target Temperature"
less GPU_MARGIN_C (87 -> 83 °C on the owner's laptop), else GPU_LIMIT_C: a fixed 75 °C (26/11) paused R0 at every
call, since a laptop GPU under load runs at 76-80 °C by design.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable

POLL_S = 30.0
GPU_LIMIT_C = 83.0                 # without the card's target: a laptop GPU's working heat stays below
GPU_MARGIN_C = 4.0                 # under the card's target temperature (its slowdown is far above)


@dataclass(frozen=True)
class HeatPolicy:
    pause_at_c: float = 92.0
    resume_at_c: float = 80.0
    max_wait_s: float = 0.0
    enabled: bool = True
    poll_s: float = POLL_S

    def __post_init__(self) -> None:
        if self.resume_at_c > self.pause_at_c:
            raise ValueError(f"the heat pause resumes at {self.resume_at_c:.0f} °C, above its start at "
                             f"{self.pause_at_c:.0f} °C")

    def describe(self) -> str:
        if not self.enabled:
            return "heat pause off"
        most = f", at most {self.max_wait_s / 60:.0f} min each" if self.max_wait_s > 0 else ""
        return f"paused at >= {self.pause_at_c:.0f} °C until < {self.resume_at_c:.0f} °C{most}"


def cool_down(policy: HeatPolicy, read: Callable[[], float | None], clock, say: Callable[[str], None] = print,
              limit_s: float | None = None) -> float:
    """Wait while the CPU is hot (see HeatPolicy); the seconds waited. An unreadable sensor never pauses."""
    if not policy.enabled:
        return 0.0
    value = read()
    if value is None or value < policy.pause_at_c:
        return 0.0
    longest = [s for s in (policy.max_wait_s if policy.max_wait_s > 0 else None, limit_s) if s is not None]
    most = max(0.0, min(longest)) if longest else None
    say(f"    CPU at {value:.0f} °C: paused until below {policy.resume_at_c:.0f} °C"
        + (f" (at most {most / 60:.0f} min)" if most is not None else ""))
    started = clock.now()
    while value is not None and value >= policy.resume_at_c:
        waited = clock.now() - started
        if most is not None and waited >= most:
            say(f"    still {value:.0f} °C after {waited / 60:.0f} min: the block starts anyway")
            break
        clock.sleep(policy.poll_s if most is None else min(policy.poll_s, most - waited))
        value = read()
    return clock.now() - started


class FakeSensor:
    """The dry run's CPU sensor: the scripted readings in order, then `after` (cool) for good."""

    def __init__(self, readings: list[float], after: float = 60.0):
        self.readings, self.after = list(readings), after

    def __call__(self) -> float:
        return self.readings.pop(0) if self.readings else self.after


def gpu_temperature(run: Callable = subprocess.run) -> float | None:
    """The hottest NVIDIA GPU's temperature in °C; None without nvidia-smi, a driver or a reading (no check)."""
    if run is subprocess.run and not shutil.which("nvidia-smi"):
        return None
    try:
        done = run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                   capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if getattr(done, "returncode", 1) != 0:
        return None
    values = []
    for line in str(done.stdout or "").splitlines():
        try:
            values.append(float(line.strip()))
        except ValueError:
            continue
    return max(values) if values else None


def gpu_limit(run: Callable = subprocess.run) -> float:
    """The pause threshold of this machine's GPU: its target temperature less GPU_MARGIN_C, else GPU_LIMIT_C."""
    if run is subprocess.run and not shutil.which("nvidia-smi"):
        return GPU_LIMIT_C
    try:
        done = run(["nvidia-smi", "-q", "-d", "TEMPERATURE"], capture_output=True, text=True, timeout=10)
    except Exception:
        return GPU_LIMIT_C
    targets = []
    for line in str(getattr(done, "stdout", "") or "").splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "gpu target temperature":
            try:
                targets.append(float(value.strip().split()[0]))
            except (ValueError, IndexError):
                continue
    return min(targets) - GPU_MARGIN_C if targets else GPU_LIMIT_C


def gpu_cool_down(read: Callable[[], float | None], clock, limit_c: float = GPU_LIMIT_C, poll_s: float = POLL_S,
                  limit_s: float | None = None, say: Callable[[str], None] = print) -> float | None:
    """Seconds waited until the GPU is at or below limit_c (0 at once when cool or unreadable); None when limit_s
    passed first."""
    value = read()
    if value is None or value <= limit_c:
        return 0.0
    say(f"    GPU at {value:.0f} °C: paused until {limit_c:.0f} °C or below")
    started = clock.now()
    while value is not None and value > limit_c:
        if limit_s is not None and clock.now() - started >= limit_s:
            return None
        clock.sleep(poll_s if limit_s is None else max(0.0, min(poll_s, limit_s - (clock.now() - started))) or poll_s)
        value = read()
    return clock.now() - started
