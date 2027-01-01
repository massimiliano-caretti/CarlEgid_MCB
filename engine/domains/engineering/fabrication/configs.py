"""
Machine configuration files, read (never changed in place) and checked.

  Klipper printer.cfg   sections [name] with key: value / key = value, "#" / ";" comments, indented continuation
                        lines (gcode macros); [include file.cfg] listed; the SAVE_CONFIG block (#*# lines) read as
                        well. Summary: kinematics, limits, steppers (rotation_distance, microsteps), extruder
                        (pressure advance, nozzle), heaters with their thermistors, input shaper, probe, macros.
  Marlin Configuration.h / Configuration_adv.h   #define NAME value (commented-out "//#define" = disabled).
                        Summary: board, bed size, steps per unit, max feed / acceleration, thermistors, probe,
                        leveling. SAFETY: THERMAL_PROTECTION_HOTENDS / _BED / _CHAMBER disabled is reported as a
                        critical problem (fire risk): CarlEgid never suggests disabling them.
  Slicer profiles       PrusaSlicer / SuperSlicer .ini (key = value), Cura .inst.cfg (INI sections) and
                        .curaprofile (a zip of .inst.cfg files), OrcaSlicer / Bambu Studio .json; the usual keys
                        (layer height, temperatures, speeds, retraction, infill, supports) brought to common names.
  LinuxCNC tool table   .tbl lines "T1 P1 D3.175 Z+0.000 ;comment": read, and written as a NEW file.
"""

from __future__ import annotations

import configparser
import json
import re
import zipfile
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError
from engine.formats.common.budget import check_size

MAX_BYTES = 8 * 1024 * 1024
THERMAL_FLAGS = ("THERMAL_PROTECTION_HOTENDS", "THERMAL_PROTECTION_BED", "THERMAL_PROTECTION_CHAMBER")
MARLIN_KEYS = ("MOTHERBOARD", "CUSTOM_MACHINE_NAME", "X_BED_SIZE", "Y_BED_SIZE", "Z_MAX_POS",
               "DEFAULT_AXIS_STEPS_PER_UNIT", "DEFAULT_MAX_FEEDRATE", "DEFAULT_MAX_ACCELERATION", "DEFAULT_ACCELERATION",
               "TEMP_SENSOR_0", "TEMP_SENSOR_BED", "HEATER_0_MAXTEMP", "BED_MAXTEMP", "EXTRUDERS",
               "BLTOUCH", "FIX_MOUNTED_PROBE", "NOZZLE_TO_PROBE_OFFSET", "AUTO_BED_LEVELING_BILINEAR",
               "AUTO_BED_LEVELING_UBL", "MESH_BED_LEVELING", "LIN_ADVANCE", "ADVANCE_K", "INPUT_SHAPING_X",
               "S_CURVE_ACCELERATION", "CLASSIC_JERK", "JUNCTION_DEVIATION_MM", "PIDTEMP", "PIDTEMPBED",
               "EEPROM_SETTINGS", "SERIAL_PORT", "BAUDRATE", "LASER_FEATURE", "SPINDLE_FEATURE")
PROFILE_KEYS = {
    "layer_height": ("layer_height", "layer_height_0"),
    "nozzle_temperature": ("temperature", "nozzle_temperature", "material_print_temperature", "default_material_print_temperature"),
    "first_layer_nozzle_temperature": ("first_layer_temperature", "nozzle_temperature_initial_layer",
                                       "material_print_temperature_layer_0"),
    "bed_temperature": ("bed_temperature", "hot_plate_temp", "material_bed_temperature", "textured_plate_temp"),
    "infill": ("fill_density", "sparse_infill_density", "infill_sparse_density"),
    "perimeters": ("perimeters", "wall_loops", "wall_line_count"),
    "retraction_length": ("retract_length", "retraction_length", "retraction_amount"),
    "retraction_speed": ("retract_speed", "retraction_speed"),
    "print_speed": ("perimeter_speed", "outer_wall_speed", "speed_print", "print_speed"),
    "supports": ("support_material", "enable_support", "support_enable"),
    "filament_type": ("filament_type", "material_type"),
    "nozzle_diameter": ("nozzle_diameter", "machine_nozzle_size"),
    "fan": ("max_fan_speed", "fan_max_speed", "cool_fan_speed"),
}


def _text(path: Path) -> str:
    check_size(path, MAX_BYTES, FabricationError, "{name} is larger than {mb} MB")
    return path.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# Klipper
# --------------------------------------------------------------------------- #

def parse_klipper(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    last_key = ""
    for raw in text.splitlines():
        line = raw
        if line.startswith("#*#"):
            line = line[3:].lstrip()           # the SAVE_CONFIG block: same syntax behind "#*# "
            if not line:
                continue
        elif line.lstrip().startswith(("#", ";")):
            continue
        match = re.match(r"^\[([^\]]+)\]\s*$", line.strip())
        if match and not raw[:1].isspace():
            name = match.group(1).strip()
            current = sections.setdefault(name, {})
            last_key = ""
            continue
        if current is None:
            continue
        if raw[:1].isspace() and last_key:
            current[last_key] += "\n" + line.strip()       # continuation (gcode macros)
            continue
        cleaned = re.split(r"\s[#;]", line, maxsplit=1)[0].strip()
        kv = re.match(r"^([A-Za-z0-9_\-.]+)\s*[:=]\s*(.*)$", cleaned)
        if kv:
            last_key = kv.group(1).lower()
            current[last_key] = kv.group(2).strip()
    return sections


def klipper_summary(path: Path) -> dict:
    sections = parse_klipper(_text(path))
    if not sections:
        raise FabricationError(f"{path.name} has no [section]: not a Klipper configuration")
    printer = sections.get("printer", {})
    steppers = {name: {k: v for k, v in values.items() if k in ("rotation_distance", "microsteps", "full_steps_per_rotation",
                                                                "position_max", "position_endstop", "homing_speed",
                                                                "gear_ratio")}
                for name, values in sections.items() if name.startswith(("stepper_", "extruder"))}
    heaters = {name: {k: values.get(k) for k in ("sensor_type", "max_temp", "min_temp", "control", "nozzle_diameter",
                                                 "pressure_advance") if values.get(k)}
               for name, values in sections.items() if name.startswith(("extruder", "heater_bed", "heater_generic"))}
    problems, advice = [], []
    for name, values in sections.items():
        if name.startswith(("extruder", "heater_bed")) and values.get("max_temp"):
            try:
                if float(values["max_temp"]) > 320:
                    advice.append(f"[{name}] max_temp {values['max_temp']}: check the hotend / thermistor rating")
            except ValueError:
                pass
        if name.startswith("verify_heater") and values.get("check_gain_time"):
            advice.append(f"[{name}] changes the heater verification: keep it close to the defaults "
                          "(it is Klipper's thermal-runaway protection)")
    if "printer" not in sections:
        problems.append("no [printer] section")
    return {"format": "Klipper printer.cfg", "kinematics": printer.get("kinematics"),
            "limits": {k: printer.get(k) for k in ("max_velocity", "max_accel", "max_z_velocity", "max_z_accel",
                                                   "square_corner_velocity") if printer.get(k)},
            "steppers": steppers, "heaters": heaters,
            "input_shaper": sections.get("input_shaper", {}),
            "probe": next(({"section": n, **v} for n, v in sections.items() if n in ("probe", "bltouch", "beacon",
                                                                                   "cartographer")), None),
            "bed_mesh": sections.get("bed_mesh", {}),
            "includes": [n.split(" ", 1)[1] for n in sections if n.startswith("include ")],
            "macros": [n.split(" ", 1)[1] for n in sections if n.startswith("gcode_macro ")],
            "sections": len(sections), "problems": problems, "advice": advice}


# --------------------------------------------------------------------------- #
# Marlin
# --------------------------------------------------------------------------- #

def parse_marlin(text: str) -> dict[str, dict]:
    """{NAME: {"value": text, "enabled": bool, "line": n}} of the #define lines (the first definition wins)."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    defines: dict[str, dict] = {}
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^\s*(//\s*)?#define\s+([A-Za-z_][A-Za-z0-9_]*)\b(.*)$", line)
        if not match:
            continue
        name = match.group(2)
        value = re.split(r"\s//", match.group(3), maxsplit=1)[0].strip()
        enabled = match.group(1) is None
        if name not in defines or (enabled and not defines[name]["enabled"]):
            defines[name] = {"value": value, "enabled": enabled, "line": number}
    return defines


def marlin_summary(path: Path) -> dict:
    defines = parse_marlin(_text(path))
    if not defines:
        raise FabricationError(f"{path.name} has no #define: not a Marlin configuration file")
    found = {name: (defines[name]["value"] or "enabled") for name in MARLIN_KEYS
             if name in defines and defines[name]["enabled"]}
    problems = []
    for flag in THERMAL_FLAGS:
        if flag in defines and not defines[flag]["enabled"]:
            problems.append(f"CRITICAL: {flag} is DISABLED (line {defines[flag]['line']}): the thermal-runaway "
                            "protection stops a heater that runs away; without it a failed thermistor can start a "
                            "FIRE. Enable it again before printing.")
    if "Configuration_adv" not in path.name and not any(flag in defines for flag in THERMAL_FLAGS):
        problems.append("no THERMAL_PROTECTION_* defines found: check that this is the main Configuration.h")
    return {"format": "Marlin " + path.name, "settings": found, "defines": len(defines), "problems": problems,
            "advice": ["after editing: compile with PlatformIO, flash, then M502 + M500 to load the new defaults"]}


# --------------------------------------------------------------------------- #
# Slicer profiles
# --------------------------------------------------------------------------- #

def _ini_flat(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        if line.strip().startswith(("#", ";")):
            continue
        match = re.match(r"^\s*([A-Za-z0-9_\-.]+)\s*=\s*(.*)$", line)
        if match:
            values[match.group(1)] = match.group(2).strip()
    return values


def _cura_cfg(text: str) -> dict[str, str]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise FabricationError(f"not a Cura profile (INI sections expected): {str(exc).splitlines()[0]}") from exc
    values = {}
    for section in parser.sections():
        for key, value in parser.items(section):
            values[key if section == "values" else f"{section}.{key}"] = value
    return values


def profile_summary(path: Path) -> dict:
    suffix = "".join(path.suffixes[-2:]).lower() if path.name.lower().endswith(".inst.cfg") else path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(_text(path))
        except json.JSONDecodeError as exc:
            raise FabricationError(f"{path.name} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise FabricationError(f"{path.name} is not a slicer profile object")
        values = {k: (", ".join(map(str, v)) if isinstance(v, list) else str(v)) for k, v in data.items()}
        kind = "OrcaSlicer / Bambu Studio profile (" + str(data.get("type", "unknown type")) + ")"
    elif suffix in (".inst.cfg", ".cfg"):
        values = _cura_cfg(_text(path))
        kind = "Cura profile"
    elif suffix == ".curaprofile":
        values = {}
        try:
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist()[:20]:
                    if archive.getinfo(name).file_size < MAX_BYTES:
                        values.update(_cura_cfg(archive.read(name).decode("utf-8", "replace")))
        except zipfile.BadZipFile:
            values = _cura_cfg(_text(path))
        kind = "Cura .curaprofile"
    elif suffix == ".ini":
        values = _ini_flat(_text(path))
        kind = "PrusaSlicer / SuperSlicer profile"
    else:
        raise FabricationError("slicer profiles: PrusaSlicer .ini, Cura .inst.cfg / .curaprofile, OrcaSlicer .json")
    if not values:
        raise FabricationError(f"{path.name} holds no settings")
    common = {}
    for name, keys in PROFILE_KEYS.items():
        for key in keys:
            if key in values and values[key] != "":
                common[name] = values[key]
                break
    return {"format": kind, "settings": len(values), "common": common,
            "printer": values.get("printer_model") or values.get("printer_settings_id") or values.get("general.definition")
            or values.get("inherits") or "", "name": values.get("name") or values.get("general.name") or path.stem}


# --------------------------------------------------------------------------- #
# LinuxCNC tool table
# --------------------------------------------------------------------------- #

def read_tool_table(text: str) -> list[dict]:
    tools = []
    for line in text.splitlines():
        code, _, comment = line.partition(";")
        words = dict(re.findall(r"([TPXYZABCUVWDIJQ])\s*([-+]?\d*\.?\d+)", code.upper()))
        if "T" in words:
            tool = {"T": int(float(words["T"])), "comment": comment.strip()}
            for key in ("P", "D", "Z", "X", "Q"):
                if key in words:
                    tool[key] = int(float(words[key])) if key in ("P", "Q") else float(words[key])
            tools.append(tool)
    return tools


def write_tool_table(tools: list[dict]) -> str:
    lines = []
    for tool in sorted(tools, key=lambda t: int(t["T"])):
        number = int(tool["T"])
        pocket = int(tool.get("P", number))
        diameter = float(tool.get("D", 0.0))
        z = float(tool.get("Z", 0.0))
        comment = str(tool.get("comment", "")).replace("\n", " ")
        lines.append(f"T{number} P{pocket} D{diameter:.4f} Z{z:+.4f} ;{comment}")
    return "\n".join(lines) + "\n"


def summary(path: Path) -> dict:
    """The right reader by name / content."""
    name = path.name.lower()
    if name.endswith(".tbl"):
        return {"format": "LinuxCNC tool table", "tools": read_tool_table(_text(path))}
    if name.endswith((".h",)) or name.startswith("configuration"):
        return marlin_summary(path)
    if name.endswith(".cfg") and not name.endswith(".inst.cfg"):
        text = _text(path)
        if re.search(r"^\[(printer|stepper_x|extruder|mcu)\]", text, re.M):
            return klipper_summary(path)
    return profile_summary(path)

