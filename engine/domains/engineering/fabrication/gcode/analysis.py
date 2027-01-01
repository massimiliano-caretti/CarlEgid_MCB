"""Analysis of a G-code file (kind, time, extents, temperatures, problems) and its text report."""

from __future__ import annotations

import math
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError

from engine.domains.engineering.fabrication.gcode.model import (
    BED_LIMIT_C, DEFAULT_ACCEL_CNC, DEFAULT_ACCEL_PRINTER, DEFAULT_FEED, DEFAULT_RAPID_CNC, FACT_COMMENTS,
    HOTEND_LIMIT_C, LAYER_COMMENT, Machine, Report, TIME_COMMENTS, _strip, _words, duration, parse_duration,
)
from engine.domains.engineering.fabrication.gcode.planner import _Move, _read_lines, arc_geometry, plan_time


MAX_SEGMENTS = 400_000


def analyse(source: Path | list[str], machine: Machine | None = None, segments: list | None = None) -> Report:
    """
    The full analysis of a G-code file (or of its lines). `segments`, when given, receives the working moves
    (extruding / cutting / burning) as (start, end) points for the toolpath picture (at most MAX_SEGMENTS).
    """
    machine = machine or Machine()
    lines = _read_lines(source) if isinstance(source, Path) else iter(source)
    report = Report()
    pos = [0.0, 0.0, 0.0]
    e_pos = 0.0
    absolute, e_absolute, scale = True, True, 1.0
    feed = None                                # mm/min
    spindle_on, spindle_mode, spindle_s = False, "", 0.0
    laser_hint = machine.kind == "laser"
    current_tool = None
    printer_moves: list[_Move] = []            # moves of the planner (all, in order)
    rapid_flags: list[bool] = []
    dwell_s = 0.0
    extruder_only_s = 0.0
    travel_low, travel_high = [math.inf] * 3, [-math.inf] * 3
    work_low, work_high = [math.inf] * 3, [-math.inf] * 3
    layer_z: set[float] = set()
    comment_layers = 0
    feeds_seen = [math.inf, -math.inf]
    saw_e = saw_spindle = False
    cnc_issues: dict[str, list[int]] = {}
    fdm_out = 0
    temps: dict[str, float] = {}
    first_cut_without_feed = None
    modal = 1

    def issue(key: str, number: int) -> None:
        cnc_issues.setdefault(key, [])
        if len(cnc_issues[key]) < 5:
            cnc_issues[key].append(number + 1)

    for number, raw in enumerate(lines):
        report.lines = number + 1
        code, comment = _strip(raw)
        if comment:
            if LAYER_COMMENT.match(";" + comment) or LAYER_COMMENT.match(raw.strip()):
                comment_layers += 1
            if report.slicer_time_s is None:
                for pattern in TIME_COMMENTS:
                    match = pattern.match(raw.strip())
                    if match:
                        report.slicer_time_s = parse_duration(match.group(1))
                        break
            for key, pattern in FACT_COMMENTS.items():
                if key not in report.facts:
                    match = pattern.match(raw.strip())
                    if match:
                        report.facts[key] = match.group(1).strip()
            lowered = comment.lower()
            if "laser" in lowered and number < 400:
                laser_hint = True
        if not code:
            continue
        g_codes, m_codes, words = _words(code)
        for g in g_codes:
            if g == 20:
                scale = 25.4
            elif g == 21:
                scale = 1.0
            elif g == 90:
                absolute = True
            elif g == 91:
                absolute = False
            elif g == 4:
                seconds = words.get("S")
                if seconds is None and "P" in words:
                    # Marlin / Klipper: P in milliseconds; GRBL / LinuxCNC / Mach: P in seconds
                    # (a printer: extrusion or temperatures seen, or a declared printer, also in the start code)
                    printer = saw_e or bool(temps) or machine.kind in ("fdm", "resin")
                    seconds = words["P"] / 1000.0 if printer else words["P"]
                dwell_s += max(0.0, seconds or 0.0)
            elif g == 28:
                axes = [i for i, axis in enumerate("XYZ") if axis in words]
                for i in axes or (0, 1, 2):
                    pos[i] = 0.0
            elif g == 92:
                for i, axis in enumerate("XYZ"):
                    if axis in words:
                        pos[i] = words[axis] * scale
                if "E" in words:
                    e_pos = words["E"] * scale
        for m in m_codes:
            if m == 82:
                e_absolute = True
            elif m == 83:
                e_absolute = False
            elif m in (3, 4):
                spindle_on, spindle_mode, saw_spindle = True, "M3" if m == 3 else "M4", True
                if "S" in words:
                    spindle_s = words["S"]
            elif m == 5:
                spindle_on = False
            elif m in (104, 109) and "S" in words:
                key = f"hotend_T{int(words['T'])}" if "T" in words else "hotend"
                temps[key] = max(temps.get(key, 0.0), words["S"])
            elif m in (140, 190) and "S" in words:
                temps["bed"] = max(temps.get("bed", 0.0), words["S"])
            elif m == 600:
                report.filament_changes += 1
            elif m == 6:
                report.tool_changes.append({"line": number + 1, "tool": int(words.get("T", current_tool or 0))})
        if "S" in words and spindle_on and not m_codes:
            spindle_s = words["S"]                  # GRBL laser: S on the moves themselves
        if spindle_s:
            report.spindle_max_s = max(report.spindle_max_s, spindle_s)
        if "T" in words and not m_codes and not g_codes:
            tool = int(words["T"])
            if tool != current_tool:
                if current_tool is not None or saw_e:
                    report.tool_changes.append({"line": number + 1, "tool": tool})
                current_tool = tool
        if "F" in words:
            feed = words["F"] * scale
            if feed > 0:
                feeds_seen[0], feeds_seen[1] = min(feeds_seen[0], feed), max(feeds_seen[1], feed)
        motion = next((int(g) for g in g_codes if g in (0, 1, 2, 3)), None)
        if motion is None and any(axis in words for axis in "XYZ") and not g_codes and not m_codes:
            motion = modal                       # a bare coordinate line repeats the last G0..G3
        if motion is None:
            continue
        modal = motion
        target = pos[:]
        for i, axis in enumerate("XYZ"):
            if axis in words:
                value = words[axis] * scale
                target[i] = value if absolute else pos[i] + value
        e_delta = 0.0
        if "E" in words:
            saw_e = True
            value = words["E"] * scale
            e_delta = value - e_pos if e_absolute else value
            e_pos = value if e_absolute else e_pos + value
        if motion in (2, 3):
            length, path_points = arc_geometry(pos, target, words, motion == 2, scale)
        else:
            length, path_points = math.dist(pos, target), [tuple(target)]
        rapid = motion == 0
        if length > 0:
            report.moves += 1
            for point in path_points:
                for i in range(3):
                    travel_low[i] = min(travel_low[i], pos[i], point[i])
                    travel_high[i] = max(travel_high[i], pos[i], point[i])
            if feed is None and not rapid and first_cut_without_feed is None:
                first_cut_without_feed = number
            speed = feed or DEFAULT_FEED
            if rapid and not saw_e and (saw_spindle or machine.kind in ("cnc", "laser")):
                speed = machine.rapid_mm_min or DEFAULT_RAPID_CNC
            if machine.max_feed_mm_min:
                speed = min(speed, machine.max_feed_mm_min)
            direction = tuple((t - p) / length for t, p in zip(target, pos))
            printer_moves.append(_Move(length, speed / 60.0, direction))
            rapid_flags.append(rapid)
            working = (e_delta > 0) if saw_e else (not rapid and spindle_on)
            if working and segments is not None and len(segments) < MAX_SEGMENTS:
                previous = tuple(pos)
                for point in path_points:
                    segments.append((previous, tuple(point)))
                    previous = tuple(point)
            if working:
                for point in path_points:
                    for i in range(3):
                        work_low[i] = min(work_low[i], pos[i], point[i])
                        work_high[i] = max(work_high[i], pos[i], point[i])
            report.extruded_mm += e_delta                  # net (wipe moves retract while travelling)
            if e_delta > 0:
                layer_z.add(round(target[2], 3))
                if machine.size_mm and (not all(-0.5 <= target[i] <= machine.size_mm[i] + 0.5 for i in range(2))
                                        or target[2] > machine.size_mm[2] + 0.5):
                    fdm_out += 1
            if not saw_e:
                if rapid:
                    report.rapid_length_mm += length
                    if target[2] < -1e-6 and target[2] < pos[2] - 1e-9:
                        issue("rapid_plunge", number)
                    elif min(pos[2], target[2]) < -1e-6 and (target[0] != pos[0] or target[1] != pos[1]):
                        issue("rapid_below_top", number)
                else:
                    report.cut_length_mm += length
                    if not spindle_on and min(target[2], pos[2]) < -1e-6:
                        issue("cut_spindle_off", number)
                    if machine.stock_thickness and min(target[2], pos[2]) < -machine.stock_thickness - 1e-6:
                        issue("through_stock", number)
        elif e_delta:
            # a pure extruder move (retraction / unretraction): its time; the filament is counted net, so a
            # retraction followed by its unretraction adds nothing
            if feed:
                extruder_only_s += abs(e_delta) / (feed / 60.0)
            report.extruded_mm += e_delta
        pos = target

    if report.lines == 0:
        raise FabricationError("the file is empty")
    kind = machine.kind if machine.kind in ("fdm", "cnc", "laser") else ""
    if not kind:
        if saw_e:
            kind = "fdm"
        elif saw_spindle:
            kind = "laser" if laser_hint else "cnc"
        else:
            kind = "cnc"
    report.kind = kind
    accel = machine.accel or (DEFAULT_ACCEL_PRINTER if kind == "fdm" else DEFAULT_ACCEL_CNC)
    report.assumptions.append(f"acceleration {accel:g} mm/s2{'' if machine.accel else ' (default: give the machine value)'}"
                              f", junction deviation {machine.junction_deviation:g} mm")
    if kind in ("cnc", "laser") and not saw_e:
        rapid = machine.rapid_mm_min or DEFAULT_RAPID_CNC
        report.assumptions.append(f"rapids (G0) at {rapid:g} mm/min{'' if machine.rapid_mm_min else ' (default)'}")
    report.time_s = plan_time(printer_moves, accel, machine.junction_deviation) + dwell_s + extruder_only_s
    report.feed_time_s = sum(m.length / m.feed for m in printer_moves) + dwell_s + extruder_only_s
    if dwell_s:
        report.assumptions.append(f"dwells {dwell_s:.1f} s included")
    if math.isfinite(travel_low[0]):
        report.travel_box = (travel_low, travel_high)
    if math.isfinite(work_low[0]):
        report.work_box = (work_low, work_high)
    if math.isfinite(feeds_seen[0]):
        report.feeds_mm_min = (feeds_seen[0], feeds_seen[1])
    report.temperatures = {key: round(value, 1) for key, value in temps.items()}
    if kind == "fdm":
        report.layers = comment_layers or len(layer_z)
        diameter = report.facts.get("filament_diameter")
        try:
            report.filament_diameter = float(str(diameter).split(",")[0]) if diameter else 1.75
        except ValueError:
            report.filament_diameter = 1.75
        report.filament_type = str(report.facts.get("filament_type", "")).split(";")[0]
        try:
            report.layer_height = float(report.facts["layer_height"]) if "layer_height" in report.facts else None
        except ValueError:
            report.layer_height = None
        if fdm_out:
            report.problems.append(f"{fdm_out} extruding moves are outside the declared bed {machine.size_mm}")
        for key, value in temps.items():
            limit = BED_LIMIT_C if key == "bed" else HOTEND_LIMIT_C
            if value > limit:
                report.warnings.append(f"{key} set to {value:g} C, above {limit} C: check that the hotend / bed and "
                                       "their thermistors are rated for it")
    else:
        texts = {
            "rapid_plunge": "rapid (G0) moves going down into the stock (Z below 0): a crash risk, plunge with G1 at "
                            "the plunge feed",
            "rapid_below_top": "rapid (G0) XY moves while the tool is below the stock top (Z < 0): the tool would "
                               "rapid through the material",
            "cut_spindle_off": "cutting moves below the stock top with the spindle / laser OFF (no M3 / M4 before "
                               "them)",
            "through_stock": f"cutting below the stock thickness ({machine.stock_thickness} mm): the cutter reaches "
                             "the spoil board / bed",
        }
        for key, numbers in cnc_issues.items():
            report.problems.append(f"{texts[key]} (lines {', '.join(map(str, numbers))}"
                                   f"{' ...' if len(numbers) >= 5 else ''})")
        if first_cut_without_feed is not None:
            report.problems.append(f"a feed move before any feed rate F (line {first_cut_without_feed + 1}): GRBL "
                                   "refuses it, other controllers use an unknown feed")
        if kind == "laser":
            if spindle_mode == "M3":
                report.warnings.append("laser in M3 (constant power): M4 (dynamic power) avoids burning the "
                                       "corners where the head slows down")
            if spindle_on:
                report.problems.append("the laser / spindle is still ON at the end of the file (no final M5)")
        elif spindle_on:
            report.warnings.append("the spindle is still on at the end of the file (no final M5)")
        if machine.size_mm and report.travel_box:
            low, high = report.travel_box
            size = [b - a for a, b in zip(low, high)]
            over = [axis for axis, s, limit in zip("XYZ", size, machine.size_mm) if s > limit + 1e-6]
            if over:
                report.problems.append(f"the moves span more than the machine travel on {', '.join(over)} "
                                       f"({[round(s, 1) for s in size]} mm vs {list(machine.size_mm)} mm)")
    return report


def text_report(report: Report, name: str = "") -> str:
    head = f"G-code {name}: " if name else "G-code: "
    lines = [f"{head}{report.kind.upper()}, {report.lines:,} lines, {report.moves:,} moves, estimated time "
             f"{duration(report.time_s)} (feed-only {duration(report.feed_time_s)})"]
    if report.slicer_time_s is not None:
        lines.append(f"Slicer's own estimate: {duration(report.slicer_time_s)}")
    lines.append("Assumptions: " + "; ".join(report.assumptions))
    for problem in report.problems:
        lines.append(f"PROBLEM: {problem}")
    for warning in report.warnings:
        lines.append(f"Warning: {warning}")
    return "\n".join(lines)


