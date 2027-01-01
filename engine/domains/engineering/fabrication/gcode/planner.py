"""Motion: arc geometry (G2 / G3), the firmware-style time planner and the bounded line reader."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError
from engine.formats.common.budget import check_size

from engine.domains.engineering.fabrication.gcode.model import MAX_BYTES, MAX_LINES


def arc_geometry(start, end, words, clockwise: bool, scale: float, samples: int = 16
                 ) -> tuple[float, list[tuple[float, float, float]]]:
    """
    (length, points along it) of a G2 / G3 arc in the XY plane, with I J centre offsets or an R radius (negative R:
    the long way round); a helix adds its Z. Same start and end with I J = a full circle.
    """
    x0, y0 = start[0], start[1]
    x1, y1 = end[0], end[1]
    if "R" in words:
        radius = abs(words["R"] * scale)
        chord = math.hypot(x1 - x0, y1 - y0)
        if radius <= 0 or chord > 2 * radius + 1e-9 or chord == 0:
            return math.dist(start, end), [tuple(end)]
        sweep = 2 * math.asin(min(1.0, chord / (2 * radius)))
        if words["R"] < 0:
            sweep = 2 * math.pi - sweep
        # centre on the side that makes the arc run clockwise / counter-clockwise with this sweep
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        offset = math.sqrt(max(0.0, radius * radius - (chord / 2) ** 2))
        nx, ny = -(y1 - y0) / chord, (x1 - x0) / chord
        side = 1.0 if clockwise == (words["R"] < 0) else -1.0
        cx, cy = mx + side * offset * nx, my + side * offset * ny
    else:
        cx, cy = x0 + words.get("I", 0.0) * scale, y0 + words.get("J", 0.0) * scale
        radius = math.hypot(x0 - cx, y0 - cy)
        if radius <= 0:
            return math.dist(start, end), [tuple(end)]
        a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
        sweep = ((a0 - a1) if clockwise else (a1 - a0)) % (2 * math.pi)
        if sweep < 1e-9:
            sweep = 2 * math.pi
    a0 = math.atan2(y0 - cy, x0 - cx)
    sign = -1.0 if clockwise else 1.0
    points = []
    for k in range(1, samples + 1):
        angle = a0 + sign * sweep * k / samples
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle),
                       start[2] + (end[2] - start[2]) * k / samples))
    return math.hypot(radius * sweep, end[2] - start[2]), points


@dataclass
class _Move:
    length: float
    feed: float                    # mm/s
    direction: tuple[float, float, float]


def plan_time(moves: list[_Move], accel: float, junction_deviation: float) -> float:
    """Time of a sequence of moves with the firmware planner (junction deviation, trapezoids), start and end at rest."""
    count = len(moves)
    if not count:
        return 0.0
    accel = max(accel, 1e-6)
    entry_max = [0.0] * (count + 1)               # entry_max[i] = top speed at the start of move i; [count] = 0
    for i in range(1, count):
        previous, current = moves[i - 1], moves[i]
        cos_theta = -(previous.direction[0] * current.direction[0] + previous.direction[1] * current.direction[1]
                      + previous.direction[2] * current.direction[2])
        limit = min(previous.feed, current.feed)
        if cos_theta < -0.999999:
            junction = limit                          # straight on
        elif cos_theta > 0.999999:
            junction = 0.0                            # full reversal
        else:
            sin_half = math.sqrt(0.5 * (1.0 - cos_theta))
            junction = math.sqrt(accel * junction_deviation * sin_half / (1.0 - sin_half))
        entry_max[i] = min(junction, limit)
    entry = entry_max[:]
    for i in range(count - 1, -1, -1):                # backward: able to slow down for what follows
        entry[i] = min(entry[i], math.sqrt(entry[i + 1] ** 2 + 2 * accel * moves[i].length))
    for i in range(count):                            # forward: able to reach the speed from the previous entry
        entry[i + 1] = min(entry[i + 1], math.sqrt(entry[i] ** 2 + 2 * accel * moves[i].length))
    total = 0.0
    for i, move in enumerate(moves):
        v_in, v_out, cruise, length = entry[i], entry[i + 1], max(move.feed, 1e-9), move.length
        up = max(0.0, (cruise * cruise - v_in * v_in) / (2 * accel))
        down = max(0.0, (cruise * cruise - v_out * v_out) / (2 * accel))
        if up + down <= length:
            total += (cruise - v_in) / accel + (cruise - v_out) / accel + (length - up - down) / cruise
        else:
            peak = math.sqrt(max(0.0, (2 * accel * length + v_in * v_in + v_out * v_out) / 2))
            total += max(0.0, peak - v_in) / accel + max(0.0, peak - v_out) / accel
    return total


def _read_lines(path: Path):
    check_size(path, MAX_BYTES, FabricationError, "{name} is larger than {mb} MB")
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle):
            if number >= MAX_LINES:
                raise FabricationError(f"{path.name} has more than {MAX_LINES:,} lines")
            yield line


