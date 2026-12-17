"""
The motion of each placed object, as parameters (pure Python): the Blender side turns them into keys
(blender_side/kits/compose_motion.py), so the plan stays small whatever the length of the clip.

    motion_for(placed, motion, stage, layout, seconds, seed) -> dict | None

    swim / fly     wander inside a region (a container's water, the sea, the flight band), heading along the motion
    walk / run     along a path on the ground or on the furniture it stands on (a loop indoors, a line outdoors)
    drive / ride   along a lane of the road, else like walk
    path           an S curve across the ground          drift   slowly along +X, bobbing a little
    orbit          a circle around what it relates to     rotate  spins in place
    bob            up and down                            sway    rocks about its base (plants in the wind)
    fall           drops onto where it rests and bounces  idle    an animal's parts move gently, it stays put

Regions and paths are where the object's CENTRE goes (the Blender side subtracts half the height for the origin);
a region is already shrunk by the object's own half size, so it stays inside while it moves.
"""

from __future__ import annotations

import math
import random

from engine.formats.scene3d.layout import Layout, Placed, Stage, forward_deg, inner_region, top_region

TRAVEL = ("walk", "run", "drive", "ride", "path", "drift", "sequence")   # sequence: compose_landscape.py
ROAMING = ("swim", "fly")
RUN_FACTOR = 2.6


def _r(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, (list, tuple)):
        return [_r(v) for v in value]
    if isinstance(value, dict):
        return {k: _r(v) for k, v in value.items()}
    return value


def shrink(region: dict, half: tuple[float, float, float], margin: float) -> dict:
    """The region the centre of an object of these half sizes may roam (it never touches the walls)."""
    hx, hy, hz = half
    if region["shape"] == "sphere":
        reach = max(hx, hy)
        top = min(region.get("water", region["zmax"]), region["zmax"])
        return {"shape": "sphere", "centre": list(region["centre"]),
                "radius": max(0.0, region["radius"] - reach - margin),
                "zmin": region["zmin"] + hz + margin, "zmax": max(region["zmin"] + hz + margin, top - hz - margin)}
    if region["shape"] == "cylinder":
        top = min(region.get("water", region["zmax"]), region["zmax"])
        return {"shape": "cylinder", "centre": list(region["centre"]),
                "radius": max(0.0, region["radius"] - max(hx, hy) - margin),
                "zmin": region["zmin"] + hz + margin, "zmax": max(region["zmin"] + hz + margin, top - hz - margin)}
    low, high = list(region["min"]), list(region["max"])
    if "water" in region:
        high[2] = min(high[2], region["water"])
    out_low = [low[0] + hx + margin, low[1] + hy + margin, low[2] + hz + margin]
    out_high = [max(out_low[0], high[0] - hx - margin), max(out_low[1], high[1] - hy - margin),
                max(out_low[2], high[2] - hz - margin)]
    return {"shape": "box", "min": out_low, "max": out_high}


def _box(x0, y0, z0, x1, y1, z1) -> dict:
    return {"shape": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}


def _loop(rect, z: float, half: float, rng: random.Random) -> list[list[float]]:
    """A closed oval inside a rectangle (x0, y0, x1, y1), kept half a body from its edges."""
    x0, y0, x1, y1 = rect
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = max(0.05, (x1 - x0) / 2 - half), max(0.05, (y1 - y0) / 2 - half)
    start = rng.uniform(0, 2 * math.pi)
    return [[cx + rx * math.cos(start + 2 * math.pi * k / 24), cy + ry * math.sin(start + 2 * math.pi * k / 24), z]
            for k in range(25)]


def _line(x: float, y: float, z: float, length: float, direction: int = 1) -> list[list[float]]:
    half = max(0.5, length / 2)
    return [[x - direction * half, y, z], [x + direction * half, y, z]]


def motion_for(placed: Placed, motion: str, stage: Stage, layout: Layout, seconds: float, seed: int) -> dict | None:
    """The motion parameters of one placed object (None: it stays still)."""
    item = placed.item
    kind = motion if motion and motion != "none" else item.idle
    if (not kind or kind == "none") and item.group == "animal":
        kind = "idle"
    if not kind or kind == "none":
        return None
    rng = random.Random(f"{seed}:{placed.id}:motion")
    w, d, h = placed.size
    x, y, z = placed.location
    centre = [x, y, z + h / 2]
    ratio = max(w, d, h) / max(item.size)
    speed = item.speed * (ratio ** 0.5 if item.group in ("animal", "person") else 1.0)
    out = {"kind": kind, "forward_deg": forward_deg(item), "phase": rng.uniform(0, 2 * math.pi), "speed": speed,
           "start": centre, "snap": placed.snap}
    support = layout.by_id(placed.support) if placed.support else None
    ref = layout.by_id(placed.ref) if placed.ref else None
    half = (w / 2, d / 2, h / 2)
    if kind == "swim":
        if placed.relation == "in" and support is not None and support.item.inner:
            region = inner_region(support)
            out["region"] = shrink(region, (max(w, d) / 2, max(w, d) / 2, h / 2), 0.04 * max(support.size))
            out["speed"] = speed * min(1.0, 0.6 + ratio)
        elif stage.water:
            x0, y0, z0, x1, y1, z1 = stage.water
            # a whale has room to turn; a goldfish in the sea keeps to a few body lengths (the camera's view)
            span = max(min(2.0, 10.0 * max(w, d, h)), speed * seconds * 0.6, max(w, d))
            side = max(span / 2, max(w, d))
            depth = max(0.6, 4.0 * h)                     # a school keeps roughly to its depth
            out["region"] = shrink(_box(max(x0, x - span), max(y0, y - side), max(z0, centre[2] - depth),
                                        min(x1, x + span), min(y1, y + side), min(z1, centre[2] + depth)),
                                   (max(w, d) / 2,) * 2 + (h / 2,), 0.1)
        else:
            reach = min(1.0, 6.0 * max(w, d, h))         # no water at all (rare: compose gives swimmers a bowl)
            out["region"] = shrink(_box(x - 1.5 * reach, y - reach, z, x + 1.5 * reach, y + reach, z + 2.0 * reach),
                                   (max(w, d) / 2,) * 2 + (h / 2,), 0.05)
    elif kind == "fly":
        if ref is not None and placed.relation in ("above", "around"):
            spread = max(1.0, max(ref.size[0], ref.size[1]))
            low = ref.box[5] + h
            out["region"] = shrink(_box(ref.location[0] - spread, ref.location[1] - spread, low,
                                        ref.location[0] + spread, ref.location[1] + spread, low + spread),
                                   half, 0.05)
        else:
            z0, z1 = stage.fly
            if stage.kind == "room":
                x0, y0, x1, y1 = stage.area
            else:
                reach = max(4.0, min(25.0, speed * seconds * 0.5))
                x0, y0, x1, y1 = x - reach, stage.area[1], x + reach, stage.area[3]
            z0 = min(z0, z)
            out["region"] = shrink(_box(x0, y0, z0, x1, y1, max(z1, z + h)), (max(w, d) / 2,) * 2 + (h / 2,),
                                   0.05)
    elif kind in ("walk", "run", "path"):
        if kind == "run":
            out["speed"] = speed * RUN_FACTOR
        base = z + h / 2
        if support is not None and placed.relation == "on":
            rect, top = top_region(support)
            out["path"], out["loop"] = _loop(rect, top + h / 2, max(w, d) / 2, rng), True
        elif not stage.outdoor:
            x0, y0, x1, y1 = stage.area
            front = (x0 + 0.2, y0 + 0.2, x1 - 0.2, y0 + 0.45 * (y1 - y0))
            out["path"], out["loop"] = _loop(front, base, max(w, d) / 2, rng), True
        elif kind == "path":
            length = max(2.0, out["speed"] * seconds)
            wave = max(0.5, 0.12 * length)
            out["path"] = [[x - length / 2 + length * k / 16, y + wave * math.sin(math.pi * k / 4), base]
                           for k in range(17)]
            out["loop"] = False
        else:
            out["path"], out["loop"] = _line(x, y, base, out["speed"] * seconds), False
    elif kind in ("drive", "ride"):
        base = z + h / 2
        if stage.lanes and support is None and stage.outdoor:
            lane = min(stage.lanes, key=lambda v: abs(v - y))
            direction = 1 if lane <= 0 else -1
            out["path"], out["loop"] = _line(0.0, lane, base, speed * seconds, direction), False
        elif not stage.outdoor:
            out["path"], out["loop"] = _loop(stage.area, base, max(w, d) / 2, rng), True
        else:
            out["path"], out["loop"] = _line(x, y, base, speed * seconds), False
    elif kind == "drift":
        length = speed * seconds
        out["path"], out["loop"] = [[x - length / 2, y, centre[2]], [x + length / 2, y, centre[2]]], False
        out["amp"], out["hz"] = max(0.005, min(0.4, 0.05 * h)), 0.25
    elif kind == "orbit":
        if ref is not None:
            around = [ref.location[0], ref.location[1], ref.location[2] + ref.size[2] / 2]
        else:
            area = stage.area
            around = [(area[0] + area[2]) / 2, (area[1] + area[3]) / 2, centre[2]]
        radius = math.hypot(centre[0] - around[0], centre[1] - around[1])
        if radius < max(w, d):
            radius = max(w, d) * 2.0 + (max(ref.size[0], ref.size[1]) / 2 if ref is not None else 0.5)
        out.update(centre=[around[0], around[1], centre[2]], radius=radius,
                   angle=math.atan2(centre[1] - around[1], centre[0] - around[0]))
    elif kind == "rotate":
        out["rev_s"] = 0.04 if item.group == "space" else 0.2
    elif kind == "bob":
        out["amp"], out["hz"] = max(0.005, min(0.3, 0.08 * h)), 0.45
    elif kind == "sway":
        out["deg"] = 2.5 if h > 2.5 else 7.0
        out["hz"] = 0.25 if h > 2.5 else 0.6
    elif kind == "fall":
        ceiling = stage.ceiling or 1e9
        out["height"] = max(0.3, min(3.0 * h + 0.5, ceiling - z - h - 0.05))
    elif kind == "idle":
        pass
    return _r(out)


def travels(motion: dict | None) -> bool:
    """True when the object goes somewhere along the clip (the camera follows it)."""
    return bool(motion) and motion["kind"] in TRAVEL and not motion.get("loop")
