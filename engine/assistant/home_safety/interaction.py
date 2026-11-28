"""
Aggression from two skeletons' interaction (HS8): a CONFIRMATION of an aggression sound (HS1) only, never an alarm
alone -- the source "interaction" is a suspicion (signals.py) and corroborates only an aggression sound
(signals.pair_allowed). Published violence detectors lose 20-30 % of their accuracy on a dataset they were not
trained on, so the pose cues here are fixed rules (no model) and only ever add weight to what was heard.

THE CUES, in a window of WINDOW_S seconds, between two people of the same camera (distances in torso lengths: the
bodies' own scale, so the camera's distance does not matter)
  approach   the hips of the two came closer by APPROACH_DROP or more, at APPROACH_SPEED or faster
  strike     a wrist of one moved at STRIKE_SPEED or faster and ended within STRIKE_REACH of the other's head or
             chest
  down       one of them went from upright to lying (trunk past DOWN_ANGLE degrees from below UP_ANGLE) or their
             hips dropped by DOWN_DROP, with the other within NEAR of them
The score adds the weights of the cues seen inside the window (WEIGHTS, at most 1: a blow then a fall within
WINDOW_S add up); it is a Signal once at least
home_safety.interaction_min_score.

People are followed from frame to frame by the nearest hips (an ephemeral track number inside the window, never an
identity). The frames are the skeleton streams' (pose_watch.py, the helper asked for MULTI_POSES people per frame;
skeletons.py feeds this); the points are skeleton.py's, the one representation of home safety.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.assistant.home_safety import skeleton as sk
from engine.assistant.home_safety.signals import Signal

SOURCE = "interaction"
KIND = "interaction.aggression"
WINDOW_S = 2.0
APPROACH_DROP, APPROACH_SPEED = 1.5, 1.5
STRIKE_SPEED, STRIKE_REACH = 4.0, 0.7
UP_ANGLE, DOWN_ANGLE, DOWN_DROP = 35.0, 60.0, 0.8
NEAR = 3.0
MULTI_POSES = 2                        # people per frame asked of the pose helper while this sense is on
MATCH_REACH = 1.5                      # a person moved at most this many torso lengths between two frames
WEIGHTS = {"approach": 0.25, "strike": 0.5, "down": 0.35}


@dataclass
class Pose:
    """One person in one frame, reduced to what the cues read."""
    at: float
    hips: tuple[float, float]
    scale: float
    angle: float | None
    head: tuple[float, float] | None
    chest: tuple[float, float] | None
    wrists: tuple[tuple[float, float] | None, tuple[float, float] | None]


def pose_of(at: float, points: dict, aspect: float = 4 / 3) -> Pose | None:
    hips, scale, body = sk.hips(points, aspect), sk.torso(points, aspect), sk.Body.of(points, aspect)
    if hips is None or scale is None or body is None:
        return None
    return Pose(at, hips, scale, 90.0 - body.trunk_deg, sk.point(points, sk.NOSE, aspect),
                sk.shoulders(points, aspect),
                (sk.point(points, sk.L_WRIST, aspect), sk.point(points, sk.R_WRIST, aspect)))


@dataclass
class InteractionTracker:
    """The poses of one camera inside the window, per ephemeral track."""
    tracks: dict[int, list[Pose]] = field(default_factory=dict)
    next_id: int = 0
    seen: dict[str, float] = field(default_factory=dict)     # cue -> the last frame it was seen (inside the window)
    aspect: float = 4 / 3                                      # the stream's frame width over height (skeleton.py)

    def _match(self, poses: list[Pose]) -> None:
        last = {number: track[-1] for number, track in self.tracks.items() if track}
        free = set(last)
        for pose in poses:
            best, best_d = None, MATCH_REACH
            for number in free:
                d = sk.distance(pose.hips, last[number].hips) / max(pose.scale, last[number].scale)
                if d <= best_d:
                    best, best_d = number, d
            if best is None:
                best, self.next_id = self.next_id, self.next_id + 1
                self.tracks[best] = []
            else:
                free.discard(best)
            self.tracks[best].append(pose)

    def step(self, at: float, bodies: list[dict]) -> tuple[float, list[str]]:
        """The score and the cues of the window ending at this frame (0, [] with fewer than two people)."""
        poses = [pose for pose in (pose_of(at, body, self.aspect) for body in bodies) if pose is not None]
        self._match(poses)
        for number in list(self.tracks):
            self.tracks[number] = [p for p in self.tracks[number] if at - p.at <= WINDOW_S]
            if not self.tracks[number]:
                del self.tracks[number]
        live = [track for track in self.tracks.values() if track[-1].at == at]
        for i, first in enumerate(live):
            for second in live[i + 1:]:
                for cue in pair_cues(first, second):
                    self.seen[cue] = at
        self.seen = {cue: when for cue, when in self.seen.items() if at - when <= WINDOW_S}
        cues = sorted(self.seen)
        return min(1.0, sum(WEIGHTS[cue] for cue in cues)), cues


def _scale(a: Pose, b: Pose) -> float:
    return max((a.scale + b.scale) / 2, 1e-3)


def approach(first: list[Pose], second: list[Pose]) -> bool:
    start, end = first[0], first[-1]
    other_start = min(second, key=lambda p: abs(p.at - start.at))
    span = end.at - start.at
    if span <= 0:
        return False
    before = sk.distance(start.hips, other_start.hips) / _scale(start, other_start)
    after = sk.distance(end.hips, second[-1].hips) / _scale(end, second[-1])
    drop = before - after
    return drop >= APPROACH_DROP and drop / span >= APPROACH_SPEED


def strike(hitter: list[Pose], target: Pose) -> bool:
    if len(hitter) < 2:
        return False
    previous, now = hitter[-2], hitter[-1]
    span = now.at - previous.at
    if span <= 0:
        return False
    aims = [point for point in (target.head, target.chest) if point]
    for before, after in zip(previous.wrists, now.wrists):
        if before is None or after is None:
            continue
        speed = sk.distance(before, after) / now.scale / span
        if speed >= STRIKE_SPEED and any(sk.distance(after, aim) / _scale(now, target) <= STRIKE_REACH for aim in aims):
            return True
    return False


def down(fallen: list[Pose], other: Pose) -> bool:
    end = fallen[-1]
    if sk.distance(end.hips, other.hips) / _scale(end, other) > NEAR:
        return False
    was_up = any(p.angle is not None and p.angle < UP_ANGLE for p in fallen[:-1])
    lying = end.angle is not None and end.angle > DOWN_ANGLE
    dropped = any((end.hips[1] - p.hips[1]) / end.scale >= DOWN_DROP for p in fallen[:-1])
    return (was_up and lying) or dropped


def pair_cues(first: list[Pose], second: list[Pose]) -> set[str]:
    cues = set()
    if approach(first, second) or approach(second, first):
        cues.add("approach")
    if strike(first, second[-1]) or strike(second, first[-1]):
        cues.add("strike")
    if down(first, second[-1]) or down(second, first[-1]):
        cues.add("down")
    return cues


def signal_of(settings: object, score: float, cues: list[str], at: float, camera: str = "") -> Signal | None:
    if score < float(getattr(settings, "interaction_min_score", 0.5)) or not cues:
        return None
    labels = {"cues": cues, **({"camera": str(camera)[:60]} if camera else {})}
    return Signal(SOURCE, KIND, score, at, labels=labels)


__all__ = ["InteractionTracker", "KIND", "MULTI_POSES", "Pose", "SOURCE", "WEIGHTS", "approach", "down", "pair_cues", "pose_of",
           "signal_of", "strike"]
