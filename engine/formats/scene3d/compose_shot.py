"""
The general composer's camera, engine side (pure Python): which object the shot is about (the hero), what of the
scene its frame must hold (the goldfish's bowl and the table round it, a cat and its sofa, a shark's stretch of sea),
and the shot's parameters for the shot kit (blender_side/kits/shot.py, shot_math.py, framing.py: docs/SCENE3D.md,
"Director's framing"). Moved out of compose.py unchanged; compose.compose_steps calls hero(), shot() and framed().
"""

from __future__ import annotations

import math

from engine.formats.scene3d.layout import Layout, Placed, Stage
from engine.formats.scene3d.motions import ROAMING, travels
from engine.formats.scene3d.spec import SceneSpec
from engine.formats.scene3d.validator import InvalidScene, frame_violation, subject_box

SMALL_HERO = 0.5                             # metres: a hero this small is framed with what holds it, whatever the shot
SMALL_VIEW = 8.0                             # a small roamer's view: at most this many body lengths (2 m at most)
UNDERWATER_CEILING = 7.5                     # under the setting kit's water surface (8 m)
LANDSCAPE_ELEVATION = 6.0                    # degrees: a landscape's tracking shot, near eye level
LANDSCAPE_VIEW = 2.2                         # a landscape's shot holds this many times its hero's size
# a landscape's follow shot (blender_side/kits/shot_follow.py): the hero's share of the frame's height when it opens
# (the place first), while it follows, and when the hero has stopped (the place it reached); the long lens; where the
# hero's middle sits in the frame and the room ahead of it
LANDSCAPE = {"open": 0.12, "follow": 0.3, "rest": 0.24, "open_s": 3.0, "ease_s": 2.5, "lens_mm": 55.0,
             "frame_y": -0.22, "rest_frame_y": -0.34, "lead": 0.1}
# the follow shot's shares by the shot asked (a wide or aerial follow shows more of the place, never a speck: live
# 2026-12-17 a "wide" follow of a horse in a forest went to the general framing of a 28 m box, the camera 88 m away
# and 33 m up, the horse 3.5 % of the frame's height for 20 s); aerial: the camera higher (eye_x times the eye)
FOLLOW_SHOTS = {"wide": {"follow": 0.25, "rest": 0.22}, "aerial": {"open": 0.1, "follow": 0.2, "rest": 0.18,
                                                                  "eye_x": 2.5}}
# a landscape's shots that do not follow: the camera's angle above the subject (the horizon and the mountains seen)
LANDSCAPE_ELEVATIONS = {"wide": 8.0, "aerial": 14.0}
REST_RISE = (2.6, 4.5)                       # once the hero has stopped the camera rises this many times, at most (m)
OPENING_SHARE = 0.16                         # of the clip at most: the wide opening
EYE = (0.35, 0.85, 1.6)                      # the camera's height: at least, of the hero's height, at most (metres)


def hero(spec: SceneSpec, layout: Layout, motions: dict) -> Placed | None:
    """The object the camera is about: the first one that moves somewhere, else the first that moves, else first."""
    firsts = [layout.of_entry(i)[0] for i in range(len(spec.objects)) if layout.of_entry(i)]
    for test in (lambda p: travels(motions[p.id]),
                 lambda p: motions[p.id] and motions[p.id]["kind"] in ROAMING + ("orbit", "fall"),
                 lambda p: p.item.group == "animal",
                 lambda p: p.item.group not in ("building", "sky", "plant")):
        found = next((p for p in firsts if test(p)), None)
        if found is not None:
            return found
    return firsts[0] if firsts else None


def _union(boxes) -> list[float]:
    boxes = list(boxes)
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), min(b[2] for b in boxes),
            max(b[3] for b in boxes), max(b[4] for b in boxes), max(b[5] for b in boxes)]


def _frame_box(hero: Placed, layout: Layout, join: bool = True) -> list[float]:
    """
    What a shot of the hero keeps in view. A small thing in a container: the container and a slab of the top it
    stands on (the goldfish's bowl and the table round it). A thing resting on something of comparable size (a cat on
    a sofa): all of it. Then what is placed relative to anything in view (the lamp by the sofa, the cup on the box
    next to the ball) and the free-standing objects of the scene join, while the view stays at most three times its
    first size (not when the camera follows the hero: it frames the hero alone); scattered things, the sky and the
    hero's own supports stay out.
    """
    boxes = [hero.box]
    inside = set()
    holder = layout.by_id(hero.support) if hero.support else None
    chain = set()
    if holder is not None and hero.relation == "in":
        boxes = [holder.box]
        inside.add(holder.id)
        chain.add(holder.id)
        holder = layout.by_id(holder.support) if holder.support else None
        slab = 0.15
    else:
        slab = 0.5 if holder is not None and _largest(hero.box) >= 0.25 * _largest(holder.box) else 0.15
    if holder is not None:
        chain.add(holder.id)
        x0, y0, z0, x1, y1, z1 = holder.box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if slab >= 0.5:
            boxes.append(holder.box)
            inside.add(holder.id)
        else:
            # the slab is at most a little wider than what stands on it: a long table does not shrink the bowl
            # and it lies round that thing, on the top
            reach = 0.6 * _largest(boxes[0])
            hx, hy = min((x1 - x0) * slab, reach), min((y1 - y0) * slab, reach)
            bx, by = (boxes[0][0] + boxes[0][3]) / 2, (boxes[0][1] + boxes[0][4]) / 2
            cx, cy = min(x1 - hx, max(x0 + hx, bx)), min(y1 - hy, max(y0 + hy, by))
            boxes.append((cx - hx, cy - hy, z1 - 0.02, cx + hx, cy + hy, z1))
    same = [p for p in layout.of_entry(hero.entry)] if hero.relation != "in" else [hero]
    boxes += [p.box for p in same]
    inside |= {p.id for p in same}
    frame = _union(boxes)
    limit = max(3.0 * _largest(frame), _largest(frame) + 1.2)
    for _ in range(3 if join else 0):
        grew = False
        for other in layout.placed:
            if other.id in inside or other.id in chain or other.relation == "scattered" or \
                    other.item.group in ("sky", "building"):
                continue
            related = other.ref in inside or other.support in inside or other.relation == ""
            if not related or (other.relation == "" and other.support in chain):
                continue
            grown = _union([frame, other.box])
            if _largest(grown) <= limit:
                frame, grew = grown, True
                inside.add(other.id)
        if not grew:
            break
    return [round(v, 4) for v in frame]


def _roam_box(motion: dict | None, hero: Placed) -> tuple | None:
    """
    The box a swimmer or flier wanders in (its region plus half its size, at most three times its own size about the
    region's middle: a shark in the open sea stays big enough to see), None when it does not roam.
    """
    if not motion or motion.get("kind") not in ROAMING or not motion.get("region"):
        return None
    region = motion["region"]
    w, d, h = hero.size
    reach = max(w, d) / 2
    if region.get("shape") == "box":
        (x0, y0, z0), (x1, y1, z1) = region["min"], region["max"]
    else:
        cx, cy = region["centre"][0], region["centre"][1]
        r = region["radius"]
        x0, y0, z0, x1, y1, z1 = cx - r, cy - r, region["zmin"], cx + r, cy + r, region["zmax"]
    low, high = (x0 - reach, y0 - reach, z0 - h / 2), (x1 + reach, y1 + reach, z1 + h / 2)
    size = max(w, d, h)
    half = max(3.0 * size, min(2.0, SMALL_VIEW * size)) / 2     # a goldfish is not lost in two metres of air
    mids = [(a + b) / 2 for a, b in zip(low, high)]
    return (*[max(a, m - half) for a, m in zip(low, mids)], *[min(b, m + half) for b, m in zip(high, mids)])


def _holders(hero: Placed, layout: Layout) -> list:
    """The boxes of what holds the hero, down to the floor (the bowl, the table under it)."""
    boxes, seen = [], set()
    holder = layout.by_id(hero.support) if hero.support else None
    while holder is not None and holder.id not in seen:
        seen.add(holder.id)
        boxes.append(holder.box)
        holder = layout.by_id(holder.support) if holder.support else None
    return boxes


def _within(box, around, size: float) -> list[float]:
    """The box cut to at most `size` on every side, about the middle of `around` (which it keeps whole)."""
    out = list(box)
    for axis in range(3):
        mid = (around[axis] + around[axis + 3]) / 2
        half = max(size / 2, (around[axis + 3] - around[axis]) / 2)
        out[axis], out[axis + 3] = max(box[axis], mid - half), min(box[axis + 3], mid + half)
    return out


def _grown(box, factor: float) -> list[float]:
    """The box grown about its middle to `factor` times its largest side on every axis (at least its own)."""
    side = factor * _largest(box)
    mids = [(box[i] + box[i + 3]) / 2 for i in range(3)]
    half = [max(side / 2, (box[i + 3] - box[i]) / 2) for i in range(3)]
    return [mids[0] - half[0], mids[1] - half[1], max(box[2], mids[2] - half[2]), mids[0] + half[0],
            mids[1] + half[1], mids[2] + half[2]]


def _largest(box) -> float:
    return max(box[3] - box[0], box[4] - box[1], box[5] - box[2])


def _focus_box(hero: Placed, layout: Layout, motions: dict) -> list[float] | None:
    """What a small hero's shot is about: the container it is in (the goldfish's bowl), or the hero itself when it
    stays where it is; None for a small thing that roams the room."""
    holder = layout.by_id(hero.support) if hero.support else None
    if hero.relation == "in" and holder is not None:
        return [round(v, 4) for v in holder.box]
    motion = motions.get(hero.id) or {}
    return None if motion.get("kind") in ROAMING else [round(v, 4) for v in hero.box]


def shot(spec: SceneSpec, stage: Stage, layout: Layout, hero: Placed | None, motions: dict) -> dict:
    shot, move = spec.camera.shot, spec.camera.move
    follow = bool(hero is not None and travels(motions.get(hero.id)))
    if move == "auto":
        move = "orbit" if shot == "orbit" else ("follow" if follow else "push_in")
    scene_boxes = [p.box for p in layout.placed if p.item.group not in ("sky",)
                   and not (p.item.group == "building" and stage.outdoor)]
    if not scene_boxes:
        x0, y0, x1, y1 = stage.area
        scene_boxes = [(x0, y0, 0.0, x1, y1, 1.5)]
    frame = _frame_box(hero, layout, join=not follow) if hero is not None else _union(scene_boxes)
    if follow:                              # the camera follows: the frame is about the hero where it starts
        start = (motions.get(hero.id) or {}).get("start")
        if start:
            dx, dy = start[0] - hero.location[0], start[1] - hero.location[1]
            frame = [frame[0] + dx, frame[1] + dy, frame[2], frame[3] + dx, frame[4] + dy, frame[5]]
    if stage.wet is not None and hero is not None:     # a landscape: the shot breathes, the place is half the story
        frame = [round(v, 4) for v in _within(_grown(frame, LANDSCAPE_VIEW), frame, 1e9)]
    roam = _roam_box(motions.get(hero.id), hero) if hero is not None and hero.relation != "in" else None
    if roam is not None:                    # a shark wandering the sea stays in view, not only where it starts
        frame = [round(v, 4) for v in _union([tuple(frame), roam])]
    if shot in ("wide", "aerial") and scene_boxes:
        if hero is not None and max(hero.size) < SMALL_HERO:  # a goldfish: its bowl and the table, not the room
            wide = _union([tuple(frame)] + _holders(hero, layout))
            frame = [round(v, 4) for v in _within(wide, frame, 1.5 * _largest(frame))]
        else:
            frame = [round(v, 4) for v in _union(scene_boxes + [tuple(frame)])]
    params = {"shot": shot, "move": move, "subject": hero.id if (hero is not None and follow) else "",
              "frame": frame, "outdoor": stage.outdoor, "kind": stage.kind,
              "speed_mps": round(float((motions.get(hero.id) or {}).get("speed", 0.0)) if hero else 0.0, 3)}
    if stage.wet is not None and shot != "low":         # near eye level: the horizon and the mountains in view
        params["elevation_deg"] = LANDSCAPE_ELEVATIONS.get(shot, LANDSCAPE_ELEVATION)
    if stage.wet is not None and follow:                # every shot of a travelling hero in a landscape follows it
        params["hero"] = follow_plan(hero, spec.seconds, shot)
    if stage.view != 1:
        params["view"] = stage.view
    if stage.walls and stage.kind == "room":
        params["walls"] = list(stage.walls)
        params["ceiling"] = stage.ceiling
    elif stage.kind == "underwater" and stage.water:    # the camera stays in the water, under the surface (z 8)
        x0, y0, _z0, x1, y1, _z1 = stage.water
        params["walls"], params["ceiling"] = [x0 - 8.0, y0 - 8.0, x1 + 8.0, y1 + 8.0], UNDERWATER_CEILING
    size = max(frame[3] - frame[0], frame[4] - frame[1], frame[5] - frame[2])
    params["size_m"] = round(max(0.05, size), 4)
    small = hero is not None and max(hero.size) < SMALL_HERO
    params["lens_mm"] = 50.0 if size < 0.6 or small else (40.0 if size < 4 else 32.0)
    focus = _focus_box(hero, layout, motions) if small and not follow else None
    if focus:                       # the director's framing: the camera comes close on it (blender_side framing.py)
        params["focus"] = focus
    if math.isnan(params["size_m"]):
        params["size_m"] = 1.0
    return params


def follow_plan(hero: Placed, seconds: float, shot: str = "tracking") -> dict:
    """A landscape's follow shot for this hero (LANDSCAPE, with the shot's own shares: FOLLOW_SHOTS): its size, the
    camera's eye height (about its own, so a rabbit is seen at a rabbit's height), how far the camera may stand (the
    side the land keeps open)."""
    from engine.formats.scene3d.landscape import CAMERA_BAND, CAMERA_ROOM

    w, d, h = hero.size
    low, share, high = EYE
    own = dict(FOLLOW_SHOTS.get(shot) or {})
    eye = min(high, max(low, share * h)) * float(own.pop("eye_x", 1.0))
    return {**LANDSCAPE, **own, "height": round(h, 4), "length": round(max(w, d), 4),
            "open_s": round(min(LANDSCAPE["open_s"], OPENING_SHARE * seconds), 3),
            "eye_m": round(eye, 3), "rest_eye_m": round(min(REST_RISE[1], REST_RISE[0] * eye), 3),
            "max_m": CAMERA_BAND - CAMERA_ROOM}


def framed(params: dict, hero: Placed | None, motions: dict) -> dict:
    """The shot whose frame holds its subject (validator.frame_violation): grown to it if not, else refused."""
    follow = bool(params.get("subject"))
    motion = motions.get(hero.id) if hero is not None else None
    if hero is None or not frame_violation(params["frame"], hero, motion, follow):
        return params
    body = subject_box(hero, motion, follow)
    frame = [round(v, 4) for v in _union([tuple(params["frame"]), tuple(body)])]
    params = {**params, "frame": frame, "size_m": round(max(0.05, _largest(frame)), 4)}
    problem = frame_violation(frame, hero, motion, follow)
    if problem:
        raise InvalidScene(problem)
    return params
