"""
A procedural run and walk loop (pure Python) for when the CC0 animation library is not installed: the actors kit
never fails for lack of assets, it says so in its notes and uses these.

The loop is written as world rotations of the MPFB "game_engine" bones (the same form a retargeted clip has), so it
goes through the same stride / ground / time-warp / foot-lock steps (motion_gait, motion_footlock). Angles follow
the usual sagittal-plane curves of human gait: hip flexion as a cosine, a knee bump in stance and a big one in swing,
the sole flat while planted, heel-strike and toe-off pitches, arms swinging against the legs, a forward lean.
"""

from __future__ import annotations

import math

from .motion_math import Quat, q_axis_angle, q_between, q_conj, q_mul, q_rotate
from .motion_retarget import Cycle, TargetRest

X, Y, Z = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
STYLES = {
    #        hip mean/amp, knee stance/swing, swing peak, arm swing, elbow, lean, twist, abduction, loop s
    "run": dict(hip=(6.0, 26.0), knee=(28.0, 95.0), peak=0.62, arm=24.0, elbow=88.0, lean=9.0, twist=6.0,
                abduct=14.0, duration=0.70, toe_off=0.36),
    "walk": dict(hip=(5.0, 19.0), knee=(14.0, 58.0), peak=0.72, arm=14.0, elbow=16.0, lean=2.5, twist=4.0,
                 abduct=9.0, duration=1.10, toe_off=0.60),
}


def _bump(phase: float, centre: float, width: float) -> float:
    """A raised-cosine bump of height 1 at centre, 0 beyond +-width (phase wraps at 1)."""
    d = (phase - centre + 0.5) % 1.0 - 0.5
    return 0.5 + 0.5 * math.cos(math.pi * d / width) if abs(d) < width else 0.0


def _rx(degrees: float) -> Quat:
    return q_axis_angle(X, math.radians(degrees))


def _leg(style: dict, phase: float) -> tuple[float, float, float, float]:
    """(hip flexion, knee flexion, foot pitch, toe pitch) in degrees at a leg's phase (0 = heel strike)."""
    mean, amp = style["hip"]
    hip = mean + amp * math.cos(2.0 * math.pi * phase)
    knee = style["knee"][0] * _bump(phase, 0.14, 0.16) + style["knee"][1] * _bump(phase, style["peak"], 0.24) + 4.0
    off = style["toe_off"]
    strike = -8.0 * _bump(phase, 0.0, 0.08)                 # toes up around the heel strike (both sides of it)
    if phase < off:                                        # stance: flat, then the push-off pitch
        foot = strike + 28.0 * max(0.0, (phase - off + 0.12) / 0.12) ** 2
        toe = 0.0
    else:                                                  # swing: toes drop after the push-off, come back up
        foot = strike + 28.0 * max(0.0, 1.0 - (phase - off) / 0.18) + 6.0 * _bump(phase, 0.8, 0.12)
        toe = foot * 0.4
    return hip, knee, foot, toe


def procedural_cycle(target: TargetRest, kind: str = "run", sample_rate: float = 30.0) -> Cycle:
    """One loop of a procedural run ("run") or walk ("walk") on the target rig."""
    style = STYLES["walk" if kind == "walk" else "run"]
    bones = target.by_name()
    samples = max(8, round(style["duration"] * sample_rate))
    rotations = []
    for k in range(samples):
        phase = (k / samples + 0.1) % 1.0              # the seam falls just after a heel strike: no jump
        world: dict[str, Quat] = {}
        twist = style["twist"] * math.cos(2.0 * math.pi * phase)
        lean = _rx(style["lean"])
        for side, offset, sign in (("l", 0.0, 1.0), ("r", 0.5, -1.0)):
            hip, knee, foot, toe = _leg(style, (phase + offset) % 1.0)
            for name, angle in ((f"thigh_{side}", -hip), (f"calf_{side}", -hip + knee),
                                (f"foot_{side}", foot), (f"ball_{side}", toe)):
                if name in bones:
                    world[name] = q_mul(_rx(angle), bones[name].rot)
            swing = -style["arm"] * math.cos(2.0 * math.pi * (phase + offset))   # against the leg
            _arm(world, bones, side, sign, style, swing, lean)
        spine_twist = q_axis_angle(Z, math.radians(-twist))
        for name, share in (("pelvis", 0.3), ("spine_01", 0.5), ("spine_02", 0.75), ("spine_03", 1.0)):
            if name in bones:
                tilt = _rx(style["lean"] * share)
                turn = q_axis_angle(Z, math.radians(twist * (0.6 if name == "pelvis" else -0.4 * share)))
                world[name] = q_mul(q_mul(turn, tilt), bones[name].rot)
        for name in ("neck_01", "head"):                   # the head looks ahead: undo most of the lean and twist
            if name in bones:
                world[name] = q_mul(q_mul(q_conj(spine_twist), _rx(style["lean"] * 0.2)), bones[name].rot)
        for bone in target.bones:                          # everything else is carried by its parent
            if bone.name not in world:
                if bone.parent in world:
                    parent = bones[bone.parent]
                    world[bone.name] = q_mul(world[bone.parent], q_mul(q_conj(parent.rot), bone.rot))
                else:
                    world[bone.name] = bone.rot
        rotations.append(world)
    pelvis = [(0.0, 0.0, 0.0)] * samples
    return Cycle(f"procedural_{kind}", samples / sample_rate, rotations, pelvis, [f"procedural {kind}"])


def _arm(world: dict, bones: dict, side: str, sign: float, style: dict, swing: float, lean: Quat) -> None:
    """Upper arm hanging slightly out and swinging (forward = towards -Y), forearm bent by the elbow angle."""
    upper, lower = bones.get(f"upperarm_{side}"), bones.get(f"lowerarm_{side}")
    if not upper or not lower:
        return
    abduct = math.radians(style["abduct"])
    hang = (sign * math.sin(abduct), 0.0, -math.cos(abduct))
    upper_dir = q_rotate(lean, q_rotate(_rx(-swing), hang))
    fore_dir = q_rotate(lean, q_rotate(_rx(-(swing + style["elbow"])), hang))
    rest_upper = _dir(upper)
    rest_lower = _dir(lower)
    world[upper.name] = q_mul(q_between(rest_upper, upper_dir), upper.rot)
    world[lower.name] = q_mul(q_between(rest_lower, fore_dir), lower.rot)


def _dir(bone) -> tuple[float, float, float]:
    return (bone.tail[0] - bone.head[0], bone.tail[1] - bone.head[1], bone.tail[2] - bone.head[2])
