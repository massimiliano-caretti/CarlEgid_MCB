"""
The distress gesture (HS6): a gesture the person chose beforehand (home_safety.distress_gesture), HELD in front of a
camera for home_safety.gesture_hold_s, raises a SILENT alarm like the distress phrase. Fixed rules on the skeleton
(skeleton.py, the landmarks of the shared pose helper), no model; gestures a body pose tells apart from everyday
movements when held:

  hands_on_head   both wrists above the shoulders and close to the head (within HEAD_REACH torso lengths of the
                  nose; of the shoulders' middle when the nose is hidden)
  arms_crossed    the forearms crossed in front of the chest: each wrist past the body's midline on the OTHER side,
                  between the shoulders and the hips, close to the midline (CROSS_REACH torso lengths)

A GestureTracker per stream follows the frames: the gesture counts once any person of the frame shows it
continuously for the hold time (a gap up to GAP_S is tolerated: a frame lost by the detector), then it is reported
once and not again until released. Skeletons have no identity: "someone in this frame" is all it knows.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.assistant.home_safety import skeleton as sk

HEAD_REACH = 0.8
CROSS_REACH = 0.7
GAP_S = 0.7


def hands_on_head(points: dict, aspect: float = 4 / 3) -> bool:
    scale, top = sk.torso(points, aspect), sk.shoulders(points, aspect)
    head = sk.point(points, sk.NOSE, aspect) or top
    left, right = sk.point(points, sk.L_WRIST, aspect), sk.point(points, sk.R_WRIST, aspect)
    if scale is None or top is None or head is None or left is None or right is None:
        return False
    above = left[1] < top[1] and right[1] < top[1]
    return above and sk.distance(left, head) <= HEAD_REACH * scale and sk.distance(right, head) <= HEAD_REACH * scale


def arms_crossed(points: dict, aspect: float = 4 / 3) -> bool:
    scale, top, bottom = sk.torso(points, aspect), sk.shoulders(points, aspect), sk.hips(points, aspect)
    left_shoulder = sk.point(points, sk.L_SHOULDER, aspect)
    left, right = sk.point(points, sk.L_WRIST, aspect), sk.point(points, sk.R_WRIST, aspect)
    if None in (scale, top, bottom, left_shoulder, left, right):
        return False
    middle_x = top[0]
    side = 1.0 if left_shoulder[0] > middle_x else -1.0          # the side of the frame the left shoulder is on
    crossed = (left[0] - middle_x) * side < 0 and (right[0] - middle_x) * side > 0
    near = abs(left[0] - middle_x) <= CROSS_REACH * scale and abs(right[0] - middle_x) <= CROSS_REACH * scale
    level = all(top[1] - 0.2 * scale <= wrist[1] <= bottom[1] for wrist in (left, right))
    return crossed and near and level


RULES = {"hands_on_head": hands_on_head, "arms_crossed": arms_crossed}


@dataclass
class GestureTracker:
    gesture: str
    hold_s: float = 3.0
    aspect: float = 4 / 3
    since: float | None = None            # first frame of the current hold
    seen: float | None = None             # last frame that showed it
    reported: bool = False

    def step(self, at: float, bodies: list[dict]) -> bool:
        """True exactly once per hold: the frame where the gesture has been held for hold_s."""
        rule = RULES.get(self.gesture)
        if rule is None:
            return False
        if any(rule(body, self.aspect) for body in bodies):
            if self.since is None or (self.seen is not None and at - self.seen > GAP_S):
                self.since, self.reported = at, False
            self.seen = at
            if not self.reported and at - self.since >= self.hold_s:
                self.reported = True
                return True
            return False
        if self.seen is not None and at - self.seen > GAP_S:
            self.since = self.seen = None
            self.reported = False
        return False


__all__ = ["CROSS_REACH", "GAP_S", "GestureTracker", "HEAD_REACH", "RULES", "arms_crossed", "hands_on_head"]
