"""Excellon drill files: tools, holes and slots, the drill description."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.render import BoundingBox

from engine.formats.cad.gerber.detection import DRILL_NUMBER, GerberError, MAX_COMMANDS, MAX_FILE_BYTES, _read


# --------------------------------------------------------------------------- #
# Excellon
# --------------------------------------------------------------------------- #

@dataclass
class DrillTool:
    code: str
    diameter: float                # mm
    hits: int = 0
    slots: int = 0


@dataclass
class DrillFile:
    name: str
    units: str = "INCH"
    zeros: str = ""
    plated: str = ""
    tools: dict[str, DrillTool] = field(default_factory=dict)
    holes: list[tuple[float, float, float]] = field(default_factory=list)            # x, y, diameter (mm)
    slots: list[tuple[float, float, float, float, float]] = field(default_factory=list)
    box: BoundingBox = field(default_factory=BoundingBox)
    problems: list[str] = field(default_factory=list)
    software: str = ""


def read_excellon(path: Path, max_bytes: int = MAX_FILE_BYTES) -> DrillFile:
    text = _read(path, max_bytes)
    drill = DrillFile(path.name)
    integer, decimals = 2, 4
    explicit_format = False
    in_header = False
    current: DrillTool | None = None
    x = y = 0.0
    routing, rout_start = False, None
    mode = "drill"
    lines = text.splitlines()
    if len(lines) > MAX_COMMANDS:
        raise GerberError(f"more than {MAX_COMMANDS:,} lines: too large to read")

    def value(raw: str) -> float:
        if "." in raw:
            number = float(raw)
        else:
            sign = -1.0 if raw.startswith("-") else 1.0
            digits = raw.lstrip("+-")
            if drill.zeros == "LZ":                     # leading zeros kept, trailing ones dropped: fixed integer part
                digits = digits.ljust(integer + decimals, "0")
            number = sign * float(digits or "0") / (10 ** decimals)
        return number * (25.4 if drill.units == "INCH" else 1.0)

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(";"):
            comment = line[1:].strip()
            match = re.match(r"FILE_FORMAT=(\d):(\d)", comment)
            if match:
                integer, decimals, explicit_format = int(match.group(1)), int(match.group(2)), True
            if comment.upper().startswith("TYPE="):
                drill.plated = comment[5:].strip().lower().replace("_", "-")
            if "DRILL file" in comment or comment.startswith("#@!"):
                drill.software = drill.software or comment[:80]
            continue
        upper = line.upper()
        if upper.startswith("M48"):
            in_header = True
            continue
        if in_header and (upper == "%" or upper.startswith("M95")):
            in_header = False
            continue
        if upper.startswith(("METRIC", "INCH")):
            parts = upper.split(",")
            drill.units = "METRIC" if parts[0].startswith("METRIC") else "INCH"
            for part in parts[1:]:
                if part in ("LZ", "TZ"):
                    drill.zeros = part
                elif re.fullmatch(r"0+\.0+", part):
                    integer, decimals, explicit_format = part.index("."), len(part) - part.index(".") - 1, True
            if not explicit_format:
                integer, decimals = (3, 3) if drill.units == "METRIC" else (2, 4)
            continue
        if upper in ("M71",):
            drill.units = "METRIC"
            continue
        if upper in ("M72",):
            drill.units = "INCH"
            continue
        tool = re.match(r"T(\d+)(?:F[\d.]+|S[\d.]+|B[\d.]+|H[\d.]+|Z[+-]?[\d.]+)*C(\d+\.?\d*|\.\d+)", upper)
        if tool:
            code = f"T{int(tool.group(1))}"
            diameter = float(tool.group(2)) * (25.4 if drill.units == "INCH" else 1.0)
            drill.tools[code] = DrillTool(code, diameter)
            if not in_header:
                current = drill.tools[code]
            continue
        select = re.fullmatch(r"T(\d+)", upper)
        if select:
            number = int(select.group(1))
            if number == 0:
                current = None
                continue
            code = f"T{number}"
            current = drill.tools.get(code)
            if current is None:
                drill.problems.append(f"tool {code} used but not defined in the header")
                current = drill.tools.setdefault(code, DrillTool(code, 0.0))
            continue
        if upper.startswith("M15"):
            routing, rout_start = True, (x, y)
            continue
        if upper.startswith("M16") or upper.startswith("M17"):
            routing = False
            continue
        if upper.startswith("G00"):
            mode = "rout_move"
        elif upper.startswith("G01"):
            mode = "rout"
        elif upper.startswith("G05") or upper.startswith("G81"):
            mode = "drill"
        if upper in ("M30", "M00"):
            break
        coords = re.findall(r"([XY])(" + DRILL_NUMBER + ")", upper.split("G85")[0])
        if not coords:
            continue
        nx, ny = x, y
        for axis, raw in coords:
            if axis == "X":
                nx = value(raw)
            else:
                ny = value(raw)
        diameter = current.diameter if current else 0.0
        if "G85" in upper:                                   # slot from (nx, ny) to the second coordinate
            ex, ey = nx, ny
            for axis, raw in re.findall(r"([XY])(" + DRILL_NUMBER + ")", upper.split("G85")[1]):
                if axis == "X":
                    ex = value(raw)
                else:
                    ey = value(raw)
            drill.slots.append((nx, ny, ex, ey, diameter))
            if current:
                current.slots += 1
            for px, py in ((nx, ny), (ex, ey)):
                drill.box.add_circle(px, py, diameter / 2)
            x, y = ex, ey
            continue
        if mode == "rout" and routing:
            start = rout_start or (x, y)
            drill.slots.append((start[0], start[1], nx, ny, diameter))
            if current:
                current.slots += 1
            rout_start = (nx, ny)
        elif mode == "rout_move":
            rout_start = (nx, ny)
        else:
            drill.holes.append((nx, ny, diameter))
            if current:
                current.hits += 1
        drill.box.add_circle(nx, ny, diameter / 2)
        x, y = nx, ny
    if not drill.tools:
        raise GerberError(f"{path.name}: no drill tools defined: not an Excellon drill file")
    if not drill.zeros and not explicit_format and any("." not in raw for raw in re.findall(r"X([+-]?[\d.]+)", text)):
        drill.problems.append("coordinates without decimal point and no zero-suppression mode: read with the "
                              "default format (inch 2.4 / metric 3.3), positions may be scaled wrongly")
    return drill


def describe_drill(drill: DrillFile) -> str:
    total = len(drill.holes) + len(drill.slots)
    lines = [f"Excellon drill file {drill.name}"
             + (f" ({drill.plated} holes)" if drill.plated else "")
             + f": {len(drill.holes)} holes, {len(drill.slots)} slots/routs, {len(drill.tools)} tools, units "
             f"{'millimetres' if drill.units == 'METRIC' else 'inches'} (shown in mm)"]
    for tool in sorted(drill.tools.values(), key=lambda t: t.diameter):
        lines.append(f"- {tool.code}: {tool.diameter:.3f} mm, {tool.hits} holes"
                     + (f", {tool.slots} slots" if tool.slots else ""))
    if total and not drill.box.empty:
        width, height = drill.box.size
        lines.append(f"Extents of the holes: {width:.2f} x {height:.2f} mm")
        used = [t.diameter for t in drill.tools.values() if t.hits or t.slots]
        if used:
            lines.append(f"Smallest drill used: {min(used):.3f} mm, largest: {max(used):.3f} mm")
    if drill.problems:
        lines.append("Problems: " + "; ".join(dict.fromkeys(drill.problems)))
    return "\n".join(lines)
