"""engine/core/platform/sensors.py: hardware readings parsed from sysfs and the vendors' tools (all faked here)."""

from __future__ import annotations

import asyncio

import pytest

from engine.core.platform import sensors


@pytest.fixture
def answers(monkeypatch):
    """The answers run_quick gives, in order; the commands asked are kept."""
    state = {"answers": [], "asked": []}

    async def quick(command, timeout=None):
        state["asked"].append(command)
        return state["answers"].pop(0) if state["answers"] else (1, "")

    monkeypatch.setattr(sensors, "run_quick", quick)
    monkeypatch.setattr(sensors.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(sensors, "_nvidia_limits_cache", None)
    return state


def _write(folder, **files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text)


def test_hwmon_temperatures_with_kinds_limits_and_alarms(tmp_path):
    _write(tmp_path / "hwmon0", name="coretemp", temp1_input="45000", temp1_label="Package id 0",
           temp1_max="100000", temp1_crit="65261000", temp1_crit_alarm="0", temp2_input="bad")
    _write(tmp_path / "hwmon1", name="nvme", temp1_input="38000", temp1_crit="84000")
    _write(tmp_path / "hwmon2", name="amdgpu", temp1_input="51000")
    _write(tmp_path / "hwmon3", name="acpitz", temp1_input="27000", temp1_crit_alarm="1")
    found = sensors.hwmon_sensors(tmp_path)
    assert [(s["chip"], s["kind"], s["label"], s["value"]) for s in found] == [
        ("coretemp", "CPU", "Package id 0", 45.0), ("nvme", "Disk", "temp1", 38.0), ("amdgpu", "GPU", "temp1", 51.0),
        ("acpitz", "Other", "temp1", 27.0)]
    assert found[0]["max"] == 100.0 and found[0]["crit"] is None and found[0]["alarm"] is False
    assert found[3]["alarm"] is True and found[2]["alarm"] is None
    chips = sensors.hwmon_readings(tmp_path)
    assert chips[0] == {"chip": "coretemp", "kind": "CPU", "sensors": [("Package id 0", 45.0, 100.0)]}
    assert chips[1]["sensors"] == [("temp1", 38.0, 84.0)]


def test_thermal_zones_are_the_fallback(tmp_path):
    assert sensors.thermal_zone_readings(tmp_path) == []
    _write(tmp_path / "thermal_zone0", temp="42000", type="x86_pkg_temp")
    _write(tmp_path / "thermal_zone1", temp="999999999")
    assert sensors.thermal_zone_readings(tmp_path) == [
        {"chip": "thermal zones", "kind": "Other", "sensors": [("x86_pkg_temp", 42.0, None)]}]


def test_nvidia_readings_with_and_without_the_clock_fields(answers, monkeypatch):
    row = "0, RTX 3070 Laptop, 61, 35, 1200, 8192, 42.5, [N/A]"
    answers["answers"] = [(0, row + ", 1410, 7000, 2100, [N/A], 80\nshort, row\n")]
    reading = asyncio.run(sensors.nvidia_readings())[0]
    assert reading["temp"] == 61.0 and reading["fan"] is None and reading["clock_sm"] == 1410.0
    assert reading["power_limit"] == 80.0                    # the enforced limit when power.limit is [N/A]
    answers["answers"] = [(6, ""), (0, row)]                 # the clock fields refused: asked again without them
    reading = asyncio.run(sensors.nvidia_readings())[0]
    assert reading["clock_sm"] is None and reading["power_limit"] is None
    assert "clocks.sm" not in answers["asked"][-1][1]
    answers["answers"] = [(6, ""), (6, "")]
    assert asyncio.run(sensors.nvidia_readings()) is None
    monkeypatch.setattr(sensors.shutil, "which", lambda name: None)
    assert asyncio.run(sensors.nvidia_readings()) is None


def test_nvidia_thermal_slowdown_tries_the_old_field_names(answers, monkeypatch):
    answers["answers"] = [(2, ""), (0, "0, Active, Not Active\n1, Not Active, Active\nbad\n")]
    assert asyncio.run(sensors.nvidia_thermal_slowdown()) == {"0": (True, False), "1": (False, True)}
    assert "clocks_throttle_reasons" in answers["asked"][1][1]
    answers["answers"] = [(2, ""), (2, "")]
    assert asyncio.run(sensors.nvidia_thermal_slowdown()) == {}
    monkeypatch.setattr(sensors.shutil, "which", lambda name: None)
    assert asyncio.run(sensors.nvidia_thermal_slowdown()) == {}


def test_nvidia_limits_are_read_once(answers):
    text = ("GPU 00000000:01:00.0\n    Temperature\n        GPU Current Temp : 50 C\n"
            "        GPU Shutdown Temp : 105 C\n        GPU Slowdown Temp : 102 C\n"
            "        GPU Target Temperature : 87 C\n        GPU Max Operating Temp : N/A\n")
    answers["answers"] = [(0, text)]
    expected = {"0": {"shutdown": 105.0, "slowdown": 102.0, "target": 87.0}}
    assert asyncio.run(sensors.nvidia_limits()) == expected
    assert asyncio.run(sensors.nvidia_limits()) == expected and len(answers["asked"]) == 1


def test_nvidia_limits_unknown_on_a_failure(answers, monkeypatch):
    answers["answers"] = [(9, "")]
    assert asyncio.run(sensors.nvidia_limits()) == {}
    monkeypatch.setattr(sensors.shutil, "which", lambda name: None)
    assert asyncio.run(sensors.nvidia_limits()) == {}


def test_cpu_throttling_counted_once_per_package(tmp_path):
    assert sensors.cpu_throttle_count(tmp_path) is None and sensors.cpu_throttle_time_ms(tmp_path) is None
    for cpu, package, count, time_ms in (("cpu0", "0", "4", "100"), ("cpu1", "0", "4", "100"),
                                          ("cpu2", "1", "6", "300"), ("cpu3", "2", "n/a", "x")):
        _write(tmp_path / cpu / "topology", physical_package_id=package)
        _write(tmp_path / cpu / "thermal_throttle", package_throttle_count=count,
               package_throttle_total_time_ms=time_ms)
    assert sensors.cpu_throttle_count(tmp_path) == 10
    assert sensors.cpu_throttle_time_ms(tmp_path) == 200.0


def test_the_macos_speed_limit(answers):
    answers["answers"] = [(0, "CPU_Speed_Limit \t= 72"), (0, "Note: No thermal warning level has been recorded"),
                          (1, "")]
    assert [asyncio.run(sensors.mac_speed_limit()) for _ in range(3)] == [72, 100, None]


def test_the_windows_thermal_zones(answers, monkeypatch):
    answers["answers"] = [(0, "ACPI\\ThermalZone\\TZ00_0 3032\nbroken line\n"), (1, "")]
    assert asyncio.run(sensors.windows_zone_readings()) == [
        {"chip": "ACPI thermal zones", "kind": "Other", "sensors": [("ACPI\\ThermalZone\\TZ00_0", 30.1, None)]}]
    assert asyncio.run(sensors.windows_zone_readings()) == []
    monkeypatch.setattr(sensors.shutil, "which", lambda name: None)
    assert asyncio.run(sensors.windows_zone_readings()) == []
