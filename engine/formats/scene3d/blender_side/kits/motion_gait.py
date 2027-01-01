"""
Gait maths (pure Python): believable speeds and cadences, feet on the ground, stride matched to ground speed.

A gait cycle (motion_retarget.Cycle: world bone rotations + pelvis offset per sample) goes through these steps:

  0. contacts       which sole points (heel, ball, toe) touch the ground at each sample, read ONCE on the source
                    loop and then carried through every later step (re-detecting after a change would lose them);
  1. stride scale   the hip swing is scaled (knees and feet keep their bend relative to the thigh) so the stance
                    foot moves at a speed that gives a natural contact time at the target pace;
  2. ground solve   per sample, the pelvis height puts the lowest planted point exactly on z = 0, and no foot point
                    is ever under it (no floating feet, no feet through the sand);
  3. time warp      the stance part plays at the rate that makes the planted foot stand still at the target speed,
                    the flight part at the rate that gives the target cadence; then the loop is resampled on even
                    time steps (a seamless loop: the sample after the last is the first);
  4. analysis       foot slide (cm), cadence, contact time, ground clearance, loop seam: measured and returned.

Units: metres, seconds; the character faces -Y (forward), so a planted foot moves +Y in the in-place cycle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .motion_math import IDENTITY, Quat, Vec, q_angle, q_conj, q_mul, q_slerp, v_lerp
from .motion_retarget import Cycle, TargetRest, forward_points

# kind/pace -> (speed m/s, cadence steps/s, contact share of a step = duty factor, preferred library clip)
PACES = {
    ("runner", "race"): (5.25, 3.00, 0.62, "Jog_Fwd_Loop"),     # marathon race: ~180 steps/min, ~0.2 s contact
    ("runner", "easy"): (3.00, 2.70, 0.74, "Jog_Fwd_Loop"),     # easy run: ~162 steps/min, ~0.27 s contact
    ("walker", "easy"): (1.40, 1.85, 1.00, "Walk_Loop"),        # walk: ~111 steps/min, always a foot down
    ("walker", "race"): (1.75, 2.05, 1.00, "Walk_Loop"),        # brisk walk
    ("cyclist", "easy"): (7.00, 0.0, 0.0, ""),                  # ~25 km/h
    ("cyclist", "race"): (9.00, 0.0, 0.0, ""),                  # ~32 km/h
}
CONTACT_Z = 0.04             # a sole point closer than this to the loop's lowest point counts as touching
STRIDE_LIMITS = {"run": (0.6, 1.0),   # how much the hip swing may be scaled: a wider run swing turns into a split
                 "walk": (0.6, 1.25)}  # leap in flight (looked at); a walk needs it for the step length
SHOE_HEEL = 0.065            # the back of a shoe's heel behind the ankle (MPFB shoes05/06: 5.5-6.8 cm)
SHOE_TOE = 0.012             # the shoe's tip beyond the toe bone's end (1-1.2 cm)
BOUNCE_KEEP = 0.4            # share of the clip's own pelvis rise kept in flight (game clips bounce 2-3x too much)
FLIGHT_CLEARANCE = 0.06      # ... but in flight the lower foot stays this high (else flight looks like a lunge)
CROUCH_LIMIT = {"run": 0.93, "walk": 0.965}   # planted leg's hip-ankle distance / leg length, at least


def pace(kind: str, pace_name: str) -> tuple[float, float, float, str]:
    key = (kind, pace_name if (kind, pace_name) in PACES else "easy")
    if key not in PACES:
        raise ValueError(f"unknown actor kind {kind!r}")
    return PACES[key]


def sole_points(target: TargetRest) -> dict[str, tuple[str, Vec]]:
    """Heel, ball and toe of each foot at ground level, carried by the foot and ball bones; heel and toe are where
    the shoe ends (its corners are what would dig into the sand when the foot pitches)."""
    bones = target.by_name()
    out = {}
    for side in ("l", "r"):
        foot, ball = bones.get(f"foot_{side}"), bones.get(f"ball_{side}")
        if not foot or not ball:
            continue
        out[f"heel_{side}"] = (foot.name, (foot.head[0], foot.head[1] + SHOE_HEEL, 0.0))
        out[f"ball_{side}"] = (ball.name, (ball.head[0], ball.head[1], 0.0))
        out[f"toe_{side}"] = (ball.name, (ball.tail[0], ball.tail[1] - SHOE_TOE, 0.0))
    return out


@dataclass
class GaitReport:
    speed: float = 0.0               # ground speed the cycle is made for (m/s)
    cadence: float = 0.0             # steps per second
    duration: float = 0.0            # seconds per loop (two steps)
    stride_scale: float = 1.0
    contact_time: float = 0.0        # seconds a foot is down per step
    max_slide_cm: float = 0.0        # largest drift of a planted sole point at that speed
    min_sole_z_cm: float = 0.0       # lowest sole point over the loop (0 = touching, never below)
    max_float_cm: float = 0.0        # highest planted anchor point (a floating stance foot would show here)
    max_flight_cm: float = 0.0       # highest "lowest sole point" in flight (both feet off the ground)
    seam_deg: float = 0.0            # extra rotation jump at the loop seam, beyond the neighbouring steps
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def soles(target: TargetRest, cycle: Cycle) -> list[dict[str, Vec]]:
    points = sole_points(target)
    return [forward_points(target, w, p, points) for w, p in zip(cycle.rotations, cycle.pelvis)]


def detect_contacts(target: TargetRest, cycle: Cycle) -> Cycle:
    """The cycle with its contact labels read from its own feet (call on the source loop, before any change)."""
    found = soles(target, cycle)
    floor = min(min(v[2] for v in s.values()) for s in found)
    labels = [{k for k, v in s.items() if v[2] - floor < CONTACT_Z} for s in found]
    return Cycle(cycle.name, cycle.duration, cycle.rotations, cycle.pelvis, cycle.notes, labels)


def contact_labels(target: TargetRest, cycle: Cycle) -> list[set[str]]:
    return cycle.contacts if len(cycle.contacts) == cycle.samples else detect_contacts(target, cycle).contacts


def anchors(found: list[dict[str, Vec]], labels: list[set[str]]) -> list[dict[str, str]]:
    """Per sample, foot side -> its lowest planted point (the point the foot stands on at that moment)."""
    out = []
    for s, t in zip(found, labels):
        feet: dict[str, str] = {}
        for label in t:
            side = label[-1]
            if side not in feet or s[label][2] < s[feet[side]][2]:
                feet[side] = label
        out.append(feet)
    return out


def scale_stride(target: TargetRest, cycle: Cycle, factor: float) -> Cycle:
    """The hip swing scaled by factor; each leg's lower bones keep their rotation relative to the thigh."""
    if abs(factor - 1.0) < 1e-6:
        return cycle
    bones = target.by_name()
    rotations = []
    for world in cycle.rotations:
        new = dict(world)
        for side in ("l", "r"):
            thigh = f"thigh_{side}"
            if thigh not in world:
                continue
            delta = q_mul(world[thigh], q_conj(bones[thigh].rot))
            change = q_mul(q_slerp(IDENTITY, delta, factor), q_conj(delta))
            for name in (thigh, f"calf_{side}", f"foot_{side}", f"ball_{side}"):
                if name in world:
                    new[name] = q_mul(change, world[name])
        rotations.append(new)
    return Cycle(cycle.name, cycle.duration, rotations, list(cycle.pelvis), cycle.notes + [f"stride x{factor:.2f}"],
                 list(cycle.contacts))


def ground_solve(target: TargetRest, cycle: Cycle) -> Cycle:
    """Pelvis heights such that, at every sample with a planted point, the lowest one sits at z = 0.

    Flight samples get a smooth (cosine) blend of the heights around them, raised if a foot would go under ground.
    """
    labels = contact_labels(target, cycle)
    found = soles(target, cycle)
    n = len(found)
    fixed = [-min(s[k][2] for k in t) if t else None for s, t in zip(found, labels)]
    planted = [i for i, v in enumerate(fixed) if v is not None]
    if not planted:
        return cycle
    lifts = [0.0] * n
    for i in range(n):
        if fixed[i] is not None:
            lifts[i] = fixed[i]
            continue
        before = max((a for a in planted if a < i), default=planted[-1] - n)
        after = min((a for a in planted if a > i), default=planted[0] + n)
        w = 0.5 - 0.5 * math.cos(math.pi * (i - before) / (after - before))
        lifts[i] = max(fixed[before % n] * (1.0 - w) + fixed[after % n] * w, -min(v[2] for v in found[i].values()))
    pelvis = [(p[0], p[1], p[2] + dz) for p, dz in zip(cycle.pelvis, lifts)]
    return Cycle(cycle.name, cycle.duration, cycle.rotations, pelvis, cycle.notes, labels)


def damp_bounce(target: TargetRest, cycle: Cycle, keep: float = BOUNCE_KEEP) -> Cycle:
    """The pelvis rise in flight cut to `keep` of the clip's (stylised game runs bounce 20 cm; real ones 6-10 cm):
    each flight sample is pulled towards the cosine blend of the planted heights around it, but never so far that
    a sole would come closer to the ground than FLIGHT_CLEARANCE."""
    labels = contact_labels(target, cycle)
    planted = [i for i, t in enumerate(labels) if t]
    n = len(labels)
    if not planted or len(planted) == n:
        return cycle
    found = soles(target, cycle)
    pelvis = list(cycle.pelvis)
    for i in range(n):
        if labels[i]:
            continue
        before = max((a for a in planted if a < i), default=planted[-1] - n)
        after = min((a for a in planted if a > i), default=planted[0] + n)
        w = 0.5 - 0.5 * math.cos(math.pi * (i - before) / (after - before))
        base = cycle.pelvis[before % n][2] * (1.0 - w) + cycle.pelvis[after % n][2] * w
        drop = (1.0 - keep) * max(0.0, pelvis[i][2] - base)
        drop = min(drop, max(0.0, min(v[2] for v in found[i].values()) - FLIGHT_CLEARANCE))
        pelvis[i] = (pelvis[i][0], pelvis[i][1], pelvis[i][2] - drop)
    return Cycle(cycle.name, cycle.duration, cycle.rotations, pelvis, cycle.notes + [f"bounce x{keep:.2f}"], labels)


def anchor_runs(found, labels, dt, shortest: int = 2):
    """(label, [sample indices]) for every unbroken run of at least `shortest` samples during which a point is its
    foot's anchor; the loop is walked twice so a run across the seam is whole (indices keep growing past n)."""
    n = len(found)
    feet = anchors(found, labels)
    runs, current = [], {}
    for step in range(2 * n):
        now = {label for label in feet[step % n].values()}
        for label in list(current):
            if label not in now:
                runs.append((label, current.pop(label)))
        for label in now:
            current.setdefault(label, []).append(step)
    runs.extend(current.items())
    return [(label, steps) for label, steps in runs if len(steps) >= shortest and steps[0] < n]


def stance_speed(target: TargetRest, cycle: Cycle) -> float:
    """How fast the planted anchors move backwards at the native rate (m/s): the speed the loop is made for."""
    found, labels = soles(target, cycle), contact_labels(target, cycle)
    n, dt = len(found), cycle.duration / len(found)
    moved = time = 0.0
    for label, steps in anchor_runs(found, labels, dt):
        moved += found[steps[-1] % n][label][1] - found[steps[0] % n][label][1]
        time += (steps[-1] - steps[0]) * dt
    return moved / time if time > 0 else 0.0


def _sample(cycle: Cycle, x: float) -> tuple[dict[str, Quat], Vec, set[str]]:
    """The pose at fractional sample index x (wrapping); the contact labels of the nearest sample."""
    n = cycle.samples
    i = int(math.floor(x)) % n
    j, t = (i + 1) % n, x - math.floor(x)
    a, b = cycle.rotations[i], cycle.rotations[j]
    labels = cycle.contacts[i if t < 0.5 else j] if cycle.contacts else set()
    return {k: q_slerp(a[k], b[k], t) for k in a}, v_lerp(cycle.pelvis[i], cycle.pelvis[j], t), set(labels)


RATE_LIMITS = (0.25, 4.0)    # how much faster or slower than recorded a part of the loop may play


def interval_rates(target: TargetRest, cycle: Cycle, speed: float) -> list[float | None]:
    """Per interval k -> k+1 (wrapping): the play rate that keeps the planted point still at `speed`, or None in
    flight. An interval where the foot rolls (heel -> ball) takes the mean rate of the planted intervals."""
    found, labels = soles(target, cycle), contact_labels(target, cycle)
    feet = anchors(found, labels)
    n, dt = len(found), cycle.duration / len(found)
    rates: list[float | None] = []
    rolling = []
    for k in range(n):
        j = (k + 1) % n
        shared = [side for side in feet[k] if side in feet[j]]
        if not shared:
            rates.append(None)
            continue
        same = [feet[k][side] for side in shared if feet[k][side] == feet[j][side]]
        velocity = max((found[j][p][1] - found[k][p][1]) / dt for p in same) if same else 0.0
        if velocity > 0.05:
            rates.append(max(RATE_LIMITS[0], min(RATE_LIMITS[1], speed / velocity)))
        else:
            rates.append(-1.0)                       # rolling or still: filled below
            rolling.append(k)
    planted = [r for r in rates if r is not None and r > 0]
    mean = sum(planted) / len(planted) if planted else 1.0
    for k in rolling:
        rates[k] = mean
    return rates


def warp(target: TargetRest, cycle: Cycle, speed: float, cadence: float, samples_per_second: float) -> Cycle:
    """The cycle re-timed for `speed` and `cadence` (see the module doc), resampled every 1/samples_per_second."""
    n = cycle.samples
    dt = cycle.duration / n
    rates = interval_rates(target, cycle, speed)
    stance_real = sum(dt / r for r in rates if r is not None)
    flight_native = sum(dt for r in rates if r is None)
    period = 2.0 / cadence if cadence > 0 else 0.0
    if flight_native > 0 and period > stance_real:
        r_flight = max(RATE_LIMITS[0], min(RATE_LIMITS[1], flight_native / (period - stance_real)))
    else:
        r_flight = 1.0
    rates = [r_flight if r is None else r for r in rates]
    real = [0.0]
    for i in range(n):
        real.append(real[-1] + dt / rates[i])
    total = real[-1]
    count = max(8, round(total * samples_per_second))
    rotations, pelvis, contacts = [], [], []
    k = 0
    for j in range(count):
        tau = total * j / count
        while k < n - 1 and real[k + 1] <= tau:
            k += 1
        pose, offset, touching = _sample(cycle, k + (tau - real[k]) / (real[k + 1] - real[k]))
        rotations.append(pose)
        pelvis.append(offset)
        contacts.append(touching)
    return Cycle(cycle.name, total, rotations, pelvis, cycle.notes + [f"warp {speed:.2f} m/s, {total:.3f} s loop"],
                 contacts)


def _seam(cycle: Cycle) -> float:
    """How much bigger the last->first step is than the steps next to it (degrees, 0 = seamless)."""
    rot, n = cycle.rotations, cycle.samples
    if n < 4:
        return 0.0

    def step(i: int, j: int) -> float:
        return max(math.degrees(q_angle(q_mul(q_conj(rot[i][b]), rot[j][b]))) for b in rot[i])
    return max(0.0, step(n - 1, 0) - max(step(n - 2, n - 1), step(0, 1)))


def analyse(target: TargetRest, cycle: Cycle, speed: float) -> GaitReport:
    """Foot slide at `speed`, ground contact and loop seam of a cycle (played at its own duration)."""
    found, labels = soles(target, cycle), contact_labels(target, cycle)
    n = len(found)
    dt = cycle.duration / n
    report = GaitReport(speed=speed, duration=cycle.duration, cadence=2.0 / cycle.duration)
    report.min_sole_z_cm = 100.0 * min(min(v[2] for v in s.values()) for s in found)
    feet = anchors(found, labels)
    report.max_float_cm = 100.0 * max((found[i][a][2] for i in range(n) for a in feet[i].values()), default=0.0)
    report.contact_time = sum(dt for t in labels if t) / 2.0
    report.max_flight_cm = 100.0 * max((min(v[2] for v in s.values()) for s, t in zip(found, labels) if not t),
                                       default=0.0)
    slide = 0.0
    for label, steps in anchor_runs(found, labels, dt):
        x0, y0 = found[steps[0] % n][label][0], found[steps[0] % n][label][1] - speed * steps[0] * dt
        for step in steps:
            point = found[step % n][label]
            slide = max(slide, math.hypot(point[0] - x0, point[1] - speed * step * dt - y0))
    report.max_slide_cm = 100.0 * slide
    report.seam_deg = _seam(cycle)
    return report
