"""
system_volume (computer audio output) and hardware_sensors (CPU / GPU / disk temperatures).

"Alza il volume" with no player open must change the system volume (media_control only drives the chat's player);
"temperatura della CPU e della GPU" must be answered by a tool running outside the run_shell sandbox (which hides
the GPU devices: nvidia-smi fails there).
"""

from __future__ import annotations

import asyncio
import re

import pytest

from engine.core.platform import sensors as platform_sensors
from engine.tools.desktop import hardware_sensors as sensors
from engine.tools.desktop import volume


def keyword_tools(text: str) -> set[str]:
    from engine.agents.tool_choice.tool_selector import KEYWORD_TOOLS
    return {name for pattern, names in KEYWORD_TOOLS if re.search(pattern, text.lower()) for name in names}


class FakeAudio:
    """wpctl / pactl stand-in: records the commands, answers like the real programs."""

    def __init__(self, level: float, muted: bool):
        self.level, self.muted, self.calls = level, muted, []

    async def __call__(self, args, timeout=10.0):
        self.calls.append(args)
        if args[:2] == ["wpctl", "get-volume"]:
            return 0, f"Volume: {self.level:.2f}{' [MUTED]' if self.muted else ''}\n"
        if args[:2] == ["wpctl", "set-volume"]:
            self.level = float(args[-1])
        elif args[:2] == ["wpctl", "set-mute"]:
            self.muted = args[-1] == "1"
        return 0, ""


@pytest.mark.parametrize("action,value,current,expected", [
    ("up", "", 56, (66, False)),
    ("up", "", 95, (100, False)),            # never above 100%
    ("down", "20", 10, (0, None)),
    ("set", "70", 20, (70, False)),
    ("set", "+15", 20, (35, False)),
    ("set", "0", 20, (0, None)),
    ("mute", "", 40, (None, True)),
    ("unmute", "", 40, (None, False)),
])
def test_volume_target(action, value, current, expected):
    assert volume.target(action, value, current) == expected


def test_volume_target_rejects_bad_value():
    with pytest.raises(ValueError):
        volume.target("set", "loud", 50)


def test_volume_up_unmutes_with_wpctl(monkeypatch):
    audio = FakeAudio(0.56, muted=True)
    monkeypatch.setattr(volume, "run_quick", audio)
    monkeypatch.setattr(volume, "backend", lambda: "wpctl")
    result = asyncio.run(volume.SystemVolumeTool().run({"action": "up"}, None))
    assert result.ok and "56% (muted) -> 66%" in result.output
    assert ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"] in audio.calls
    assert any(call[:4] == ["wpctl", "set-volume", "-l", "1.0"] for call in audio.calls)


def test_volume_status_changes_nothing(monkeypatch):
    audio = FakeAudio(0.30, muted=False)
    monkeypatch.setattr(volume, "run_quick", audio)
    monkeypatch.setattr(volume, "backend", lambda: "wpctl")
    result = asyncio.run(volume.SystemVolumeTool().run({"action": "status"}, None))
    assert result.output == "System volume: 30%"
    assert all(call[1] == "get-volume" for call in audio.calls)


def test_volume_reads_pactl(monkeypatch):
    async def fake(args, timeout=10.0):
        if args[1] == "get-sink-volume":
            return 0, "Volume: front-left: 26214 /  40% / -23.88 dB,   front-right: 26214 /  40% / -23.88 dB\n"
        return 0, "Mute: yes\n"
    monkeypatch.setattr(volume, "run_quick", fake)
    assert asyncio.run(volume.read_state("pactl")) == (40, True)


def test_volume_without_backend(monkeypatch):
    monkeypatch.setattr(volume, "backend", lambda: None)
    result = asyncio.run(volume.SystemVolumeTool().run({"action": "up"}, None))
    assert not result.ok and "no volume control program" in result.output


def test_media_control_without_player_points_to_system_volume():
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.player import MediaControlTool

    async def emit(event):
        pass

    context = ToolContext(conversation_id="c", model_name="m", services=None, emit=emit)
    result = asyncio.run(MediaControlTool().run({"action": "volume", "value": "+15"}, context))
    assert not result.ok and "system_volume" in result.output


def make_chip(root, index: int, name: str, temps: dict[str, tuple[str, int, int | None]]):
    folder = root / f"hwmon{index}"
    folder.mkdir()
    (folder / "name").write_text(name + "\n")
    for stem, (label, millidegrees, limit) in temps.items():
        (folder / f"{stem}_input").write_text(f"{millidegrees}\n")
        if label:
            (folder / f"{stem}_label").write_text(label + "\n")
        if limit is not None:
            (folder / f"{stem}_max").write_text(f"{limit}\n")


def test_hwmon_readings_summarise_cores(tmp_path):
    cores = {f"temp{n + 2}": (f"Core {n}", 80000 + n * 1000, 100000) for n in range(8)}
    make_chip(tmp_path, 0, "coretemp", {"temp1": ("Package id 0", 88000, 100000), **cores})
    make_chip(tmp_path, 1, "nvme", {"temp1": ("Composite", 45000, 81850), "temp2": ("Sensor 1", 45000, 65261850000)})
    chips = sensors.hwmon_readings(tmp_path)
    assert [chip["kind"] for chip in chips] == ["CPU", "Disk"]
    cpu = sensors.describe_chip(chips[0])
    assert "Package id 0 88 °C" in cpu and "8 cores: hottest Core 7 87 °C" in cpu and "[limit 100 °C]" in cpu
    assert "Core 3" not in cpu                          # cores summarised, not listed
    disk = sensors.describe_chip(chips[1])
    assert "[limit 82 °C]" in disk                      # the placeholder 65261850 °C limit is ignored
    assert "(HOT)" not in disk


def test_hot_marker(tmp_path):
    make_chip(tmp_path, 0, "amdgpu", {"temp1": ("edge", 97000, 100000)})
    line = sensors.describe_chip(sensors.hwmon_readings(tmp_path)[0])
    assert line.startswith("GPU (amdgpu)") and "edge 97 °C (HOT)" in line


def test_thermal_zone_fallback(tmp_path):
    zone = tmp_path / "thermal_zone0"
    zone.mkdir()
    (zone / "temp").write_text("51000\n")
    (zone / "type").write_text("x86_pkg_temp\n")
    assert sensors.thermal_zone_readings(tmp_path)[0]["sensors"] == [("x86_pkg_temp", 51.0, None)]


def test_nvidia_lines(monkeypatch):
    async def fake(args, timeout=10.0):
        return 0, "0, NVIDIA GeForce RTX 3070 Laptop GPU, 88, 97, 7165, 8192, 50.12, [N/A]\n"
    monkeypatch.setattr(sensors.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(platform_sensors, "run_quick", fake)
    lines = asyncio.run(sensors.nvidia_lines())
    assert lines == ["GPU 0 (NVIDIA GeForce RTX 3070 Laptop GPU): 88 °C (HOT), load 97%, memory 7165/8192 MiB, "
                     "power 50 W"]


def test_a_laptop_gpu_gives_its_power_limit_in_force(monkeypatch):
    """power.limit is [N/A] on laptop GPUs; enforced.power.limit carries the limit (the metrics said "unknown")."""
    async def fake(args, timeout=10.0):
        return 0, "0, NVIDIA GeForce RTX 3070 Laptop GPU, 56, 1, 81, 8192, 28.6, [N/A], 1290, 6001, 2100, [N/A], 86.02\n"
    monkeypatch.setattr(sensors.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(platform_sensors, "run_quick", fake)
    reading = asyncio.run(platform_sensors.nvidia_readings())[0]
    assert reading["power_limit"] == 86.02 and reading["clock_sm_max"] == 2100


def test_nvidia_without_driver(monkeypatch):
    async def fake(args, timeout=10.0):
        return 9, ""
    monkeypatch.setattr(sensors.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(platform_sensors, "run_quick", fake)
    assert "does not answer" in asyncio.run(sensors.nvidia_lines())[0]


@pytest.mark.parametrize("text,tool", [
    ("alza il volume", "system_volume"),
    ("abbassa un po' l'audio", "system_volume"),
    ("turn the volume down", "system_volume"),
    ("dimmi la temperatura della cpu e della gpu", "hardware_sensors"),
    ("il pc si sta surriscaldando?", "hardware_sensors"),
    ("how hot is my gpu temperature", "hardware_sensors"),
])
def test_keyword_routing(text, tool):
    assert tool in keyword_tools(text)


@pytest.mark.parametrize("text", ["che temperatura c'è a Roma?", "temperatura del mare a Rimini"])
def test_weather_is_not_hardware(text):
    assert "hardware_sensors" not in keyword_tools(text)


def test_tools_registered():
    from engine.tools.framework.registry import default_tools
    names = {tool.name for tool in default_tools()}
    assert {"system_volume", "hardware_sensors"} <= names
