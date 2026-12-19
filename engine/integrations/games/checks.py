"""
The checks of a play-test, judged on the observations and on how the game ended (never on what the model says).

    {"kind": "reach", "state": "reached_flag", "within_seconds": 60}            a published state key becomes true
    {"kind": "reach", "node": "Player", "target": [600, 0], "distance": 10}      a node's position comes near a point
                                                                                 (property: "position" unless named)
    {"kind": "no_crash"}                    the game did not end by itself with a failure (exit code, signal)
    {"kind": "no_errors"}                   no script or engine error line on its error output
    {"kind": "min_fps", "fps": 30}          frames simulated per wall-clock second while stepping (headless: the
                                            game's own cost, not the display's)
    {"kind": "state_equals", "key": "jumps", "value": 1}   a published state key at the end of the episode

Times are game seconds (frames / physics fps), so a check gives the same verdict on a slow and a fast computer.

    parse_checks(specs) -> (checks, problems)     unknown kinds and malformed fields refused with their reason
    CheckTracker(checks, physics_fps)             .observe(observation), .goal_reached(), .results(...)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

KINDS = ("reach", "no_crash", "no_errors", "min_fps", "state_equals")
MAX_CHECKS = 16


@dataclass
class Check:
    kind: str
    spec: dict
    reached_at: float | None = None          # reach: the game second it first held
    detail: str = ""


def _problem(spec: dict) -> str:
    kind = spec.get("kind")
    if kind not in KINDS:
        return f"unknown check kind {kind!r} (known: {', '.join(KINDS)})"
    if kind == "reach":
        if bool(spec.get("state")) == bool(spec.get("node")):
            return "reach: give either a state key or a node with a target"
        if spec.get("node"):
            target = spec.get("target")
            if not (isinstance(target, list) and 2 <= len(target) <= 3
                    and all(isinstance(v, (int, float)) for v in target)):
                return "reach: target is [x, y] or [x, y, z]"
        within = spec.get("within_seconds")
        if within is not None and (not isinstance(within, (int, float)) or within <= 0):
            return "reach: within_seconds must be a positive number"
    if kind == "min_fps" and not (isinstance(spec.get("fps"), (int, float)) and spec["fps"] > 0):
        return "min_fps: fps must be a positive number"
    if kind == "state_equals" and not isinstance(spec.get("key"), str):
        return "state_equals: key is the published state key"
    return ""


def parse_checks(specs: list) -> tuple[list[Check], list[str]]:
    checks, problems = [], []
    for spec in (specs or [])[:MAX_CHECKS]:
        problem = _problem(spec) if isinstance(spec, dict) else "a check is a JSON object"
        if problem:
            problems.append(problem)
        else:
            checks.append(Check(kind=spec["kind"], spec=dict(spec)))
    if len(specs or []) > MAX_CHECKS:
        problems.append(f"at most {MAX_CHECKS} checks: the rest ignored")
    return checks, problems


# --------------------------------------------------------------------------------------------------------------- #
# Judging
# --------------------------------------------------------------------------------------------------------------- #

@dataclass
class CheckTracker:
    checks: list[Check]
    physics_fps: int = 60
    last: dict = field(default_factory=dict)

    def observe(self, observation: dict) -> None:
        self.last = observation
        seconds = int(observation.get("frame") or 0) / max(1, self.physics_fps)
        for check in self.checks:
            if check.kind == "reach" and check.reached_at is None and self._holds(check.spec, observation):
                check.reached_at = round(seconds, 3)

    @staticmethod
    def _holds(spec: dict, observation: dict) -> bool:
        if spec.get("state"):
            return bool((observation.get("state") or {}).get(spec["state"]))
        values = (observation.get("nodes") or {}).get(spec["node"]) or {}
        position = values.get(spec.get("property") or "position")
        if not isinstance(position, list) or len(position) < len(spec["target"]):
            return False
        return math.dist(position[:len(spec["target"])], spec["target"]) <= float(spec.get("distance") or 1.0)

    def goal_reached(self) -> bool:
        """Every reach check has held (the episode may stop early); False when there is none."""
        reach = [check for check in self.checks if check.kind == "reach"]
        return bool(reach) and all(check.reached_at is not None for check in reach)

    def results(self, *, crashed: bool, errors: list[str], sim_fps: float | None) -> list[dict]:
        rows = []
        for check in self.checks:
            spec = check.spec
            if check.kind == "reach":
                within = spec.get("within_seconds")
                passed = check.reached_at is not None and (within is None or check.reached_at <= within)
                detail = (f"reached at {check.reached_at} s of game time" if check.reached_at is not None
                          else "never reached")
                if within is not None:
                    detail += f" (limit {within} s)"
            elif check.kind == "no_crash":
                passed, detail = not crashed, "the game crashed" if crashed else "no crash"
            elif check.kind == "no_errors":
                passed = not errors
                detail = f"{len(errors)} error lines, first: {errors[0][:160]}" if errors else "no error line"
            elif check.kind == "min_fps":
                passed = sim_fps is not None and sim_fps >= float(spec["fps"])
                detail = f"{sim_fps} simulated frames per second" if sim_fps is not None else "no frame simulated"
            else:
                state = self.last.get("state") or {}
                passed = spec["key"] in state and state[spec["key"]] == spec.get("value")
                detail = f"{spec['key']} = {state.get(spec['key'])!r} at the end"
            rows.append({"kind": check.kind, "spec": spec, "passed": bool(passed), "detail": detail})
        return rows
