"""
Electronics defects found in the review of 2026-10-29: VISA errors reported as a success, the LED series-resistor
rule cleared by a resistor on a supply net, a zero supply in the power budget, quantity 0 read as 1, the other .ino
tabs of a sketch not copied, banker's rounding of the enclosure screws, the ESP8266 flash size read with the ESP32
table.
"""

from __future__ import annotations

import asyncio
import struct
from types import SimpleNamespace

import pytest

from engine.domains.engineering.electronics import arduino, bench, firmware, instruments, pcb
from engine.domains.engineering.electronics.review import Circuit, Part, power_budget, review


class FakeInstrument:
    timeout = 0

    def query(self, command):
        if command == "MEAS:VOLT:DC?":
            raise TimeoutError("VI_ERROR_TMO")
        return "KEYSIGHT,34461A,0,1.0"

    def write(self, command):
        pass

    def close(self):
        pass


@pytest.fixture()
def visa(monkeypatch):
    monkeypatch.setattr(instruments, "_manager", lambda: SimpleNamespace(open_resource=lambda name: FakeInstrument()))


def test_visa_error_names_the_command_and_fails_the_tool(visa, monkeypatch):
    rows = instruments.exchange("USB0::1::INSTR", ["*IDN?", "MEAS:VOLT:DC?", "*RST"])
    assert rows[0]["answer"].startswith("KEYSIGHT")
    assert rows[1] == {"command": "MEAS:VOLT:DC?", "error": "TimeoutError: VI_ERROR_TMO"} and len(rows) == 2

    from engine.domains.engineering.electronics.tools import common, instrument

    monkeypatch.setattr(common, "_require", lambda context, names: "")
    monkeypatch.setattr(instrument, "_hardware_refusal", lambda arguments, context: "")
    tool = instrument.ElecInstrumentTool()
    failed = asyncio.run(tool.run_async({"action": "scpi", "resource": "USB0::1::INSTR",
                                         "commands": ["identify", "dc_voltage"]}, SimpleNamespace()))
    assert not failed.ok and "VI_ERROR_TMO" in failed.output
    passed = asyncio.run(tool.run_async({"action": "scpi", "resource": "USB0::1::INSTR", "commands": ["identify"]},
                                        SimpleNamespace()))
    assert passed.ok


def _circuit(*parts):
    circuit = Circuit("test")
    for ref, kind, pins in parts:
        circuit.parts[ref] = Part(ref, ref, kind, "", {p: (p, net) for p, net in pins.items()})
        for pin, net in pins.items():
            circuit.nets.setdefault(net, []).append((ref, pin, pin))
    return circuit


def test_led_resistor_on_a_supply_net_does_not_clear_the_led():
    bare = _circuit(("D1", "led", {"A": "+5V", "K": "GND"}), ("R9", "resistor", {"1": "+5V", "2": "SENSE"}))
    assert any(f["rule"] == "led_resistor" for f in review(bare)["findings"])
    series = _circuit(("D1", "led", {"A": "+5V", "K": "LED_K"}), ("R1", "resistor", {"1": "LED_K", "2": "GND"}))
    assert not any(f["rule"] == "led_resistor" for f in review(series)["findings"])


def test_power_budget_with_a_zero_supply():
    circuit = _circuit(("U1", "ic", {"VCC": "+3V3", "GND": "GND"}))
    rail = power_budget(circuit, {"U1": 20}, {"+3V3": 0})["rails"]["+3V3"]
    assert rail["ok"] is False and rail["margin_pct"] is None and "no current" in rail["warning"]


def test_quantity_zero_stays_zero(tmp_path):
    path = bench.path_for(tmp_path, "owner")
    bench.add_part(path, {"part": "LED", "value": "red", "quantity": 0})
    assert bench.load(path)["parts"][0]["quantity"] == 0
    report = bench.missing(bench.load(path), [{"part": "LED", "value": "red", "quantity": 0},
                                              {"part": "LED", "value": "blue"}])
    assert [r["need"] for r in report["available"]] == [0] and [r["need"] for r in report["missing"]] == [1]


def test_prepare_sketch_copies_the_other_tabs_only(tmp_path):
    loose = tmp_path / "main code.ino"
    loose.write_text("void setup(){}\nvoid loop(){ blink(); }\n")
    (tmp_path / "helpers.ino").write_text("void blink() {}\n")
    (tmp_path / "other_sketch.ino").write_text("void setup() {}\nvoid loop() {}\n")
    folder, copied = arduino.prepare_sketch(loose, tmp_path / "outputs")
    assert copied and (folder / "helpers.ino").is_file() and not (folder / "other_sketch.ino").exists()


@pytest.mark.parametrize("hole, screw", [(2.7, "M2.5"), (3.2, "M3"), (2.2, "M2"), (4.3, "M4"), (1.8, "M1.6")])
def test_enclosure_screw_sizes(hole, screw):
    assert pcb.enclosure_plan(50, 30, 12, holes=[(3, 3, hole)])["posts"][0]["for_screw"] == screw


def _esp_image(chip_id: int | None, size_code: int) -> bytes:
    header = bytes([0xE9, 1, 2, size_code << 4]) + struct.pack("<I", 0x40100000)
    if chip_id is None:                                       # ESP8266: the first segment follows the header
        return header + struct.pack("<II", 0x40100000, 0x1234) + bytes(16)
    return header + bytes([0xEE, 0, 0, 0]) + struct.pack("<H", chip_id) + bytes(18)


def test_esp_flash_size_per_chip(tmp_path):
    for name, blob, chip, size in (("esp32.bin", _esp_image(5, 2), "ESP32-C3", "4MB"),
                                   ("esp8266.bin", _esp_image(None, 4), "ESP8266 / unknown", "4MB"),
                                   ("nodemcu.bin", _esp_image(None, 2), "ESP8266 / unknown", "1MB")):
        path = tmp_path / name
        path.write_bytes(blob)
        result = firmware.read_bin(path)
        assert (result["chip"], result["flash_size"]) == (chip, size), name
