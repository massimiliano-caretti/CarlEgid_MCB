"""
Where every actor is at every frame (pure Python): lanes along a path, personal speeds, no two bodies overlapping.

  - the path is a polyline (x, y, z); s is the distance along it; d the side offset (positive = to the left of the
    path's direction of increasing s, which is the land side (+Y) for a path along +X);
  - each group (runners, walkers, cyclists) gets a band of lanes; cyclists ride on the water side (firm sand),
    walkers on the land side, runners in between;
  - people start in a jittered grid spread over `spread_m`, the group's centre passes the middle of the path at the
    middle of the shot (so a camera kit framing the middle sees them);
  - a simple follow rule keeps a minimum gap in the same lane (the follower eases to its leader's speed, with a
    bounded acceleration) and a slow lateral wander stays inside the lane: no interpenetration by construction.

Heading: Blender characters face -Y at rest, so a person moving along angle theta gets yaw = theta + pi/2.
"""

from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass, field

Point = tuple[float, float, float]

LANE_WIDTH = {"runner": 1.0, "walker": 0.9, "cyclist": 1.3}
MIN_GAP = {"runner": 1.7, "walker": 1.1, "cyclist": 2.8}      # centre to centre, same lane (metres)
BAND_GAP = 0.8                                                 # between two groups' bands
MAX_ACCEL = 1.5                                                # m/s^2 when easing to a leader's speed


class Path:
    """A polyline with arc length; points past either end continue along the end segment."""

    def __init__(self, points: list[Point]):
        pts = [tuple(float(c) for c in (p + (0.0,) * 3)[:3]) for p in points]
        clean = [pts[0]]
        for p in pts[1:]:
            if math.dist(p[:2], clean[-1][:2]) > 1e-6:
                clean.append(p)
        if len(clean) < 2:
            clean = [(-60.0, 0.0, 0.0), (60.0, 0.0, 0.0)]
        self.points = clean
        self.lengths = [0.0]
        for a, b in zip(clean, clean[1:]):
            self.lengths.append(self.lengths[-1] + math.dist(a[:2], b[:2]))

    @property
    def length(self) -> float:
        return self.lengths[-1]

    def _segment(self, s: float) -> tuple[int, float]:
        i = min(max(bisect.bisect_right(self.lengths, s) - 1, 0), len(self.points) - 2)
        seg = self.lengths[i + 1] - self.lengths[i]
        return i, (s - self.lengths[i]) / seg if seg > 0 else 0.0

    def tangent(self, s: float, window: float = 2.0) -> tuple[float, float]:
        """Unit direction of increasing s, averaged over +-window metres (smooth heading on a wiggly shore)."""
        a, b = self.at(s - window), self.at(s + window)
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy)
        if n < 1e-9:
            i, _t = self._segment(s)
            p, q = self.points[i], self.points[i + 1]
            dx, dy, n = q[0] - p[0], q[1] - p[1], math.dist(p[:2], q[:2])
        return dx / n, dy / n

    def at(self, s: float, d: float = 0.0) -> Point:
        i, t = self._segment(s)
        p, q = self.points[i], self.points[i + 1]
        x, y, z = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, p[2] + (q[2] - p[2]) * t)
        if d:
            tx, ty = self.tangent(s)
            x, y = x - ty * d, y + tx * d
        return (x, y, z)

    def offset(self, d: float, step: float = 1.0) -> list[Point]:
        """The path moved sideways by d metres (left of increasing s), resampled every `step` metres."""
        count = max(2, int(self.length / step) + 1)
        return [self.at(self.length * k / (count - 1), d) for k in range(count)]


@dataclass
class GroupPlan:
    kind: str
    count: int
    speeds: list[float]                       # personal speed of each member (m/s)
    lanes: int = 0                            # 0 = choose from count and spread
    band_centre: float = 0.0                  # side offset of the band's middle (set by plan_bands)


@dataclass
class Track:
    """One actor's motion: per frame position, yaw, speed and distance travelled since the first frame."""

    kind: str
    lane: float
    positions: list[Point] = field(default_factory=list)
    yaws: list[float] = field(default_factory=list)
    speeds: list[float] = field(default_factory=list)
    distance: list[float] = field(default_factory=list)


def lanes_for(kind: str, count: int, spread_m: float) -> int:
    """How many side-by-side lanes a group needs so its members fit in about spread_m metres of path."""
    per_lane = max(1, int(max(spread_m, MIN_GAP[kind]) / (MIN_GAP[kind] * 1.25)) + 1)
    cap = 2 if kind == "cyclist" else 6
    return max(1, min(cap, math.ceil(count / per_lane)))


def plan_bands(groups: list[GroupPlan], spread_m: float) -> None:
    """Side offsets of the groups' bands: cyclists on the water side (-d), walkers on the land side, runners between."""
    order = {"cyclist": 0, "runner": 1, "walker": 2}
    ranked = sorted(groups, key=lambda g: order.get(g.kind, 1))
    for group in ranked:
        group.lanes = group.lanes or lanes_for(group.kind, group.count, spread_m)
    widths = [g.lanes * LANE_WIDTH[g.kind] for g in ranked]
    total = sum(widths) + BAND_GAP * (len(ranked) - 1)
    edge = -total / 2.0
    runner_centre = 0.0
    for group, width in zip(ranked, widths):
        group.band_centre = edge + width / 2.0
        if group.kind == "runner":
            runner_centre = group.band_centre
        edge += width + BAND_GAP
    if any(g.kind == "runner" for g in ranked):      # keep the runners on the path itself
        for group in ranked:
            group.band_centre -= runner_centre


def plan_crowd(path: Path, groups: list[GroupPlan], frames: int, fps: float, direction: int, spread_m: float,
               rng: random.Random, land_side: int = 1) -> list[Track]:
    """Every member's Track, group by group, in the order of `groups` and of their members.

    land_side: +1 when the land is to the left of the path (d > 0), -1 when it is to the right."""
    plan_bands(groups, spread_m)
    if land_side < 0:
        for group in groups:
            group.band_centre = -group.band_centre
    dt = 1.0 / fps
    direction = 1 if direction >= 0 else -1
    duration = (frames - 1) * dt
    actors: list[dict] = []
    for group in groups:
        width = LANE_WIDTH[group.kind]
        mean_speed = sum(group.speeds) / len(group.speeds)
        rows = math.ceil(group.count / group.lanes)
        tight = (rows - 1) * MIN_GAP[group.kind] * (1.3 if group.kind == "cyclist" else 1.4)
        depth = tight if group.kind == "cyclist" else max(spread_m, tight)      # cyclists ride in a paceline
        row_gap = depth / (rows - 1) if rows > 1 else 0.0
        centre = path.length / 2.0 - direction * mean_speed * duration / 2.0
        slots = [(r, c) for r in range(rows) for c in range(group.lanes)]
        rng.shuffle(slots)
        for member in range(group.count):
            row, lane = slots[member]
            offset = group.band_centre + (lane - (group.lanes - 1) / 2.0) * width
            along = (row - (rows - 1) / 2.0) * row_gap + rng.uniform(-0.15, 0.15) * row_gap
            if lane % 2:
                along += 0.5 * row_gap                    # neighbouring lanes staggered: no rank-and-file blocks
            actors.append({"kind": group.kind, "lane": offset, "s": centre + direction * along,
                           "v": group.speeds[member], "want": group.speeds[member], "travelled": 0.0,
                           "wander": (rng.uniform(0.04, 0.12) * width, rng.uniform(3.0, 7.0),
                                      rng.uniform(0.0, 2.0 * math.pi)),
                           "track": Track(group.kind, offset)})
    for frame in range(frames):
        t = frame * dt
        for actor in actors:
            amp, period, phase = actor["wander"]
            actor["d"] = actor["lane"] + amp * math.sin(2.0 * math.pi * t / period + phase)
        if frame:
            _advance(actors, direction, dt)
        for actor in actors:
            track, s = actor["track"], actor["s"]
            x, y, z = path.at(s, actor["d"])
            tx, ty = path.tangent(s)
            heading = math.atan2(ty * direction, tx * direction)
            track.positions.append((x, y, z))
            track.yaws.append(heading + math.pi / 2.0)
            track.speeds.append(actor["v"])
            track.distance.append(actor["travelled"])
    for actor in actors:
        actor["track"].yaws = _unwrap(actor["track"].yaws)
    return [actor["track"] for actor in actors]


def _advance(actors: list[dict], direction: int, dt: float) -> None:
    """One step of the follow rule: ease towards the wanted speed, never closer than the gap to the one in front."""
    for actor in actors:
        gap = MIN_GAP[actor["kind"]]
        target = actor["want"]
        for other in actors:
            if other is actor or abs(other["d"] - actor["d"]) > LANE_WIDTH[actor["kind"]] * 0.8:
                continue
            ahead = (other["s"] - actor["s"]) * direction
            if 0.0 < ahead < gap * 1.6:
                closing = 1.0 - max(0.0, ahead - gap) / (gap * 0.6)
                target = min(target, other["v"] * (1.0 - 0.1 * closing) if ahead < gap else other["v"])
        step = MAX_ACCEL * dt
        actor["v"] = max(0.0, min(actor["v"] + step, max(actor["v"] - step, target)))
    for actor in actors:
        actor["s"] += direction * actor["v"] * dt
        actor["travelled"] += actor["v"] * dt


def _unwrap(angles: list[float]) -> list[float]:
    out: list[float] = []
    for a in angles:
        if out:
            while a - out[-1] > math.pi:
                a -= 2.0 * math.pi
            while a - out[-1] < -math.pi:
                a += 2.0 * math.pi
        out.append(a)
    return out


def min_clearance(tracks: list[Track]) -> float:
    """The smallest centre-to-centre distance between any two actors over all frames (a test and a report)."""
    best = math.inf
    frames = len(tracks[0].positions) if tracks else 0
    for f in range(frames):
        for i in range(len(tracks)):
            a = tracks[i].positions[f]
            for j in range(i + 1, len(tracks)):
                b = tracks[j].positions[f]
                best = min(best, math.hypot(a[0] - b[0], a[1] - b[1]))
    return best


FOOTPRINT = {"runner": (1.2, 0.6), "walker": (0.9, 0.55), "cyclist": (1.9, 0.75)}   # (along, across) metres


def conflicts(tracks: list[Track]) -> int:
    """How many (frame, pair) have two actors closer than their footprints both along and across the heading:
    0 means no two bodies (with swinging legs, or bikes) ever overlap."""
    count = 0
    frames = len(tracks[0].positions) if tracks else 0
    for f in range(frames):
        for i in range(len(tracks)):
            a, yaw = tracks[i].positions[f], tracks[i].yaws[f] - math.pi / 2.0
            fx, fy = math.cos(yaw), math.sin(yaw)
            for j in range(i + 1, len(tracks)):
                b = tracks[j].positions[f]
                dx, dy = b[0] - a[0], b[1] - a[1]
                along, across = abs(dx * fx + dy * fy), abs(-dx * fy + dy * fx)
                long_gap = max(FOOTPRINT[tracks[i].kind][0], FOOTPRINT[tracks[j].kind][0])
                side_gap = max(FOOTPRINT[tracks[i].kind][1], FOOTPRINT[tracks[j].kind][1])
                if along < long_gap and across < side_gap:
                    count += 1
    return count
