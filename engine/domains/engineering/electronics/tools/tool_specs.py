"""
Operation catalogues and shared schema pieces of the electronics tools (engine/domains/engineering/electronics/tools),
read by the strict argument check and by find_tools (engine/tools/framework/operations.py).

  elx_compute       nested: operation_key "action", the arguments in `inputs` (calc.ACTIONS + the value actions of
                    compute.py). Every value accepts a number or a component string ("4k7", "100n", "2.2uF":
                    values.parse_value). Not closed: the formulas ignore other keys, and compute.py also merges
                    first-level keys into the inputs.
  the other tools   flat: their arguments are first-level properties; each action's spec names the ones it requires.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec

SERIES = ["E6", "E12", "E24", "E48", "E96"]


def _value(description: str, default: float | None = None) -> dict:
    """A number, or a component string parsed by values.parse_value ("4k7", "100n", "3,3V")."""
    spec = {"type": ["number", "string"], "description": description}
    if default is not None:
        spec["default"] = default
    return spec


def _series(default: str) -> dict:
    return {"type": "string", "enum": [*SERIES, ""], "default": default,
            "description": f"Standard value series the result is rounded to (case-insensitive; '' = {default})"}


def _integer(description: str, default: int | None = None) -> dict:
    spec = {"type": ["integer", "string"], "description": description}
    if default is not None:
        spec["default"] = default
    return spec


def _args(properties: dict, required: tuple[str, ...] = ()) -> dict:
    return obj(properties, required)


# --------------------------------------------------------------------------- #
# elx_compute (nested in `inputs`)
# --------------------------------------------------------------------------- #

COMPUTE_SPECS: dict[str, OperationSpec] = {
    "ohm": OperationSpec("Ohm's law: any two of voltage, current, resistance, power -> the other two", _args({
        "voltage": _value("Voltage (V)"), "current": _value("Current (A)"),
        "resistance": _value("Resistance (ohm)"), "power": _value("Power (W)")})),
    "divider": OperationSpec(
        "Voltage divider: vin, r1 (top), r2 (bottom) -> vout; or vin, vout (+ r2 or total_resistance) -> standard "
        "resistors", _args({
            "vin": _value("Input voltage (V)"), "r1": _value("Top resistor (ohm)"),
            "r2": _value("Bottom resistor (ohm)"), "vout": _value("Wanted output voltage (V), below vin"),
            "load_resistance": _value("Load across r2 (ohm), optional"),
            "total_resistance": _value("Total r1 + r2 when choosing resistors (ohm)", 10_000.0),
            "series": _series("E24")}, ("vin",))),
    "led_resistor": OperationSpec("LED series resistor (next standard value up), its power and rating", _args({
        "supply": _value("Supply voltage (V)"), "vf": _value("LED forward voltage (V)", 2.0),
        "current_ma": _value("LED current (mA)", 10.0), "count": _integer("LEDs in series", 1),
        "series": _series("E24")}, ("supply",))),
    "rc_filter": OperationSpec("First-order RC: r + c -> cutoff; or cutoff_hz + r or c -> the other (standard value)",
                               _args({"r": _value("Resistance (ohm)"), "c": _value("Capacitance (F)"),
                                      "cutoff_hz": _value("Cutoff frequency (Hz)"), "series": _series("E12")})),
    "rc_time": OperationSpec("RC charge / discharge time to a percentage", _args({
        "r": _value("Resistance (ohm)"), "c": _value("Capacitance (F)"),
        "percent": _value("Charge level (%), below 100", 63.2)}, ("r", "c"))),
    "lc_resonance": OperationSpec("LC resonance frequency, characteristic impedance; Q and bandwidth with r", _args({
        "l": _value("Inductance (H)"), "c": _value("Capacitance (F)"),
        "r": _value("Series resistance (ohm), optional")}, ("l", "c"))),
    "timer555": OperationSpec("555 astable: frequency, duty cycle, high / low times (datasheet formulas)", _args({
        "r1": _value("R1 (ohm)"), "r2": _value("R2 (ohm)"), "c": _value("Timing capacitor (F)")}, ("r1", "r2", "c"))),
    "opamp": OperationSpec("Op-amp stage gain (and bandwidth from gbw_hz, output from vin)", _args({
        "kind": {"type": "string", "enum": ["inverting", "non_inverting", "differential", "follower", ""],
                 "default": "non_inverting", "description": "Amplifier configuration ('' = non_inverting)"},
        "rf": _value("Feedback resistor (ohm); needed except for follower"),
        "rin": _value("Input resistor (ohm); needed except for follower"),
        "gbw_hz": _value("Gain-bandwidth product (Hz), optional"),
        "vin": _value("Input voltage (V, may be negative), optional"),
        "supply": _value("Supply rail (V) to flag clipping, optional")})),
    "linear_regulator": OperationSpec("Linear regulator dissipation, efficiency, junction temperature", _args({
        "vin": _value("Input voltage (V)"), "vout": _value("Output voltage (V)"),
        "current": _value("Load current (A)"), "dropout": _value("Dropout voltage (V)", 0.0),
        "quiescent": _value("Quiescent current (A)", 0.0),
        "theta_ja": _value("Junction-to-ambient thermal resistance (degC/W), optional"),
        "ambient_c": _value("Ambient temperature (degC)", 25.0)}, ("vin", "vout", "current"))),
    "buck": OperationSpec("Ideal buck converter: duty cycle, input current; inductor and peak current with "
                          "frequency_hz", _args({
                              "vin": _value("Input voltage (V)"), "vout": _value("Output voltage (V), below vin"),
                              "current": _value("Load current (A)"), "efficiency": _value("Efficiency (%)", 90.0),
                              "frequency_hz": _value("Switching frequency (Hz), optional"),
                              "ripple_pct": _value("Inductor ripple (% of the load current)", 30.0)},
                             ("vin", "vout", "current"))),
    "battery_life": OperationSpec("Battery life from capacity and an active / sleep current profile", _args({
        "capacity_mah": _value("Capacity (mAh)"), "current_ma": _value("Active current (mA)"),
        "sleep_ma": _value("Sleep current (mA)", 0.0), "active_pct": _value("Time active (%)", 100.0),
        "usable_pct": _value("Usable share of the capacity (%)", 80.0)}, ("capacity_mah", "current_ma"))),
    "lipo": OperationSpec("LiPo / Li-ion pack voltages per state, energy, 1C charge current, safety rules", _args({
        "cells": _integer("Cells in series", 1), "capacity_mah": _value("Capacity (mAh), optional")})),
    "solar": OperationSpec("Solar energy balance and battery size for N days of autonomy", _args({
        "panel_w": _value("Panel power (W)"), "sun_hours": _value("Peak-sun hours per day"),
        "load_wh_day": _value("Daily load (Wh)"), "efficiency": _value("System efficiency (%)", 75.0),
        "autonomy_days": _value("Days of autonomy", 2.0), "battery_v": _value("Battery voltage (V)", 12.0),
        "depth_of_discharge": _value("Usable depth of discharge (%)", 80.0)},
        ("panel_w", "sun_hours", "load_wh_day"))),
    "zener": OperationSpec("Zener shunt regulator: series resistor (standard value down) and powers", _args({
        "vin": _value("Input voltage (V)"), "vz": _value("Zener voltage (V)"),
        "load_ma": _value("Load current (mA)", 0.0), "iz_ma": _value("Zener current (mA)", 5.0)}, ("vin", "vz"))),
    "transistor_switch": OperationSpec("NPN switch base resistor, or MOSFET gate notes", _args({
        "kind": {"type": "string", "default": "npn",
                 "description": "Switch type: npn or mosfet (any value other than mosfet is computed as npn)"},
        "load_current": _value("Load current (A)"), "drive_voltage": _value("Drive (pin) voltage (V)"),
        "hfe": _value("NPN current gain", 100.0), "vbe": _value("NPN base-emitter voltage (V)", 0.7),
        "overdrive": _value("NPN base overdrive factor", 5.0),
        "vgs_th": _value("MOSFET gate threshold (V), optional"),
        "rds_on": _value("MOSFET on-resistance (ohm), optional")}, ("load_current", "drive_voltage"))),
    "adc": OperationSpec("ADC resolution; raw reading <-> voltage", _args({
        "bits": _integer("ADC resolution (bits)", 10), "vref": _value("Reference voltage (V)", 5.0),
        "raw": {"type": ["number", "string"], "description": "Raw reading to convert (0 .. 2^bits - 1), optional"},
        "voltage": _value("Voltage to convert to a raw reading (V), optional")})),
    "series_parallel": OperationSpec("Series and parallel totals of resistors, capacitors or inductors", _args({
        "component": {"type": "string", "default": "resistor",
                      "description": "resistor, capacitor (swaps the series / parallel rules) or inductor; any "
                                     "other value is computed with the resistor rules and no unit"},
        "values": {"type": "array", "minItems": 2, "items": {"type": ["number", "string"]},
                   "description": "At least two positive values (ohm / F / H; '4k7' style accepted)"}},
        ("values",))),
    "wire": OperationSpec("Copper wire: AWG <-> section, resistance, drop and loss over a length; or the smallest "
                          "AWG / metric section for max_drop_pct", _args({
                              "awg": _integer("Wire gauge (AWG)"), "section_mm2": _value("Section (mm2)"),
                              "length_m": _value("One-way length (m); the drop counts there and back"),
                              "current": _value("Current (A)"), "voltage": _value("Supply voltage (V)"),
                              "max_drop_pct": _value("Maximum drop (%): needs length_m, current, voltage"),
                              "temperature_c": _value("Copper temperature (degC)", 20.0)})),
    "value": OperationSpec("Parse a component value ('4k7', '100n', '2.2uF') to a number and a readable form",
                           _args({"text": {"type": ["string", "number"], "description": "The value to read "
                                           "(or give it as value)"},
                                  "value": {"type": ["string", "number"], "description": "Same as text"},
                                  "unit": {"type": "string", "description": "Unit for the readable form (V, A, F...)"}})),
    "nearest": OperationSpec("Nearest standard value of an E series (or the next up / down)", _args({
        "value": _value("The wanted value"), "series": _series("E24"),
        "mode": {"type": "string", "default": "nearest",
                 "description": "nearest, up (next value up) or down (next value down); any other value: "
                                "nearest"}}, ("value",))),
    "color_code": OperationSpec("Resistor colour bands: decode bands, or encode ohms into 4 / 5 bands", _args({
        "bands": {"type": ["array", "string"], "items": {"type": "string"},
                  "description": "Colours to decode (3-6 bands, list or 'brown black red gold')"},
        "ohms": _value("Resistance to encode (ohm); value is accepted too"),
        "value": _value("Same as ohms"),
        "band_count": {"type": "integer", "default": 4,
                       "description": "Bands when encoding: 4 or 5 (0 = 4; other counts are refused)"},
        "tolerance_pct": _value("Tolerance band when encoding (%), optional")})),
    "capacitor_code": OperationSpec("Ceramic / film capacitor code (104, 472K, 4R7, 2A104J) to a value", _args({
        "code": {"type": ["string", "integer"], "description": "The printed code"}}, ("code",))),
    "smd_code": OperationSpec("SMD resistor code (472, 4702, 4R7, EIA-96 01C) to a value", _args({
        "code": {"type": ["string", "integer"], "description": "The printed code"}}, ("code",))),
}


# --------------------------------------------------------------------------- #
# Flat tools: the actions' required first-level properties
# --------------------------------------------------------------------------- #

NONE = obj()

BOARD_SPECS = {
    "boards": OperationSpec("The boards with a pin map", NONE),
    "info": OperationSpec("Pin map of one board (PWM / ADC / I2C / SPI / UART pins, voltage, pin current)", NONE),
    "check_sketch": OperationSpec("A sketch's pins, PWM, ADC, buses and libraries checked against a board",
                                  obj({}, ("path",))),
    "port": OperationSpec("Port a sketch from board to to_board: pin mapping and notes", obj({}, ("path",))),
    "detect": OperationSpec("Serial ports and boards plugged in (arduino-cli board list when installed)", NONE),
}

BUILD_SPECS = {
    "compile": OperationSpec("Compile a sketch (arduino-cli) or a platformio.ini project (PlatformIO)", NONE),
    "simulate": OperationSpec("Run an AVR build (.elf / .hex) in simavr and read its serial output", NONE),
}

PACKAGES_SPECS = {
    "list": OperationSpec("Installed cores or libraries (offline)", NONE),
    "search": OperationSpec("Search the core or library index (network, after the user's online OK)",
                            obj({}, ("query",))),
    "install": OperationSpec("Download and install a core or library (network; confirmed; user_asked)",
                             obj({}, ("spec", "user_asked"))),
}

UPLOAD_SPECS = {
    "upload": OperationSpec("Compile and upload a sketch / PlatformIO project to the board", obj({}, ("path",))),
    "bootloader": OperationSpec("Burn the bootloader with a programmer (erases the program, sets fuses)",
                                obj({}, ("programmer",))),
    "micropython_copy": OperationSpec("Copy a file to a MicroPython board (mpremote)", obj({}, ("path",))),
    "esp_flash": OperationSpec("Write a firmware image to an ESP board's flash (esptool)", obj({}, ("path",))),
}

SERIAL_SPECS = {
    "ports": OperationSpec("The serial ports of this computer", NONE),
    "detect_baud": OperationSpec("Try the common baud rates on a port", obj({}, ("port",))),
    "read": OperationSpec("Read a port for some seconds: text, log file, chart of the numbers", obj({}, ("port",))),
    "send": OperationSpec("Send one line of text to the board (confirmed; user_asked)",
                          obj({}, ("port", "text", "user_asked"))),
}

SPICE_SPECS = {
    "check": OperationSpec("Parse a netlist (path or text): nodes, ground, analyses, problems", NONE),
    "simulate": OperationSpec("Simulate a netlist (path or text) with ngspice: summaries and charts", NONE),
    "read_raw": OperationSpec("Read an ngspice / LTspice .raw file: summaries and charts", obj({}, ("path",))),
    "read_asc": OperationSpec("Read an LTspice .asc schematic", obj({}, ("path",))),
    "from_kicad": OperationSpec("A .kicad_sch to a SPICE netlist (kicad-cli); simulated when analysis is given",
                                obj({}, ("path",))),
}

PCB_PATH = obj({}, ("path",))
PCB_SPECS = {
    "erc": OperationSpec("kicad-cli electrical rules check of a .kicad_sch (JSON report)", PCB_PATH),
    "drc": OperationSpec("kicad-cli design rules check of a .kicad_pcb (JSON report)", PCB_PATH),
    "gerbers": OperationSpec("Gerber files of a .kicad_pcb", PCB_PATH),
    "drill": OperationSpec("Excellon drill files of a .kicad_pcb", PCB_PATH),
    "pos": OperationSpec("Component placement CSV (both sides, mm)", PCB_PATH),
    "step": OperationSpec("STEP 3D model of the board", PCB_PATH),
    "render": OperationSpec("PNG render of the board (KiCad 9+)", PCB_PATH),
    "bom": OperationSpec("Bill of materials CSV of a .kicad_sch", PCB_PATH),
    "schematic_pdf": OperationSpec("PDF of a .kicad_sch", PCB_PATH),
    "package": OperationSpec("Gerber + drill files zipped for the fab", PCB_PATH),
    "fab_check": OperationSpec("Smallest track / drill / via / annular ring / board size against fab rules",
                               PCB_PATH),
    "enclosure": OperationSpec("Printable box with standoffs: STL + sizes (from a .kicad_pcb or width_mm x depth_mm)",
                               NONE),
}

INSTRUMENT_SPECS = {
    "resources": OperationSpec("VISA instruments found (pyvisa)", NONE),
    "scpi": OperationSpec("Send SCPI commands to an instrument and read the answers (confirmed; user_asked)",
                          obj({}, ("resource", "commands", "user_asked"))),
    "capture": OperationSpec("Logic-analyser capture with sigrok-cli to a .sr file (confirmed; user_asked)",
                             obj({}, ("driver", "user_asked"))),
}

BENCH_SPECS = {
    "list_parts": OperationSpec("The parts inventory", NONE),
    "add_part": OperationSpec("Add a part (or add to its quantity; set_quantity replaces it)", obj({}, ("part",))),
    "use_part": OperationSpec("Subtract a quantity used", obj({}, ("part",))),
    "remove_part": OperationSpec("Delete a part from the inventory (only when the user asks; confirmed)",
                                 obj({}, ("part",))),
    "missing": OperationSpec("A BOM (bom, or a project's BOM) against the inventory: what to buy", NONE),
    "new_project": OperationSpec("Create a project notebook", obj({}, ("project",))),
    "add_entry": OperationSpec("Add a dated entry to a project (a version entry copies path into CarlEgid's data)",
                               obj({}, ("project",))),
    "show_project": OperationSpec("A project with its last entries", obj({}, ("project",))),
    "list_projects": OperationSpec("The project notebooks", NONE),
    "price_lookup": OperationSpec("Online price / stock search of a part (electronics.parts_lookup on)", NONE),
}
