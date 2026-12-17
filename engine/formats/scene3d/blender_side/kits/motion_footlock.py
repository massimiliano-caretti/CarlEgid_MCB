"""
Foot locking (pure Python): a planted foot does not slide, even where the recorded clip lets it drift.

After the time warp a few centimetres of drift are left where the clip itself is inconsistent (in double support
the two feet of a walk move at different speeds; a heel strike moves slower than the forefoot). For every unbroken
run of samples in which a sole point carries its foot, the point is pinned to one place on the ground (moving
backwards at exactly the ground speed in the in-place loop) and the leg is solved with an analytic two-bone IK
(thigh and calf turn, the knee stays in its own plane, the foot keeps its world orientation so the sole stays flat).

Before that, limit_crouch raises the pelvis where a stylised clip sinks too deep on the planted leg (game runs bend
the knee 70 degrees and more at mid-stance; distance runners about 40): the lock then straightens the leg.
"""

from __future__ import annotations

import math

from .motion_gait import anchor_runs, contact_labels, soles
from .motion_math import Vec, q_between, q_mul, q_rotate, v_add, v_dot, v_len, v_scale, v_sub, v_unit
from .motion_retarget import Cycle, TargetRest, forward_points


def _leg_points(target: TargetRest, side: str) -> dict[str, tuple[str, Vec]]:
    bones = target.by_name()
    thigh, calf, foot = bones[f"thigh_{side}"], bones[f"calf_{side}"], bones[f"foot_{side}"]
    return {"hip": (thigh.name, thigh.head), "knee": (calf.name, calf.head), "ankle": (foot.name, foot.head)}


def solve_two_bone(hip: Vec, knee: Vec, ankle: Vec, goal: Vec) -> tuple[Vec, Vec]:
    """New (knee, ankle) with the bone lengths kept, the ankle as close to goal as the leg reaches, and the knee in
    the plane of the current bend (pole = where the knee points now, else forward -Y)."""
    upper, lower = v_len(v_sub(knee, hip)), v_len(v_sub(ankle, knee))
    reach = v_sub(goal, hip)
    distance = max(abs(upper - lower) + 1e-4, min(upper + lower - 1e-4, v_len(reach)))
    axis = v_unit(reach)
    old_axis = v_unit(v_sub(ankle, hip))                   # where the knee points now, off the current hip-ankle line
    bend = v_sub(v_sub(knee, hip), v_scale(old_axis, v_dot(v_sub(knee, hip), old_axis)))
    if v_len(bend) < 1e-5:
        bend = (0.0, -1.0, 0.0)
    bend = v_sub(bend, v_scale(axis, v_dot(bend, axis)))  # ... kept perpendicular to the new line
    pole = v_unit(bend)
    cos_a = (upper * upper + distance * distance - lower * lower) / (2.0 * upper * distance)
    a = math.acos(max(-1.0, min(1.0, cos_a)))
    new_knee = v_add(hip, v_add(v_scale(axis, upper * math.cos(a)), v_scale(pole, upper * math.sin(a))))
    return new_knee, v_add(hip, v_scale(axis, distance))


def limit_crouch(target: TargetRest, cycle: Cycle, ratio: float, reach: float = 0.975) -> tuple[Cycle, float]:
    """The pelvis raised where the planted leg's hip-to-ankle distance is under `ratio` of the leg's length (0.93:
    about 43 degrees of knee bend for a run), never past `reach` of it (the leg must still get to the ground);
    the raise is blended through the flight samples and smoothed round the loop, so the hips move without jerks.
    Returns the cycle and the largest raise (metres)."""
    labels = contact_labels(target, cycle)
    n = len(labels)
    planted = [i for i, t in enumerate(labels) if t]
    if not planted:
        return cycle, 0.0
    bones = target.by_name()
    points = {f"{k}_{s}": v for s in ("l", "r") for k, v in _leg_points(target, s).items()}
    length = {s: v_len(v_sub(bones[f"calf_{s}"].head, bones[f"thigh_{s}"].head))
              + v_len(v_sub(bones[f"foot_{s}"].head, bones[f"calf_{s}"].head)) for s in ("l", "r")}
    want, cap = [0.0] * n, [math.inf] * n
    for i in planted:
        where = forward_points(target, cycle.rotations[i], cycle.pelvis[i], points)
        for side in {label[-1] for label in labels[i]}:
            hip, ankle = where[f"hip_{side}"], where[f"ankle_{side}"]
            flat = math.hypot(hip[0] - ankle[0], hip[1] - ankle[1])
            height = hip[2] - ankle[2]

            def lift(k: float) -> float:
                top = k * length[side]
                return math.sqrt(top * top - flat * flat) - height if flat < top else -height
            want[i] = max(want[i], lift(ratio))
            cap[i] = min(cap[i], lift(reach))
    for i in range(n):
        if not labels[i]:
            before = max((a for a in planted if a < i), default=planted[-1] - n)
            after = min((a for a in planted if a > i), default=planted[0] + n)
            w = 0.5 - 0.5 * math.cos(math.pi * (i - before) / (after - before))
            want[i] = want[before % n] * (1.0 - w) + want[after % n] * w
    raise_by = [max(0.0, min(w, c)) for w, c in zip(want, cap)]
    width = max(1, round(n / 16))                          # about an eighth of a step each side
    for _ in range(2):
        raise_by = [sum(raise_by[(i + k) % n] * (width + 1 - abs(k)) for k in range(-width, width + 1))
                    / (width + 1) ** 2 for i in range(n)]
        raise_by = [min(r, c) for r, c in zip(raise_by, cap)]
    if max(raise_by) <= 0.0:
        return cycle, 0.0
    pelvis = [(p[0], p[1], p[2] + max(0.0, dz)) for p, dz in zip(cycle.pelvis, raise_by)]
    return Cycle(cycle.name, cycle.duration, cycle.rotations, pelvis, cycle.notes, list(cycle.contacts)), max(raise_by)


def lock_feet(target: TargetRest, cycle: Cycle, speed: float) -> tuple[Cycle, float]:
    """The cycle with planted points pinned (see the module doc) and the largest correction applied (metres)."""
    found, labels = soles(target, cycle), contact_labels(target, cycle)
    n, dt = len(found), cycle.duration / len(found)
    goals: dict[int, dict[str, tuple[str, Vec]]] = {}
    for label, steps in anchor_runs(found, labels, dt, shortest=1):      # a lone toe-off sample is pinned too
        world = [(found[s % n][label][0], found[s % n][label][1] - speed * s * dt) for s in steps]
        x = sum(p[0] for p in world) / len(world)
        y = sum(p[1] for p in world) / len(world)
        side = label[-1]
        for s in steps:
            here = found[s % n]
            lowest = min(v[2] for k, v in here.items() if k.endswith(side))
            z = here[label][2] - lowest                   # the foot's lowest point lands on z = 0, never under it
            goals.setdefault(s % n, {})[side] = (label, (x, y + speed * s * dt, z))
    if not goals:
        return cycle, 0.0
    points = {f"{k}_{s}": v for s in ("l", "r") for k, v in _leg_points(target, s).items()}
    rotations, worst = [], 0.0
    for i, world in enumerate(cycle.rotations):
        if i not in goals:
            rotations.append(world)
            continue
        new = dict(world)
        where = forward_points(target, world, cycle.pelvis[i], points)
        for side, (label, goal) in goals[i].items():
            shift = v_sub(goal, found[i][label])
            if v_len(shift) < 1e-5:
                continue
            hip, knee, ankle = where[f"hip_{side}"], where[f"knee_{side}"], where[f"ankle_{side}"]
            new_knee, new_ankle = solve_two_bone(hip, knee, ankle, v_add(ankle, shift))
            turn_thigh = q_between(v_sub(knee, hip), v_sub(new_knee, hip))
            moved_shin = q_rotate(turn_thigh, v_sub(ankle, knee))
            turn_calf = q_mul(q_between(moved_shin, v_sub(new_ankle, new_knee)), turn_thigh)
            new[f"thigh_{side}"] = q_mul(turn_thigh, world[f"thigh_{side}"])
            new[f"calf_{side}"] = q_mul(turn_calf, world[f"calf_{side}"])
            worst = max(worst, v_len(shift))
        rotations.append(new)
    locked = Cycle(cycle.name, cycle.duration, rotations, cycle.pelvis, cycle.notes + ["feet locked"],
                   list(cycle.contacts))
    return locked, worst



def clear_ground(target: TargetRest, cycle: Cycle) -> tuple[Cycle, float]:
    """Last guard: a sample whose lowest sole point is under z = 0 (a leg the IK could not stretch far enough) gets
    its pelvis raised by exactly that much. Returns the cycle and the largest lift (metres)."""
    found = soles(target, cycle)
    lifts = [max(0.0, -min(v[2] for v in s.values())) for s in found]
    if max(lifts, default=0.0) <= 0.0:
        return cycle, 0.0
    pelvis = [(p[0], p[1], p[2] + dz) for p, dz in zip(cycle.pelvis, lifts)]
    return Cycle(cycle.name, cycle.duration, cycle.rotations, pelvis, cycle.notes, list(cycle.contacts)), max(lifts)
