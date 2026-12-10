"""
Hardware sensor readings of this computer (temperatures, NVIDIA GPU state, thermal throttling): only reads.

Read by the `hardware_sensors` tool (engine/tools/desktop/hardware_sensors.py, which formats them for the model);
this module knows nothing of tools. Sources (free, already installed with the system or
the driver):

  Linux    /sys/class/hwmon (coretemp, k10temp, amdgpu, nvme, acpitz...), /sys/class/thermal as a fallback,
           /sys/devices/system/cpu/*/thermal_throttle
  NVIDIA   nvidia-smi (Linux and Windows: comes with the driver)
  Windows  WMI MSAcpi_ThermalZoneTemperature (often needs administrator rights; LibreHardwareMonitor otherwise)
  macOS    no unprivileged temperature sensor: only the thermal throttling state (pmset -g therm)
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from engine.core.platform.probes import run_quick

HWMON_DIR = Path("/sys/class/hwmon")
THERMAL_DIR = Path("/sys/class/thermal")
NVIDIA_FIELDS = "index,name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,fan.speed"
NVIDIA_CLOCKS = "clocks.sm,clocks.mem,clocks.max.sm,power.limit,enforced.power.limit"   # asked too; a driver refusing them: without
MAX_PLAUSIBLE_C = 150.0               # some drivers report placeholder limits (e.g. 65261 °C): ignored
CPU_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "soc_thermal")
GPU_CHIPS = ("amdgpu", "radeon", "nouveau", "i915", "xe")


def read_value(path: Path) -> str | None:
    """A sysfs / procfs value as stripped text, None when the file is missing or unreadable."""
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _celsius(path: Path) -> float | None:
    """A sysfs millidegree value as °C, None when missing or implausible."""
    text = read_value(path)
    if text is None or not re.fullmatch(r"-?\d+", text):
        return None
    value = int(text) / 1000
    return value if -40 < value < MAX_PLAUSIBLE_C else None


def _kind(chip: str) -> str:
    if chip in CPU_CHIPS:
        return "CPU"
    if chip in GPU_CHIPS:
        return "GPU"
    if chip.startswith("nvme") or chip in ("drivetemp",):
        return "Disk"
    return "Other"


def hwmon_sensors(root: Path = HWMON_DIR) -> list[dict]:
    """
    Every hwmon temperature: {"chip", "kind", "label", "value", "max", "crit", "alarm"} (°C; a limit is None when the
    chip declares none or an implausible one; "alarm" = the chip's critical alarm flag, None when absent).
    """
    found = []
    for folder in sorted(root.glob("hwmon*")):
        chip = read_value(folder / "name") or folder.name
        for source in sorted(folder.glob("temp*_input"), key=lambda path: int(re.sub(r"\D", "", path.name) or 0)):
            stem = source.name[:-len("_input")]
            value = _celsius(source)
            if value is None:
                continue
            alarm = read_value(folder / f"{stem}_crit_alarm")
            found.append({"chip": chip, "kind": _kind(chip), "label": read_value(folder / f"{stem}_label") or stem,
                          "value": value, "max": _celsius(folder / f"{stem}_max"),
                          "crit": _celsius(folder / f"{stem}_crit"), "alarm": alarm == "1" if alarm else None})
    return found


def hwmon_readings(root: Path = HWMON_DIR) -> list[dict]:
    """One entry per hwmon chip: {"chip", "kind", "sensors": [(label, °C, limit °C or None)]}."""
    chips: dict[str, dict] = {}
    for sensor in hwmon_sensors(root):
        limit = min((item for item in (sensor["max"], sensor["crit"]) if item), default=None)
        entry = chips.setdefault(sensor["chip"], {"chip": sensor["chip"], "kind": sensor["kind"], "sensors": []})
        entry["sensors"].append((sensor["label"], sensor["value"], limit))
    return list(chips.values())


def thermal_zone_readings(root: Path = THERMAL_DIR) -> list[dict]:
    """Fallback without hwmon: /sys/class/thermal/thermal_zone*/temp (millidegrees) with its type."""
    sensors = []
    for zone in sorted(root.glob("thermal_zone*")):
        value = _celsius(zone / "temp")
        if value is not None:
            sensors.append((read_value(zone / "type") or zone.name, value, None))
    return [{"chip": "thermal zones", "kind": "Other", "sensors": sensors}] if sensors else []


NVIDIA_THROTTLE_FIELDS = ("clocks_event_reasons.hw_thermal_slowdown,clocks_event_reasons.sw_thermal_slowdown",
                          "clocks_throttle_reasons.hw_thermal_slowdown,clocks_throttle_reasons.sw_thermal_slowdown")
NVIDIA_LIMIT_LABELS = {"slowdown": "GPU Slowdown Temp", "shutdown": "GPU Shutdown Temp",
                       "target": "GPU Target Temperature", "max_operating": "GPU Max Operating Temp"}
_nvidia_limits_cache: dict[str, dict[str, float]] | None = None


def _number(text: str) -> float | None:
    """A cell of nvidia-smi as a number, None for "N/A", "[N/A]", "Not Supported" and the like."""
    try:
        return float(text)
    except ValueError:
        return None


async def nvidia_readings() -> list[dict] | None:
    """
    One dict per NVIDIA GPU: {"index", "name", "temp", "load", "memory_used", "memory_total", "power", "fan",
    "clock_sm", "clock_mem", "clock_sm_max", "power_limit"} (numbers or None), None without nvidia-smi or a working
    driver. A driver that refuses the clock fields is asked again without them (their values None).
    """
    if not shutil.which("nvidia-smi"):
        return None
    code, output = await run_quick(["nvidia-smi", f"--query-gpu={NVIDIA_FIELDS},{NVIDIA_CLOCKS}",
                                    "--format=csv,noheader,nounits"])
    if code != 0:
        code, output = await run_quick(["nvidia-smi", f"--query-gpu={NVIDIA_FIELDS}", "--format=csv,noheader,nounits"])
    if code != 0:
        return None
    readings = []
    for row in output.strip().splitlines():
        cells = [cell.strip() for cell in row.split(",")]
        if len(cells) < 8:
            continue
        index, name, temp, load, used, total, power, fan = cells[:8]
        extra = [_number(cell) for cell in cells[8:13]] + [None] * max(0, 13 - len(cells))
        readings.append({"index": index, "name": name, "temp": _number(temp), "load": _number(load),
                         "memory_used": _number(used), "memory_total": _number(total), "power": _number(power),
                         "fan": _number(fan), "clock_sm": extra[0], "clock_mem": extra[1], "clock_sm_max": extra[2],
                         # laptops answer [N/A] for power.limit and give the limit in force as enforced.power.limit
                         "power_limit": extra[3] if extra[3] is not None else extra[4]})
    return readings


async def nvidia_thermal_slowdown() -> dict[str, tuple[bool, bool]]:
    """Per GPU index: (hardware thermal slowdown active, software thermal slowdown active); {} when unknown."""
    if not shutil.which("nvidia-smi"):
        return {}
    for fields in NVIDIA_THROTTLE_FIELDS:            # newer drivers say "clocks_event_reasons", older "throttle"
        code, output = await run_quick(["nvidia-smi", f"--query-gpu=index,{fields}", "--format=csv,noheader"])
        if code == 0 and output.strip():
            states = {}
            for row in output.strip().splitlines():
                cells = [cell.strip() for cell in row.split(",")]
                if len(cells) >= 3:
                    states[cells[0]] = (cells[1] == "Active", cells[2] == "Active")
            return states
    return {}


async def nvidia_limits() -> dict[str, dict[str, float]]:
    """
    The temperature limits each GPU declares (°C), by GPU index: "slowdown", "shutdown", "target", "max_operating"
    when the driver gives them. They never change, so they are read once per process.
    """
    global _nvidia_limits_cache
    if _nvidia_limits_cache is not None:
        return _nvidia_limits_cache
    if not shutil.which("nvidia-smi"):
        return {}
    code, output = await run_quick(["nvidia-smi", "-q", "-d", "TEMPERATURE"])
    if code != 0:
        return {}
    limits: dict[str, dict[str, float]] = {}
    index = -1
    for line in output.splitlines():
        if line.startswith("GPU "):
            index += 1
            limits[str(index)] = {}
            continue
        key, _, value = line.partition(":")
        for name, label in NVIDIA_LIMIT_LABELS.items():
            number = re.match(r"\s*(\d+(?:\.\d+)?)\s*C", value)
            if key.strip() == label and number and index >= 0:
                limits[str(index)][name] = float(number.group(1))
    _nvidia_limits_cache = limits
    return limits


def _package_counters(name: str, root: Path) -> tuple[int, int]:
    """The sum of one thermal_throttle counter over the CPU packages (one CPU per package) and how many packages."""
    total, seen = 0, set()
    for folder in sorted(root.glob("cpu[0-9]*")):
        package = read_value(folder / "topology" / "physical_package_id") or folder.name
        count = read_value(folder / "thermal_throttle" / name)
        if package in seen or count is None or not count.isdigit():
            continue
        seen.add(package)
        total += int(count)
    return total, len(seen)


def cpu_throttle_count(root: Path = Path("/sys/devices/system/cpu")) -> int | None:
    """
    Linux: how many times the CPU packages were throttled for heat since boot (thermal_throttle/package_throttle_count
    of one CPU per package), None when the kernel does not expose it. A count that grows = throttling now.
    """
    total, packages = _package_counters("package_throttle_count", root)
    return total if packages else None


def cpu_throttle_time_ms(root: Path = Path("/sys/devices/system/cpu")) -> float | None:
    """
    Linux: the milliseconds the CPU packages spent throttled for heat since boot, per package on average
    (thermal_throttle/package_throttle_total_time_ms), None when the kernel does not expose it. Its growth over an
    interval / the interval = the share of the time the hardware was throttling.
    """
    total, packages = _package_counters("package_throttle_total_time_ms", root)
    return total / packages if packages else None


async def mac_speed_limit() -> int | None:
    """macOS: the CPU speed limit in % set by the thermal management (100 = not throttled), None when unknown."""
    code, output = await run_quick(["pmset", "-g", "therm"])
    speed = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", output) if code == 0 else None
    return int(speed.group(1)) if speed else (100 if code == 0 and "No thermal warning" in output else None)


async def windows_zone_readings() -> list[dict]:
    """Windows: the ACPI thermal zones as {"chip", "kind", "sensors"} (often empty without administrator rights)."""
    program = shutil.which("powershell") or shutil.which("pwsh")
    if not program:
        return []
    code, output = await run_quick([program, "-NoProfile", "-NonInteractive", "-Command",
                                    "Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature "
                                    "| ForEach-Object { '{0} {1}' -f $_.InstanceName, $_.CurrentTemperature }"])
    sensors = []
    for row in (output if code == 0 else "").strip().splitlines():
        name, _, raw = row.rpartition(" ")
        if raw.isdigit():
            sensors.append((name.strip() or "ACPI thermal zone", round(int(raw) / 10 - 273.15, 1), None))
    return [{"chip": "ACPI thermal zones", "kind": "Other", "sensors": sensors}] if sensors else []
