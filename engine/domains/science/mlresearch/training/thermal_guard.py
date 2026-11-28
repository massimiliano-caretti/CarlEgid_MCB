"""
The thermal guard of a fine-tuning run (D113): reads the heat of the chips and grades it on a five-level ladder.

READING (engine/core/platform/sensors.py, only reads)
  Linux    one channel per hwmon chip: its sensor with the least headroom to the limit the chip DECLARES (max /
           crit); a CPU / GPU / disk that declares none gets a conservative assumed limit (ASSUMED_LIMIT_C); the CPU
           is "throttling" when its package throttle counter grew since the last reading
  NVIDIA   nvidia-smi: temperature against the declared slowdown temperature, the declared shutdown temperature, the
           hardware (throttling) and software (regulating) thermal slowdown flags, the power draw
  macOS / Windows expose no CPU temperature with a limit without privileges: only an NVIDIA GPU is graded there.

LADDER (per channel with a limit; headroom = limit - temperature, °C; the worst channel wins)
  comfort < discomfort (headroom <= 10, or the GPU regulating towards its target) < worry (<= 5) < fear (<= 2, or the
  hardware throttling to protect itself) < emergency (the chip's critical alarm, 3 °C or more above its limit, or
  within 3 °C of a declared shutdown temperature). `leaving` evaluates it with the exit margin (+3 °C), so a pause
  ends only once the chip has cooled clearly below the level that started it.

Policy (D113): above comfort -> duty cycle (rest between steps); at worry -> pause (checkpoint, VRAM freed) until
the heat is below worry again with the exit margin; at fear or above, on FEAR_SAMPLES readings in a row ->
checkpoint and stop (a resumable run).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domains.science.mlresearch.training import run_files as files

FEAR_SAMPLES = 2                  # one hot sample (a spike) never stops a run of hours

COMFORT, DISCOMFORT, WORRY, FEAR, EMERGENCY = range(5)
LEVEL_NAMES = ("comfort", "discomfort", "worry", "fear", "emergency")
HEAT_HEADROOM_C = {DISCOMFORT: 10.0, WORRY: 5.0, FEAR: 2.0}
HEAT_OVERSHOOT_C = 3.0            # this far above its limit the chip is no longer holding the temperature
HEAT_SHUTDOWN_MARGIN_C = 3.0
HEAT_EXIT_MARGIN_C = 3.0
ASSUMED_LIMIT_C = {"CPU": 95.0, "GPU": 90.0, "Disk": 70.0}   # only when the chip declares no limit (conservative)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

@dataclass
class HeatChannel:
    """The hottest sensor of one chip, relative to its limit."""
    name: str                     # "CPU (coretemp) Package id 0"
    kind: str                     # CPU | GPU | Disk | Other
    value: float
    limit: float | None           # declared or assumed; None = never graded
    shutdown: float | None = None     # a declared shutdown temperature (NVIDIA)
    alarm: bool | None = None         # the chip's critical alarm flag
    throttling: bool | None = None    # protective slowdown for heat now (CPU package throttling, NVIDIA hardware)
    regulating: bool | None = None    # ordinary regulation towards a target temperature (NVIDIA software slowdown)

    @property
    def headroom(self) -> float | None:
        return None if self.limit is None else self.limit - self.value


@dataclass
class GuardState:
    """What the guard remembers between readings: the CPU throttle counter of the last one."""
    throttle_count: int | None = None


@dataclass
class HeatReading:
    level: int                    # the heat level now
    leaving_level: int            # the level with the exit margin (to leave a pause)
    cause: str = ""
    temperatures: dict[str, float] = field(default_factory=dict)    # kind (CPU, GPU...) -> hottest °C
    power_w: float | None = None  # GPU power draw summed (NVIDIA), None = not measured


def new_state() -> GuardState:
    return GuardState()


def linux_channels(state: GuardState) -> list[HeatChannel]:
    """One channel per hwmon chip: its sensor with the least headroom (or the hottest when none has a limit)."""
    from engine.core.platform import sensors

    count = sensors.cpu_throttle_count()
    cpu_throttling = None
    if count is not None:
        cpu_throttling = state.throttle_count is not None and count > state.throttle_count
        state.throttle_count = count
    chips: dict[str, list[dict]] = {}
    for sensor in sensors.hwmon_sensors():
        chips.setdefault(sensor["chip"], []).append(sensor)
    channels = []
    for chip, items in chips.items():
        kind = items[0]["kind"]
        # When the chip declares a limit on some sensor, only those sensors count (an NVMe's "Composite" carries the
        # drive's limits; its other sensors have none and their own, different, ranges).
        declares = any(item["max"] or item["crit"] for item in items)
        best, best_key = None, None
        for item in items:
            declared = min((limit for limit in (item["max"], item["crit"]) if limit), default=None)
            if declares and declared is None:
                continue
            limit = declared if declared is not None else ASSUMED_LIMIT_C.get(kind)
            key = (limit - item["value"]) if limit is not None else -item["value"] + 1e6   # limits rank first
            if best_key is None or key < best_key:
                best, best_key = (item, limit), key
        item, limit = best
        channels.append(HeatChannel(f"{kind} ({chip}) {item['label']}", kind, item["value"], limit,
                                    alarm=item["alarm"], throttling=cpu_throttling if kind == "CPU" else None))
    return channels


async def nvidia_channels(readings: list[dict] | None) -> list[HeatChannel]:
    from engine.core.platform import sensors

    if not readings:
        return []
    limits = await sensors.nvidia_limits()
    slowdown = await sensors.nvidia_thermal_slowdown()
    channels = []
    for gpu in readings:
        if gpu.get("temp") is None:
            continue
        declared = limits.get(gpu["index"], {})
        limit = declared.get("slowdown")
        flags = slowdown.get(gpu["index"])
        channels.append(HeatChannel(
            f"GPU {gpu['index']} ({gpu.get('name', '')})", "GPU", gpu["temp"],
            limit if limit is not None else ASSUMED_LIMIT_C["GPU"], shutdown=declared.get("shutdown"),
            throttling=flags[0] if flags else None, regulating=flags[1] if flags else None))
    return channels


def heat_level(channels: list[HeatChannel], leaving: bool = False) -> tuple[int, str]:
    """(level, cause) of the worst channel with a limit; `leaving` = with the exit margin."""
    margin = HEAT_EXIT_MARGIN_C if leaving else 0.0
    worst, worst_cause = COMFORT, ""
    for channel in channels:
        if channel.limit is None:
            continue
        headroom = channel.headroom
        level = COMFORT
        if channel.alarm or headroom <= -HEAT_OVERSHOOT_C + margin or (
                channel.shutdown is not None and channel.shutdown - channel.value <= HEAT_SHUTDOWN_MARGIN_C + margin):
            level = EMERGENCY
        elif channel.throttling or headroom <= HEAT_HEADROOM_C[FEAR] + margin:
            level = FEAR
        elif headroom <= HEAT_HEADROOM_C[WORRY] + margin:
            level = WORRY
        elif headroom <= HEAT_HEADROOM_C[DISCOMFORT] + margin or channel.regulating:
            level = DISCOMFORT
        if level > worst:
            worst_cause = (f"{channel.name} {channel.value:.0f} °C, {headroom:.0f} °C from its limit "
                           f"({channel.limit:.0f} °C)")
            if channel.throttling:
                worst_cause += ", the hardware is throttling itself"
            worst = level
    return worst, worst_cause


async def read_heat(state: GuardState) -> HeatReading:
    """One reading (a few sysfs reads and short nvidia-smi calls). `state` is kept between readings."""
    import asyncio
    import sys

    from engine.core.platform import sensors

    channels: list[HeatChannel] = []
    if sys.platform.startswith("linux"):
        channels = await asyncio.to_thread(linux_channels, state)
    gpus = await sensors.nvidia_readings() or []
    channels += await nvidia_channels(gpus)
    level, cause = heat_level(channels)
    leaving, _ = heat_level(channels, leaving=True)
    hottest: dict[str, float] = {}
    for channel in channels:
        if channel.kind in ("CPU", "GPU", "Disk"):
            hottest[channel.kind] = max(channel.value, hottest.get(channel.kind, channel.value))
    power = [gpu["power"] for gpu in gpus if gpu.get("power") is not None]
    return HeatReading(level, leaving, cause, hottest, sum(power) if power else None)


# --------------------------------------------------------------------------- #
# Policy
# --------------------------------------------------------------------------- #

class ThermalPolicy:
    def __init__(self, duty_rest: float = 1.0, fear_samples: int = FEAR_SAMPLES):
        self.duty_rest = max(0.0, float(duty_rest))
        self.fear_samples = max(1, int(fear_samples))
        self.paused = False
        self._fear_count = 0

    def decide(self, heat: HeatReading | None) -> tuple[str, float, str]:
        """(control state, duty_rest, reason) for this reading; None (no sensor) = go on."""
        if heat is None:
            return files.GO, 0.0, ""
        name = LEVEL_NAMES[min(heat.level, len(LEVEL_NAMES) - 1)]
        if heat.level >= FEAR:
            self._fear_count += 1
            if self._fear_count >= self.fear_samples:
                return files.STOP, 0.0, f"heat at {name}: {heat.cause}"
        else:
            self._fear_count = 0
        if heat.level >= WORRY or (self.paused and heat.leaving_level >= WORRY):
            self.paused = True
            return files.PAUSE, 0.0, f"heat at {name}: {heat.cause or 'cooling down'}"
        self.paused = False
        if heat.level >= DISCOMFORT:
            return files.GO, self.duty_rest, f"heat at {name}: duty cycle"
        return files.GO, 0.0, ""
