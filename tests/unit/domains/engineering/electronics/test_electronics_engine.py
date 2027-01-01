"""
engine/domains/engineering/electronics, unit level (no program, no board, no network): values and codes, circuit calculations (expected
values computed independently from the textbook formulas), board pin maps and sketch checks, arduino-cli output
parsing, SPICE netlists and raw files (ngspice binary / ASCII, LTspice UTF-16 float32), firmware files, logic
captures and decoders, schematic review, datasheet limits, PCB reports / fab check / enclosure, the bench, the
serial number parser and the SVG chart.
"""

from __future__ import annotations

import json
import math
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest

from engine.domains.engineering.electronics import ElectronicsError

# --------------------------------------------------------------------------- #
# Values and calculations
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text, expected", [("4k7", 4700), ("4.7k", 4700), ("100n", 100e-9), ("2.2uF", 2.2e-6),
                                            ("0R22", 0.22), ("1M5", 1.5e6), ("10 kΩ", 10_000), ("3,3V", 3.3),
                                            ("220R", 220), ("47", 47), (12, 12)])
def test_parse_value(text, expected):
    from engine.domains.engineering.electronics.values import parse_value

    assert parse_value(text) == pytest.approx(expected)


def test_bad_value_and_format():
    from engine.domains.engineering.electronics.values import format_value, parse_value

    with pytest.raises(ElectronicsError):
        parse_value("hello")
    assert format_value(4700, "Ω") == "4.7 kΩ" and format_value(1e-7, "F") == "100 nF"


def test_e_series():
    from engine.domains.engineering.electronics.values import E48, E96, nearest

    assert len(E96) == 96 and len(E48) == 48 and E48[1] == 105
    assert nearest(4600, "E12")["value"] == 4700
    assert nearest(151, "E24", "up")["value"] == 160 and nearest(151, "E24", "down")["value"] == 150
    assert nearest(10_050, "E96")["value"] == 10_000


def test_colour_bands_both_ways():
    from engine.domains.engineering.electronics.values import decode_bands, encode_bands

    decoded = decode_bands(["giallo", "viola", "rosso", "oro"])
    assert decoded["ohms"] == 4700 and decoded["tolerance_pct"] == 5.0
    five = decode_bands(["brown", "black", "black", "red", "brown"])
    assert five["ohms"] == 10_000 and five["tolerance_pct"] == 1.0
    assert encode_bands(4700)["bands"] == ["yellow", "violet", "red", "gold"]
    assert encode_bands(0.47)["bands"][2] == "silver"
    assert encode_bands(12_100, 5)["bands"] == ["brown", "red", "brown", "red", "brown"]
    with pytest.raises(ElectronicsError):
        decode_bands(["gold", "red", "red", "gold"])


def test_capacitor_and_smd_codes():
    from engine.domains.engineering.electronics.values import capacitor_code, smd_resistor_code

    assert capacitor_code("104K")["farads"] == pytest.approx(100e-9)
    coded = capacitor_code("2A473J")
    assert coded["farads"] == pytest.approx(47e-9) and coded["voltage_v"] == 100 and coded["tolerance"] == "±5 %"
    assert capacitor_code("4R7")["picofarads"] == 4.7
    assert smd_resistor_code("472")["ohms"] == 4700 and smd_resistor_code("4702")["ohms"] == 47_000
    assert smd_resistor_code("01C")["ohms"] == 10_000 and smd_resistor_code("R010")["ohms"] == pytest.approx(0.01)


def test_circuit_calculations():
    from engine.domains.engineering.electronics import calc

    led = calc.led_resistor({"supply": 5, "vf": 2.0, "current_ma": 20})
    assert led["resistor_exact_ohm"] == 150 and led["resistor_ohm"] == 150 and led["resistor_rating_w"] == 0.125
    led = calc.led_resistor({"supply": 12, "vf": 3.1, "current_ma": 15, "count": 3})
    assert led["resistor_exact_ohm"] == pytest.approx((12 - 9.3) / 0.015, rel=1e-3) and led["resistor_ohm"] == 180
    with pytest.raises(ElectronicsError):
        calc.led_resistor({"supply": 3, "vf": 3.2})
    ohm = calc.ohm({"voltage": 12, "resistance": "4k7"})
    assert ohm["current_a"] == pytest.approx(12 / 4700, rel=1e-3) and ohm["power_w"] == pytest.approx(144 / 4700, 1e-3)
    assert calc.divider({"vin": 5, "r1": "10k", "r2": "10k"})["vout_v"] == 2.5
    rc = calc.rc_filter({"r": "10k", "c": "100n"})
    assert rc["cutoff_hz"] == pytest.approx(1 / (2 * math.pi * 1e-3), rel=1e-3)
    assert calc.opamp({"kind": "non_inverting", "rf": "9k", "rin": "1k"})["gain"] == 10
    assert calc.opamp({"kind": "inverting", "rf": "10k", "rin": "1k", "gbw_hz": 1e6})["bandwidth_hz"] == \
        pytest.approx(1e6 / 11, rel=1e-3)
    regulator = calc.linear_regulator({"vin": 12, "vout": 5, "current": 0.5, "theta_ja": 50})
    assert regulator["dissipation_w"] == 3.5 and regulator["junction_c"] == 200 and "warning" in regulator
    assert calc.battery_life({"capacity_mah": 2000, "current_ma": 100})["hours"] == 16
    timer = calc.timer555({"r1": "1k", "r2": "10k", "c": "10u"})
    assert timer["frequency_hz"] == pytest.approx(1 / (math.log(2) * 21e3 * 10e-6), rel=1e-3)
    wire = calc.wire({"awg": 22, "length_m": 2, "current": 1, "voltage": 12})
    area = math.pi * (0.127 * 92 ** (14 / 39) / 2) ** 2
    assert wire["drop_v"] == pytest.approx(1.724e-8 / (area * 1e-6) * 4, rel=1e-3)
    assert calc.adc({"bits": 10, "vref": 5, "raw": 512})["voltage_v"] == 2.5
    assert calc.series_parallel({"component": "capacitor", "values": ["10u", "10u"]})["series"] == pytest.approx(5e-6)


# --------------------------------------------------------------------------- #
# Boards and sketches
# --------------------------------------------------------------------------- #

SKETCH = """#include <Wire.h>
#include <Servo.h>
#define LED 13 // the led
const int POT = A0;
const byte leds[] = {7, 8, 9};
Servo s;
void setup() {
  Serial.begin(115200);
  pinMode(LED, OUTPUT);
  for (int i = 0; i < 3; i++) pinMode(leds[i], OUTPUT);
  s.attach(9);
  attachInterrupt(digitalPinToInterrupt(4), isr, RISING);
  /* analogWrite(5, 1) is a comment */
}
void loop() {
  analogWrite(7, analogRead(POT) / 4);
  digitalWrite(A4, HIGH);
  analogRead(A7);
  int x = analogRead(2);
  Serial.println("analogWrite(3, 4)");
}
"""


def test_board_maps():
    from engine.domains.engineering.electronics import boards

    assert boards.get("nodemcu").resolve("D1") == 5 and boards.get("uno").resolve("A0") == 14
    assert boards.get("arduino:avr:uno").key == "uno" and boards.by_fqbn("esp32:esp32:esp32:Flash=4M").key == "esp32"
    esp32 = boards.get("esp32").to_dict()
    assert esp32["logic_voltage"] == 3.3 and 34 in esp32["input_only"] and 6 in esp32["avoid"]
    with pytest.raises(ElectronicsError):
        boards.get("toaster")


def test_sketch_check_on_uno():
    from engine.domains.engineering.electronics import boards, sketch_check

    result = sketch_check.check(SKETCH, boards.get("uno"))
    texts = " | ".join(f["text"] for f in result["findings"])
    assert "attachInterrupt on 4: not an interrupt pin" in texts
    assert "analogRead(2): no ADC on this pin" in texts
    assert "analogWrite(7): not a PWM pin" in texts
    assert "pin used by I2C (Wire)" in texts and "has no pin A7" in texts
    assert "analogWrite(5" not in texts and "analogWrite(3" not in texts        # comments and strings ignored
    assert result["serial"][0]["baud"] == "115200" and result["uses_i2c"] and result["errors"] >= 3
    assert set(result["pins"]) >= {"7", "8", "9", "13"}


def test_sketch_check_on_esp32_and_porting():
    from engine.domains.engineering.electronics import boards, sketch_check

    code = "#include <WiFi.h>\nvoid setup(){ pinMode(34, OUTPUT); analogRead(25); digitalWrite(7, HIGH); }"
    texts = " | ".join(f["text"] for f in sketch_check.check(code, boards.get("esp32"))["findings"])
    assert "GPIO 34 is input only" in texts and "ADC2 pin" in texts and "flash / USB" in texts
    ported = sketch_check.port(SKETCH, boards.get("uno"), boards.get("esp32"))
    mapping = {row["from"]: row["to"] for row in ported["pin_mapping"]}
    assert mapping[18] == 21                                  # I2C SDA follows the bus
    assert all(target not in (6, 7, 8, 9, 10, 11) for target in mapping.values() if target is not None)
    assert any("5.0 V to 3.3 V" in note for note in ported["notes"])
    assert any("ESP32Servo" in f["text"] for f in ported["target_findings"])


# --------------------------------------------------------------------------- #
# arduino-cli output
# --------------------------------------------------------------------------- #

def test_arduino_parsers_and_commands(tmp_path):
    from engine.domains.engineering.electronics import arduino

    listing = json.dumps({"detected_ports": [{"port": {"address": "/dev/ttyACM0", "protocol": "serial",
                                                        "properties": {"vid": "0x2341", "pid": "0x0043"}},
                                               "matching_boards": [{"name": "Arduino Uno", "fqbn": "arduino:avr:uno"}]}]})
    found = arduino.parse_board_list(listing)
    assert found[0]["port"] == "/dev/ttyACM0" and found[0]["boards"][0]["fqbn"] == "arduino:avr:uno"
    output = ("/tmp/x/blink/blink.ino:5:3: error: 'foo' was not declared in this scope\n"
              "/tmp/x/blink/blink.ino:9:1: warning: unused variable 'y'\n"
              "Sketch uses 924 bytes (2%) of program storage space. Maximum is 32256 bytes.\n"
              "Global variables use 1600 bytes (78%) of dynamic memory, leaving 448 bytes for local variables. "
              "Maximum is 2048 bytes.\nfatal error: DHT.h: No such file or directory\n")
    parsed = arduino.parse_compile(output)
    assert parsed["errors"][0] == {"file": "blink.ino", "line": 5, "level": "error",
                                   "text": "'foo' was not declared in this scope"}
    assert parsed["program_bytes"] == 924 and parsed["ram_pct"] == 78 and "ram_warning" in parsed
    assert parsed["missing_headers"] == ["DHT.h"]
    with pytest.raises(ElectronicsError):
        arduino.valid_port("/dev/ttyUSB0; rm -rf ~")
    with pytest.raises(ElectronicsError):
        arduino.install_command("arduino-cli", "lib", "x; reboot")
    assert arduino.install_command("arduino-cli", "core", "esp32:esp32@3.0.7",
                                   "https://espressif.github.io/arduino-esp32/package_esp32_index.json")[-2] == \
        "--additional-urls"


def test_prepare_sketch_copies_loose_ino(tmp_path):
    from engine.domains.engineering.electronics import arduino

    loose = tmp_path / "my code.ino"
    loose.write_text("void setup(){}\nvoid loop(){}\n")
    (tmp_path / "helper.h").write_text("#pragma once\n")
    outputs = tmp_path / "outputs"
    folder, copied = arduino.prepare_sketch(loose, outputs)
    assert copied and folder.parent == outputs and (folder / f"{folder.name}.ino").is_file()
    assert (folder / "helper.h").is_file() and loose.is_file()
    proper = tmp_path / "blink"
    proper.mkdir()
    (proper / "blink.ino").write_text("x")
    assert arduino.prepare_sketch(proper / "blink.ino", outputs) == (proper, False)


# --------------------------------------------------------------------------- #
# SPICE
# --------------------------------------------------------------------------- #

def test_netlist_checks():
    from engine.domains.engineering.electronics.spice import parse_netlist

    netlist = parse_netlist("RC\nV1 in 0 SIN(0 1 1k)\nR1 in out 1k\nC1 out 0 100n\n+ ic=0\nR9 lonely x 1k\n"
                            ".tran 1u 5m\n.end\n")
    assert netlist.analyses == [".tran 1u 5m"] and [e.name for e in netlist.elements] == ["V1", "R1", "C1", "R9"]
    assert netlist.elements[2].value == "100n ic=0"
    assert any("lonely" in p for p in netlist.problems)
    assert any("no ground" in p for p in parse_netlist("t\nR1 a b 1k\nR2 b a 1k\n").problems)


def _ngspice_binary(path: Path, t, v) -> Path:
    header = ("Title: rc\nDate: x\nPlotname: Transient Analysis\nFlags: real\nNo. Variables: 2\n"
              f"No. Points: {len(t)}\nVariables:\n\t0\ttime\ttime\n\t1\tv(out)\tvoltage\nBinary:\n").encode()
    path.write_bytes(header + np.column_stack([t, v]).astype("<f8").tobytes())
    return path


def test_raw_files(tmp_path):
    from engine.domains.engineering.electronics import spice

    t = np.linspace(0, 5e-3, 501)
    v = np.sin(2 * np.pi * 1000 * t)
    summary = spice.summarize(spice.read_raw(_ngspice_binary(tmp_path / "t.raw", t, v))[0])
    row = summary["vectors"]["v(out)"]
    assert row["frequency_hz"] == pytest.approx(1000, rel=1e-3) and row["max"] == pytest.approx(1.0)
    assert row["rms"] == pytest.approx(1 / math.sqrt(2), rel=2e-3)
    # AC, ASCII complex: first-order low-pass with fc = 1591.5 Hz
    f = np.logspace(1, 6, 201)
    h = 1 / (1 + 1j * f / 1591.5)
    lines = ["Title: rc", "Plotname: AC Analysis", "Flags: complex", "No. Variables: 2", "No. Points: 201",
             "Variables:", "\t0\tfrequency\tfrequency", "\t1\tv(out)\tvoltage", "Values:"]
    for i, (fi, hi) in enumerate(zip(f, h)):
        lines += [f" {i}\t{fi:.12e},0.0", f"\t{hi.real:.12e},{hi.imag:.12e}"]
    (tmp_path / "a.raw").write_text("\n".join(lines) + "\n")
    ac = spice.summarize(spice.read_raw(tmp_path / "a.raw")[0])["vectors"]["v(out)"]
    assert ac["upper_minus_3db_hz"] == pytest.approx(1591.5, rel=0.01) and ac["gain_db_at_start"] == pytest.approx(0, abs=0.01)
    # LTspice: UTF-16 header, float64 time + float32 values
    header = ("Title: * x\nPlotname: Transient Analysis\nFlags: real forward\nNo. Variables: 2\nNo. Points: 501\n"
              "Command: Linear Technology Corporation LTspice XVII\nVariables:\n\t0\ttime\ttime\n"
              "\t1\tV(out)\tvoltage\nBinary:\n").encode("utf-16-le")
    (tmp_path / "l.raw").write_bytes(header + b"".join(struct.pack("<df", a, b) for a, b in zip(t, v)))
    lt = spice.summarize(spice.read_raw(tmp_path / "l.raw")[0])["vectors"]["V(out)"]
    assert lt["frequency_hz"] == pytest.approx(1000, rel=1e-3)


def test_ltspice_asc(tmp_path):
    from engine.domains.engineering.electronics.spice import read_asc

    asc = ("Version 4\nSHEET 1 880 680\nWIRE 0 0 64 0\nFLAG 0 96 0\nSYMBOL res 48 0 R0\nSYMATTR InstName R1\n"
           "SYMATTR Value 10k\nSYMBOL cap 96 32 R0\nSYMATTR InstName C1\nSYMATTR Value 100n\n"
           "TEXT 0 120 Left 2 !.tran 10m\n")
    (tmp_path / "rc.asc").write_bytes(asc.encode("utf-16-le"))
    result = read_asc(tmp_path / "rc.asc")
    assert [c["name"] for c in result["components"]] == ["R1", "C1"] and result["analyses"] == [".tran 10m"]
    assert result["has_ground"]


# --------------------------------------------------------------------------- #
# Firmware and captures
# --------------------------------------------------------------------------- #

def _hex_record(address: int, kind: int, data: bytes) -> str:
    body = bytes([len(data), address >> 8, address & 0xFF, kind]) + data
    return ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()


def test_intel_hex(tmp_path):
    from engine.domains.engineering.electronics.firmware import inspect

    lines = [_hex_record(0, 0, bytes(range(16))), _hex_record(16, 0, bytes(8)), _hex_record(0, 1, b"")]
    (tmp_path / "a.hex").write_text("\n".join(lines) + "\n")
    result = inspect(tmp_path / "a.hex")
    assert result["valid"] and result["data_bytes"] == 24 and result["address_range"] == ["0x0", "0x17"]
    broken = lines[0][:-2] + "00"
    (tmp_path / "b.hex").write_text(broken + "\n")
    bad = inspect(tmp_path / "b.hex")
    assert not bad["valid"] and any("checksum" in p for p in bad["problems"]) and any("end-of-file" in p for p in
                                                                                    bad["problems"])


def test_uf2_and_elf(tmp_path):
    from engine.domains.engineering.electronics.firmware import inspect

    blocks = b""
    for number in range(2):
        head = struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, 0x10000000 + 256 * number, 256, number, 2,
                           0xE48BFF56)
        blocks += head + bytes(476) + struct.pack("<I", 0x0AB16F30)
    (tmp_path / "fw.uf2").write_bytes(blocks)
    uf2 = inspect(tmp_path / "fw.uf2")
    assert uf2["valid"] and uf2["families"] == {"RP2040": 2} and uf2["payload_bytes"] == 512

    names = b"\0.text\0.bss\0.shstrtab\0"
    text = bytes(100)
    ident = b"\x7fELF" + bytes([1, 1, 1]) + bytes(9)
    shoff = 52 + len(text) + len(names)
    header = ident + struct.pack("<HHIIIIIHHHHHH", 2, 83, 1, 0, 0, shoff, 0, 52, 0, 0, 40, 4, 3)
    sections = struct.pack("<10I", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sections += struct.pack("<10I", 1, 1, 6, 0, 52, len(text), 0, 0, 2, 0)
    sections += struct.pack("<10I", 7, 8, 3, 0x800100, 0, 20, 0, 0, 1, 0)
    sections += struct.pack("<10I", 12, 3, 0, 0, 52 + len(text), len(names), 0, 0, 1, 0)
    (tmp_path / "fw.elf").write_bytes(header + text + names + sections)
    elf = inspect(tmp_path / "fw.elf")
    assert elf["machine"] == "AVR" and elf["flash_estimate_bytes"] == 100 and elf["ram_static_bytes"] == 20


def _uart_vcd(text: str, baud: int = 9600) -> str:
    bit_ns = round(1e9 / baud)
    t, level, changes = 0, 1, ["#0", "1!"]
    t = bit_ns * 5
    for char in text.encode():
        bits = [0] + [(char >> i) & 1 for i in range(8)] + [1]
        for bit in bits:
            if bit != level:
                changes += [f"#{t}", f"{bit}!"]
                level = bit
            t += bit_ns
    changes += [f"#{t + bit_ns * 5}", "1!"]
    return "$timescale 1ns $end\n$scope module top $end\n$var wire 1 ! rx $end\n$upscope $end\n" \
           "$enddefinitions $end\n" + "\n".join(changes) + "\n"


def test_uart_decoding_with_measured_baud(tmp_path):
    from engine.domains.engineering.electronics import logic

    (tmp_path / "u.vcd").write_text(_uart_vcd("Hi!\n"))
    capture = logic.read_capture(tmp_path / "u.vcd")
    decoded = logic.decode_uart(capture, "rx")
    assert decoded["baud"] == 9600 and decoded["text"] == "Hi!\n" and decoded["framing_errors"] == 0


def _i2c_sr(path: Path, address: int, data: list[int]) -> Path:
    samples: list[tuple[int, int]] = [(1, 1)] * 4 + [(0, 1)] * 2          # (sda, scl): START
    for byte in [(address << 1)] + data:
        for i in range(8):
            bit = (byte >> (7 - i)) & 1
            samples += [(bit, 0), (bit, 1), (bit, 1), (bit, 0)]
        samples += [(0, 0), (0, 1), (0, 1), (0, 0)]                     # ACK
    samples += [(0, 0), (0, 1), (1, 1), (1, 1)]                         # STOP
    data_bytes = bytes(sda | (scl << 1) for sda, scl in samples)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("metadata", "[global]\nsigrok version=0.5.2\n[device 1]\ncapturefile=logic-1\n"
                                     "total probes=2\nsamplerate=100 kHz\nprobe1=SDA\nprobe2=SCL\nunitsize=1\n")
        archive.writestr("logic-1-1", data_bytes)
    return path


def test_i2c_from_sigrok_session(tmp_path):
    from engine.domains.engineering.electronics import logic

    capture = logic.read_capture(_i2c_sr(tmp_path / "i2c.sr", 0x3C, [0x00, 0xAF]))
    decoded = logic.decode_i2c(capture, "SDA", "SCL")
    first = decoded["transactions"][0]
    assert first["address"] == "0x3c" and first["read"] is False and first["bytes"] == ["0x00", "0xaf"]
    assert decoded["not_acknowledged"] == []


def test_spi_mode0():
    from engine.domains.engineering.electronics import logic

    clock, mosi, t = [(0.0, 0)], [(0.0, 0)], 1.0
    for byte in (0xA5, 0x3C):
        for i in range(8):
            bit = (byte >> (7 - i)) & 1
            if mosi[-1][1] != bit:
                mosi.append((t, bit))
            clock += [(t + 0.25, 1), (t + 0.75, 0)]
            t += 1
    capture = {"channels": {"SCK": clock, "MOSI": mosi}, "duration_s": t, "samplerate": 4}
    assert logic.decode_spi(capture, "SCK", "MOSI")["bytes"]["MOSI"] == ["0xa5", "0x3c"]


# --------------------------------------------------------------------------- #
# Review, datasheet, PCB, bench, serial numbers, charts
# --------------------------------------------------------------------------- #

def test_review_flags_led_without_resistor(tmp_path):
    from engine.domains.engineering.electronics import review
    from tests.support.samples import cad_samples

    good = review.review(review.from_kicad(cad_samples.write(tmp_path / "ok.kicad_sch", cad_samples.blink_schematic())))
    assert good["findings"] == [] and good["kinds"]["led"] == ["D1"]
    no_resistor = cad_samples.blink_schematic().replace('(lib_id "Device:R")', '(lib_id "Device:Jumper")') \
        .replace('"Reference" "R1"', '"Reference" "JP1"')
    flagged = review.review(review.from_kicad(cad_samples.write(tmp_path / "bad.kicad_sch", no_resistor)))
    assert any(f["rule"] == "led_resistor" and f["level"] == "error" for f in flagged["findings"])


def test_review_rules_on_a_built_circuit():
    from engine.domains.engineering.electronics.review import Circuit, Part, review

    circuit = Circuit("test")

    def part(ref, value, kind, pins):
        circuit.parts[ref] = Part(ref, value, kind, value, {p: (name, net) for p, (name, net) in pins.items()})
        for pin, (name, net) in pins.items():
            circuit.nets.setdefault(net, []).append((ref, pin, name))

    part("U1", "ESP32-WROOM-32", "mcu", {"1": ("3V3", "+3V3"), "2": ("GND", "GND"), "3": ("IO21", "SDA"),
                                          "4": ("IO22", "SCL"), "5": ("IO5", "+5V"), "6": ("IO4", "RELAY")})
    part("K1", "Relay 5V", "inductive", {"1": ("coil+", "RELAY"), "2": ("coil-", "GND")})
    part("J1", "Barrel jack", "connector", {"1": ("+", "+3V3"), "2": ("-", "GND")})
    part("U2", "BME280", "ic", {"1": ("SDA", "SDA"), "2": ("SCL", "SCL"), "3": ("VCC", "+3V3"), "4": ("GND", "GND")})
    part("X1", "230V AC input", "connector", {"1": ("L", "AC_L"), "2": ("N", "AC_N")})
    result = review(circuit, loads_ma={"U1": 240, "U2": 1}, supplies_ma={"+3V3": 250})
    rules = {f["rule"] for f in result["findings"]}
    assert {"decoupling", "i2c_pullups", "flyback", "pin_drives_load", "five_volt_into_3v3", "mains",
            "reverse_polarity"} <= rules
    assert result["findings"][0]["level"] == "danger"
    rail = result["power_budget"]["rails"]["+3V3"]
    assert rail["total_ma"] == 241 and rail["ok"] is False


def test_datasheet_limits_and_check():
    from engine.domains.engineering.electronics.datasheet import check, limits

    lines = ["Supply voltage VCC -0.3 to 6.0 V", "Voltage on any pin except RESET -0.5V to VCC+0.5V",
             "DC Current per I/O Pin 40.0 mA", "Junction temperature 150 °C"]
    found = limits(lines)
    kinds = {item["kind"]: item for item in found}
    assert kinds["supply_voltage"]["max"] == 6.0 and kinds["pin_current"]["max"] == pytest.approx(0.04)
    assert kinds["pin_voltage"]["above_supply"] == 0.5 and kinds["junction_temperature"]["max"] == 150
    checked = {row["kind"]: row for row in check(found, {"supply_voltage": 5, "pin_voltage": 5.8, "pin_current": 0.045})}
    assert checked["supply_voltage"]["status"] == "ok"
    assert checked["pin_voltage"]["status"].startswith("EXCEEDS") and checked["pin_voltage"]["absolute_max"] == 5.5
    assert checked["pin_current"]["status"].startswith("EXCEEDS")


def test_pcb_report_fab_check_and_enclosure(tmp_path):
    from engine.formats.cad import kicad
    from engine.domains.engineering.electronics import pcb
    from tests.support.samples import cad_samples

    report = {"source": "x.kicad_pcb", "violations": [{"type": "clearance", "severity": "error", "description": "d",
                                                       "items": [{"description": "Track"}]}],
              "unconnected_items": [{}]}
    parsed = pcb.parse_report(json.dumps(report))
    assert parsed["by_severity"] == {"error": 1} and parsed["unconnected_items"] == 1 and not parsed["clean"]
    board = kicad.read_board(kicad.load(cad_samples.write(tmp_path / "b.kicad_pcb", cad_samples.board())))
    checked = pcb.fab_check(board)
    assert checked["measured"]["min_track_mm"] == 0.25 and checked["measured"]["board_mm"] == [50.0, 30.0]
    assert checked["ok"] and checked["measured"]["min_annular_ring_mm"] == pytest.approx(0.15)
    strict = pcb.fab_check(board, {"min_track_mm": 0.3})
    assert not strict["ok"] and "track narrower" in strict["problems"][0]
    plan = pcb.enclosure_plan(50, 30, 12, holes=[(3.5, 3.5, 3.2)])
    assert plan["outer_mm"][:2] == [56.0, 36.0] and plan["posts"][0]["x"] == 6.5
    model = pcb.enclosure_model(plan)
    assert {p.name for p in model.parts} >= {"floor", "wall_front", "post_1", "lid"}


def test_bench_inventory_and_projects(tmp_path):
    from engine.domains.engineering.electronics import bench

    path = bench.path_for(tmp_path, "lan user")
    assert path.name == "bench_lan_user.json"
    bench.add_part(path, {"part": "resistor", "value": "4k7", "quantity": 10})
    bench.add_part(path, {"part": "resistor", "value": "4.7k", "quantity": 5})
    assert bench.load(path)["parts"][0]["quantity"] == 15
    used = bench.use_part(path, "Resistor", "4700", 20)
    assert used["remaining"] == 0 and "warning" in used
    report = bench.missing(bench.load(path), [{"part": "resistor", "value": "4k7", "quantity": 2},
                                              {"part": "LED", "value": "red", "quantity": 1}])
    assert not report["complete"] and {r["part"] for r in report["missing"]} == {"resistor", "LED"}
    bench.new_project(path, {"name": "Weather station", "board": "esp32"})
    source = tmp_path / "station.ino"
    source.write_text("v1")
    entry = bench.add_entry(path, "weather station", {"kind": "version"}, tmp_path, None, source)
    source.write_text("v2")
    assert Path(entry["copy"]).read_text() == "v1" and entry["version"] == 1
    bench.add_entry(path, "Weather station", {"kind": "measurement", "value": 4.98, "unit": "V"}, tmp_path, None)
    shown = bench.show_project(bench.load(path), "Weather station")
    assert shown["measurements"] == 1 and shown["total_entries"] == 2
    assert bench.remove_part(path, "resistor", "4k7") and bench.load(path)["parts"] == []


def test_serial_numbers_and_chart():
    from engine.domains.engineering.electronics import plot, serial_port

    found = serial_port.numbers("temp: 21.5 hum: 40\ntemp: 22.0 hum: 41\nboot\n")
    assert found["series"]["temp"] == [21.5, 22.0] and found["stats"]["hum"]["max"] == 41
    svg = plot.line_chart([1, 10, 100], [("gain <dB>", [0, -3, -20])], title="Bode & co", x_label="Hz",
                          y_label="dB", log_x=True)
    assert svg.startswith("<svg") and "gain &lt;dB&gt;" in svg and "Bode &amp; co" in svg
