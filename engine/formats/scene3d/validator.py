"""
The validator of a composed 3D scene: the last stage after composition and before Blender (pure Python, a few
milliseconds). It evaluates where every object is on every frame of the planned motion and checks the physical
invariants; a break is repaired by the rules, else the object is dropped with a note; a scene that still breaks one
is never rendered (InvalidScene, a clear error for the tool's answer).

    validate(stage, layout, motions, caps) -> notes        repairs layout.placed and motions in place
    violations(stage, layout, motions, caps) -> [Violation]
    frame_violation(frame, hero, motion, follow) -> str    the camera's subject outside its frame ("" when inside)
    centres(placed, motion) -> (x0, y0, z0, x1, y1, z1)     the box every frame's centre lies in

Where a thing is on every frame comes from its motion's parameters (motions.py), as the Blender side turns them into
positions (blender_side/kits/compose_motion.track): a swimmer or a flier stays inside its region (track clamps every
frame into it), a walker on its path's polyline, an orbit on its circle, a bob or a fall on its vertical span, the
rest where it stands. So the box of those sets holds the centre on EVERY frame (the tests check it frame by frame).

The invariants, all read from the capabilities table (capabilities.py), never from a name:
    capable      it moves only with a motion its class can do (a container never moves)
    grounded     a thing that lives on the ground rests on its support (the floor, the ground, the top it stands on)
                 on every frame, unless its motion is one that leaves it and it can do it (a ball bouncing)
    on_support   what moves on a top (a cat walking on the table) stays on that top
    in_water     a swimmer moves only inside water: its container's water, or the setting's sea
    in_air       a flier moves above the floor and under the ceiling
    contained    what is `in` a container stays inside it on every frame
    apart        nothing passes through another thing (pairs that rest on, under or inside one another excepted)
    overlap      two still things never share space (the later one is left out)
    dry          what lives on the ground never stands or goes on a landscape's water (a lake, a river) on any frame
                 (stage.wet, landscape.Land); swimmers are in_water, boats on its surface

A sequence (motion kind "sequence", sequence.py: "runs, stops, grazes") is a path like a walk's: every act must be
one the thing can do (its travels by the capabilities table, its still acts graze / drink / look likewise).
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

from engine.formats.scene3d.capabilities import Capability
from engine.formats.scene3d.layout import Layout, Placed, Stage, inner_region, top_region
from engine.formats.scene3d.layout_geometry import box_of, overlaps, spiral

TOLERANCE = 0.01                    # metres
LEAVES_SUPPORT = ("swim", "fly", "bob", "fall", "drift")
PATHS = ("walk", "run", "drive", "ride", "path", "sequence")
REGIONS = ("swim", "fly")
IN_PLACE = ("", "idle", "rotate", "sway")           # motions that keep a thing where it stands


class InvalidScene(ValueError):
    """A scene the validator could not repair: it is never rendered."""


@dataclass(frozen=True)
class Violation:
    id: str
    rule: str
    text: str


def centres(p: Placed, motion: dict | None) -> tuple[float, ...]:
    """The box (x0, y0, z0, x1, y1, z1) that holds the object's centre on every frame (module docstring)."""
    x, y, z = p.location
    cz = z + p.size[2] / 2
    if not motion:
        return (x, y, cz, x, y, cz)
    kind = motion["kind"]
    if kind in REGIONS and motion.get("region"):
        region = motion["region"]
        if region["shape"] == "box":
            return (*region["min"], *region["max"])
        cx, cy, r = region["centre"][0], region["centre"][1], region["radius"]
        return (cx - r, cy - r, region["zmin"], cx + r, cy + r, region["zmax"])
    if kind in PATHS + ("drift",) and motion.get("path"):
        xs, ys, zs = zip(*motion["path"])
        amp = float(motion.get("amp", 0.0)) if kind == "drift" else 0.0
        return (min(xs), min(ys), min(zs) - amp, max(xs), max(ys), max(zs) + amp)
    sx, sy, sz = motion.get("start") or (x, y, cz)
    if kind == "orbit" and motion.get("centre"):
        ox, oy, oz = motion["centre"]
        r = float(motion.get("radius", 0.0))
        return (ox - r, oy - r, oz, ox + r, oy + r, oz)
    if kind == "bob":
        amp = float(motion.get("amp", 0.0))
        return (sx, sy, sz - amp, sx, sy, sz + amp)
    if kind == "fall":
        return (sx, sy, sz, sx, sy, sz + float(motion.get("height", 0.0)))
    return (sx, sy, sz, sx, sy, sz)


def _points(motion: dict | None, p: Placed) -> list[tuple[float, float, float]]:
    """Points along the motion (a path every third of the thing's size, an orbit's circle) for the pass-through
    check."""
    if not motion:
        x, y, z = p.location
        return [(x, y, z + p.size[2] / 2)]
    if motion["kind"] in PATHS and motion.get("path"):
        path = [tuple(v) for v in motion["path"]]
        step = max(0.02, max(p.size[0], p.size[1]) / 3)      # finer than the thing itself: nothing slips between
        out = [path[0]]
        for u, v in zip(path, path[1:]):
            parts = max(1, math.ceil(math.dist(u, v) / step))
            out += [tuple(a + (b - a) * k / parts for a, b in zip(u, v)) for k in range(1, parts + 1)]
        return out
    if motion["kind"] == "orbit" and motion.get("centre"):
        ox, oy, oz = motion["centre"]
        r = float(motion.get("radius", 0.0))
        count = max(24, min(720, math.ceil(2 * math.pi * r / max(0.02, max(p.size[0], p.size[1]) / 3))))
        return [(ox + r * math.cos(2 * math.pi * k / count), oy + r * math.sin(2 * math.pi * k / count), oz)
                for k in range(count)]
    return []


def _rest(p: Placed, layout: Layout, stage: Stage, cap: Capability) -> tuple[float, tuple | None] | None:
    """(the height its bottom must rest at, the top it must stay on or None), None when no rest applies."""
    if not stage.ground or p.relation == "in" or p.snap or cap.lives in ("air", "water", "wall") or \
            (cap.lives == "surface" and stage.surface is not None):
        return None
    if p.relation == "above" and p.ref and layout.by_id(p.ref) is not None:
        rect, top = top_region(layout.by_id(p.ref))
        return top, rect
    support = layout.by_id(p.support) if p.support else None
    if support is not None:
        if support.relation == "in":
            return None
        rect, top = top_region(support)
        return top, (rect if p.relation in ("on", "scattered") else None)
    return 0.0, (stage.area if stage.walls and not stage.outdoor else None)    # indoors: inside the room


def _within(box, rect) -> bool:
    return rect is None or (box[0] >= rect[0] - TOLERANCE and box[1] >= rect[1] - TOLERANCE and
                            box[3] <= rect[2] + TOLERANCE and box[4] <= rect[3] + TOLERANCE)


def _water_box(p: Placed, layout: Layout, stage: Stage) -> tuple | None:
    """Where the swimmer's centre may be: its container's water (under the surface), else the setting's sea."""
    support = layout.by_id(p.support) if p.support else None
    if p.relation == "in" and support is not None:
        inner = inner_region(support)
        if not inner or "water" not in inner:
            return None
        if inner["shape"] == "box":
            low, high = inner["min"], inner["max"]
        else:
            cx, cy, r = inner["centre"][0], inner["centre"][1], inner["radius"]
            low, high = (cx - r, cy - r, inner["zmin"]), (cx + r, cy + r, inner["zmax"])
        return (low[0], low[1], low[2], high[0], high[1], min(high[2], inner["water"]))
    if stage.water:
        return tuple(stage.water)
    return None


def _contained(box, p: Placed, layout: Layout) -> bool:
    support = layout.by_id(p.support) if p.support else None
    inner = inner_region(support) if support is not None else None
    if not inner:
        return True
    if inner["shape"] == "box":
        low, high = inner["min"], inner["max"]
    else:
        cx, cy, r = inner["centre"][0], inner["centre"][1], inner["radius"]
        low, high = (cx - r, cy - r, inner["zmin"]), (cx + r, cy + r, inner["zmax"])
    return all(low[i] - TOLERANCE <= box[i] and box[i + 3] <= high[i] + TOLERANCE for i in range(3))


def _rests_on(a: Placed, b: Placed, layout: Layout) -> bool:
    """Whether `a` rests on or inside `b`, directly or through what it stands in (the apple in the jar on the chair:
    the chair's box, back included, holds the jar and the apple both)."""
    seen, at = set(), a
    while at is not None and at.support and at.support not in seen:
        if at.support == b.id:
            return True
        seen.add(at.support)
        at = layout.by_id(at.support)
    return False


def _related(a: Placed, b: Placed, layout: Layout) -> bool:
    """Pairs allowed to share space: one rests on or inside the other (or on what rests there), is under or above
    it, or both are inside the same container (a school of fish)."""
    if _rests_on(a, b, layout) or _rests_on(b, a, layout):
        return True
    if (a.ref == b.id and a.relation in ("under", "above")) or (b.ref == a.id and b.relation in ("under", "above")):
        return True
    return a.relation == "in" and b.relation == "in" and a.support == b.support


def _object(p: Placed, stage: Stage, layout: Layout, motions: dict, caps: dict, roaming: set) -> list[Violation]:
    """The broken invariants of one object and its motion."""
    out: list[Violation] = []
    cap, motion = caps[p.id], motions.get(p.id)
    kind = motion["kind"] if motion else ""
    acts = [a["action"] for a in motion.get("acts") or ()] if kind == "sequence" else [kind]
    unable = next((act for act in acts if act and act not in ("idle", "stop") and not cap.can(act)), None)
    if unable:
        return [Violation(p.id, "capable", f"{p.key}: cannot {unable}")]
    span = centres(p, motion)
    half = (p.size[0] / 2, p.size[1] / 2, p.size[2] / 2)
    body = (span[0] - half[0], span[1] - half[1], span[2] - half[2],
            span[3] + half[0], span[4] + half[1], span[5] + half[2])
    if kind == "swim":
        water = _water_box(p, layout, stage)
        if water is None or not all(water[i] - TOLERANCE <= span[i] and span[i + 3] <= water[i + 3] + TOLERANCE
                                    for i in range(3)):
            out.append(Violation(p.id, "in_water", f"{p.key}: no water to swim in"))
    if kind == "fly" and (body[2] < -TOLERANCE or (stage.ceiling and body[5] > stage.ceiling + TOLERANCE)):
        out.append(Violation(p.id, "in_air", f"{p.key}: would fly through the floor or the ceiling"))
    if p.relation == "in" and kind != "swim" and not _contained(body, p, layout):
        out.append(Violation(p.id, "contained", f"{p.key}: would leave its container"))
    rest = None if kind in LEAVES_SUPPORT else _rest(p, layout, stage, cap)
    if rest is not None:
        level, rect = rest
        bottom = (span[2] - half[2], span[5] - half[2])
        if abs(bottom[0] - level) > TOLERANCE or abs(bottom[1] - level) > TOLERANCE:
            out.append(Violation(p.id, "grounded", f"{p.key}: not resting on its support"))
        elif kind and not _within(span, rect):
            out.append(Violation(p.id, "on_support", f"{p.key}: its {kind} would leave what it stands on"))
    if stage.wet is not None and cap.lives == "ground" and p.relation != "in" and kind not in LEAVES_SUPPORT:
        reach = max(p.size[0], p.size[1]) / 2
        spots = _points(motion, p) if kind in PATHS + ("orbit",) else [(span[0], span[1], 0.0), (span[3], span[4], 0.0)]
        if any(stage.wet.wet(x, y, reach) for x, y, _z in spots):
            out.append(Violation(p.id, "dry", f"{p.key}: would stand on the water"))
    if kind in PATHS + ("orbit",):
        reach = (max(p.size[0], p.size[1]),) * 2 + (p.size[2],)     # it turns along its way: any heading
        boxes = [box_of((x, y, z - half[2]), reach) for x, y, z in _points(motion, p)]
        swept = (min(b[0] for b in boxes), min(b[1] for b in boxes), min(b[2] for b in boxes),
                 max(b[3] for b in boxes), max(b[4] for b in boxes), max(b[5] for b in boxes))
        for other in layout.placed:
            if other.id == p.id or other.id in roaming or _related(p, other, layout):
                continue
            box = other.box
            if overlaps(swept, box) and any(overlaps(b, box) for b in boxes):
                out.append(Violation(p.id, "apart", f"{p.key}: its {kind} would pass through the {other.key}"))
                break
    return out


def violations(stage: Stage, layout: Layout, motions: dict, caps: dict) -> list[Violation]:
    """Every broken invariant (module docstring); caps: placed id -> Capability."""
    out: list[Violation] = []
    roaming = {p.id for p in layout.placed if (motions.get(p.id) or {}).get("kind") in REGIONS}
    for p in layout.placed:
        out += _object(p, stage, layout, motions, caps, roaming)
    seen: list[Placed] = []
    still = {p.id for p in layout.placed if (motions.get(p.id) or {}).get("kind", "") in IN_PLACE}
    for p in layout.placed:                           # still things never share space with what they do not rest on
        if p.id not in still:
            continue
        for other in seen:
            if not _related(p, other, layout) and overlaps(p.box, other.box):
                out.append(Violation(p.id, "overlap", f"{p.key}: inside the {other.key}"))
                break
        seen.append(p)
    return out


def _other_ways(p: Placed, motion: dict):
    """
    The same motion on another way clear of the obstacle: a loop made smaller round free spots near where the thing
    stands (a dog in a room with a table), a line moved aside (a horse crossing the meadow passes the cows).
    """
    path = motion["path"]
    step = max(0.3, max(p.size[0], p.size[1]))
    if not motion.get("loop"):
        for k in (1, -1, 2, -2, 3, -3, 4, -4):
            yield {**motion, "path": [[x, round(y + k * step, 4), z] for x, y, z in path]}
        return
    cx = sum(v[0] for v in path) / len(path)
    cy = sum(v[1] for v in path) / len(path)
    for k in (0.5, 0.3):
        for x, y in spiral(p.location[0], p.location[1], step, rings=3):
            yield {**motion, "path": [[round(x + (px - cx) * k, 4), round(y + (py - cy) * k, 4), z]
                                      for px, py, z in path]}


def _repair(v: Violation, stage: Stage, layout: Layout, motions: dict, caps: dict) -> str:
    p = layout.by_id(v.id)
    motion = motions.get(v.id)
    if v.rule == "dry" and not motion and stage.wet is not None:     # put down on the nearest dry ground
        index = layout.placed.index(p)
        reach = max(p.size[0], p.size[1]) / 2 + 0.3
        for x, y in spiral(p.location[0], p.location[1], max(0.5, reach), rings=40):
            if not stage.wet.wet(x, y, reach):
                layout.placed[index] = dataclasses.replace(p, location=(round(x, 4), round(y, 4), p.location[2]))
                return f"{p.key}: moved off the water"
    if motion and v.rule in ("apart", "on_support", "dry") and motion.get("path"):
        roaming = {q.id for q in layout.placed if (motions.get(q.id) or {}).get("kind") in REGIONS}
        for other in _other_ways(p, motion):
            motions[v.id] = other
            if not _object(p, stage, layout, motions, caps, roaming):
                return f"{v.text}: it goes another way"
    if motion and v.rule != "grounded":
        motions[v.id] = None
        return f"{v.text}: kept still"
    if v.rule == "grounded" and not motion:
        rest = _rest(p, layout, stage, caps[p.id])
        if rest is not None:
            index = layout.placed.index(p)
            location = (p.location[0], p.location[1], round(rest[0], 4))
            if p.relation == "above" and layout.by_id(p.ref) is not None:
                layout.placed[index] = dataclasses.replace(p, location=location, relation="on", support=p.ref)
            else:
                layout.placed[index] = dataclasses.replace(p, location=location)
            _carry(p.id, location[2] - p.location[2], layout, motions)
            return f"{p.key}: it cannot float, put down on its support"
    if v.rule == "grounded" and motion:
        motions[v.id] = None
        return f"{v.text}: kept still"
    _drop(p, layout, motions, caps)
    return f"{v.text}: left out"


def _shifted(motion: dict, dz: float) -> dict:
    """A motion moved up or down by dz: its start, its path, its roaming region."""
    out = dict(motion)
    if out.get("start"):
        out["start"] = [*out["start"][:2], round(out["start"][2] + dz, 4)]
    if out.get("path"):
        out["path"] = [[*point[:2], round(point[2] + dz, 4)] for point in out["path"]]
    region = out.get("region")
    if isinstance(region, dict):
        region = dict(region)
        for key in ("min", "max", "centre"):
            if key in region:
                region[key] = [*region[key][:2], region[key][2] + dz]
        for key in ("zmin", "zmax", "water"):
            if key in region:
                region[key] = region[key] + dz
        out["region"] = region
    return out


def _carry(moved: str, dz: float, layout: Layout, motions: dict) -> None:
    """What rests on or swims in a thing that was moved up or down goes with it (a goldfish with its bowl)."""
    if abs(dz) < 1e-9:
        return
    carried = {moved}
    for _round in range(len(layout.placed)):
        more = False
        for index, q in enumerate(layout.placed):
            if q.id in carried or q.support not in carried:
                continue
            carried.add(q.id)
            more = True
            layout.placed[index] = dataclasses.replace(q, location=(q.location[0], q.location[1],
                                                                     round(q.location[2] + dz, 4)))
            if motions.get(q.id):
                motions[q.id] = _shifted(motions[q.id], dz)
        if not more:
            return


def _drop(p: Placed, layout: Layout, motions: dict, caps: dict) -> None:
    """The object out of the scene, with what rests on it or in it."""
    gone = {p.id}
    for other in layout.placed:
        if other.support in gone or other.ref in gone and other.relation in ("in", "on", "above"):
            gone.add(other.id)
    layout.placed[:] = [q for q in layout.placed if q.id not in gone]
    for ident in gone:
        motions.pop(ident, None)
        caps.pop(ident, None)


def validate(stage: Stage, layout: Layout, motions: dict, caps: dict) -> list[str]:
    """The invariants checked and repaired in place (module docstring); InvalidScene when a break remains."""
    notes: list[str] = []
    for _round in range(12):
        found = violations(stage, layout, motions, caps)
        if not found:
            return notes
        found.sort(key=lambda v: v.rule != "overlap")       # a thing inside another goes first: then motions
        if found[0].rule == "overlap":
            found = [v for v in found if v.rule == "overlap"]
        done: set[str] = set()
        for v in found:
            if v.id in done or layout.by_id(v.id) is None:
                continue
            done.add(v.id)
            notes.append(_repair(v, stage, layout, motions, caps))
    left = violations(stage, layout, motions, caps)
    if left:
        raise InvalidScene("the scene breaks the physics checks: " + "; ".join(v.text for v in left[:4]))
    return notes


def subject_box(hero: Placed, motion: dict | None, follow: bool) -> list[float]:
    """
    What of the camera's subject its frame must hold: its body on every frame, or where it starts when the camera
    follows it or it roams the open sea or sky (the shot keeps a view its size, compose_shot._roam_box).
    """
    span = centres(hero, motion)
    if follow or (motion and motion.get("kind") in REGIONS and hero.relation != "in"):
        x, y, z = motion.get("start") or span[:3]
        span = (x, y, z, x, y, z)
    half = (hero.size[0] / 2, hero.size[1] / 2, hero.size[2] / 2)
    return [span[i] - half[i] for i in range(3)] + [span[i + 3] + half[i] for i in range(3)]


def frame_violation(frame, hero: Placed | None, motion: dict | None, follow: bool = False) -> str:
    """The camera's subject outside the shot's frame box: what is wrong ("" when it is inside)."""
    if hero is None or not frame:
        return ""
    body = subject_box(hero, motion, follow)
    if all(frame[i] - TOLERANCE <= body[i] and body[i + 3] <= frame[i + 3] + TOLERANCE for i in range(3)):
        return ""
    return f"the {hero.key} is outside the camera's frame"
