"""
A sequence of actions over time (pure Python, deterministic): "runs through the forest, reaches the lake, stops and
grazes" becomes timed steps that cover the whole clip, a speed at every moment and the distance gone, so the path
(landscape.route or a line) is exactly as long as the travel and the feet keep step with the ground.

    timeline(acts, seconds, speed_of) -> [Step]        the acts timed (a run slows to a walk before it stops)
    profile(steps, blend) -> [(t, speed)]              the speed, linear between these points
    gone(points, t) -> metres                          the distance travelled by time t (exact for that profile)
    as_plan(steps, blend) -> dict                      the motion parameters the Blender side keys

Timing: the still acts at the end (stop, graze, drink, look) share STILL_SHARE of the clip (at least MIN_STILL s
each), the travels the rest in proportion to their count, a run followed by a still act ends with a walk of
SLOW_DOWN s (a horse does not stop dead from a gallop). Between two steps the speed changes over `blend` seconds,
centred on the boundary, as the clips cross-fade there (blender_side asset_models). speed_of(action) gives a travel
its speed: the clip's own pace at the stride the model's legs make (assets_quaternius.matched_speed), so the feet
never slide.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.formats.scene3d.spec import STILL_ACTIONS, TRAVEL_ACTIONS

STILL_SHARE = 0.38                   # of the clip, for what it does after it arrives
MIN_STILL = 2.5                      # seconds, each still act
SLOW_DOWN = 1.4                      # seconds of walk between a run and a still act
BLEND = 0.6                          # seconds over which one step turns into the next


@dataclass(frozen=True)
class Step:
    action: str
    place: str
    t0: float
    t1: float
    speed: float                     # m/s (0 for a still act)

    @property
    def travel(self) -> bool:
        return self.action in TRAVEL_ACTIONS


def timeline(acts, seconds: float, speed_of) -> list[Step]:
    """The acts timed over `seconds` (module docstring); [] for no acts."""
    acts = [(str(a), str(p)) for a, p in acts if a in TRAVEL_ACTIONS + STILL_ACTIONS]
    if not acts:
        return []
    expanded: list[tuple[str, str]] = []
    for i, (action, place) in enumerate(acts):
        expanded.append((action, place))
        after = acts[i + 1][0] if i + 1 < len(acts) else ""
        if action == "run" and after in STILL_ACTIONS and seconds > 4 * SLOW_DOWN:
            expanded.append(("walk", "~"))                  # the slow-down, at the same place
    travels = [a for a in expanded if a[0] in TRAVEL_ACTIONS and a[1] != "~"]
    slows = [a for a in expanded if a[1] == "~"]
    stills = [a for a in expanded if a[0] in STILL_ACTIONS]
    still_time = 0.0
    if stills:
        still_time = seconds if not travels else min(seconds * 0.6, max(MIN_STILL * len(stills),
                                                                          STILL_SHARE * seconds))
    slow_time = SLOW_DOWN * len(slows) if travels else 0.0
    travel_time = max(0.0, seconds - still_time - slow_time)
    steps: list[Step] = []
    t = 0.0
    for action, place in expanded:
        if action in STILL_ACTIONS:
            length = still_time / len(stills)
        elif place == "~":
            length = SLOW_DOWN if travels else 0.0
        else:
            length = travel_time / len(travels)
        if length <= 1e-6:
            continue
        if place == "~":
            place = steps[-1].place if steps else ""
        speed = float(speed_of(action)) if action in TRAVEL_ACTIONS else 0.0
        steps.append(Step(action, place, round(t, 4), round(t + length, 4), round(speed, 4)))
        t += length
    if steps:                                               # the last step ends exactly at the end of the clip
        last = steps[-1]
        steps[-1] = Step(last.action, last.place, last.t0, round(seconds, 4), last.speed)
    return steps


def profile(steps: list[Step], blend: float = BLEND) -> list[tuple[float, float]]:
    """(t, speed) points, linear between them: each step's speed, changing over `blend` s at its boundaries."""
    if not steps:
        return []
    points = [(steps[0].t0, steps[0].speed)]
    for a, b in zip(steps, steps[1:]):
        half = min(blend / 2, (a.t1 - a.t0) / 2, (b.t1 - b.t0) / 2)
        points.append((round(a.t1 - half, 4), a.speed))
        points.append((round(b.t0 + half, 4), b.speed))
    points.append((steps[-1].t1, steps[-1].speed))
    return points


def gone(points: list[tuple[float, float]], t: float) -> float:
    """The distance travelled by time t: the exact integral of the linear speed profile."""
    total = 0.0
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t <= t0:
            break
        end = min(t, t1)
        if t1 > t0:
            v_end = v0 + (v1 - v0) * (end - t0) / (t1 - t0)
            total += (v0 + v_end) / 2 * (end - t0)
    return total


def length(steps: list[Step], blend: float = BLEND) -> float:
    """The whole distance of the sequence."""
    return gone(profile(steps, blend), steps[-1].t1) if steps else 0.0


def as_plan(steps: list[Step], blend: float = BLEND) -> dict:
    """The sequence part of the motion parameters: the timed acts and the speed profile."""
    return {"acts": [{"action": s.action, "place": s.place, "t0": s.t0, "t1": s.t1, "speed": s.speed}
                     for s in steps],
            "profile": [[round(t, 4), round(v, 4)] for t, v in profile(steps, blend)], "blend": blend}
