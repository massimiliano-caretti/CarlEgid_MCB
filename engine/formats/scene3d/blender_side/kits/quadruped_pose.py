"""
The procedural quadruped's pose maths (pure Python, no bpy), out of quadruped_motion.py, which plans the motion: the
keys it writes (Keys), the skeleton's rest frames and Blender's pose rule (Rig), the pose the keys give (forward, for
tests and checks), two-bone IK and the small per-frame helpers.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .motion_math import IDENTITY, q_conj, q_mul, q_norm, q_rotate, v_add, v_cross, v_dot, v_len, v_scale, v_sub, \
    v_unit
from .quadruped_geometry import frame_quat, smoothstep

LATERAL = (0.0, 1.0, 0.0)


@dataclass
class Keys:
    frames: int
    rotations: dict = field(default_factory=dict)        # bone -> [basis quaternion per frame]
    hips_location: list = field(default_factory=list)    # the root bone's basis translation per frame
    ribs_scale: list = field(default_factory=list)       # the ribs' scale across (breathing) per frame
    feet: dict = field(default_factory=dict)             # leg -> [world position of the ball of the foot]
    stance: dict = field(default_factory=dict)           # leg -> [planted?]
    gait: list = field(default_factory=list)             # the gait per frame ("still" when it stands)
    reach_misses: int = 0                                # frames where a foot was beyond the leg's reach
    jaw: list = field(default_factory=list)              # the jaw's opening (degrees) per frame
    lids: list = field(default_factory=list)             # the eyelids' closure 0..1 per frame
    sit: list = field(default_factory=list)              # how far it sits 0..1


# --------------------------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------------------------

def _rz(angle: float, v):
    c, s = math.cos(angle), math.sin(angle)
    return (c * v[0] - s * v[1], s * v[0] + c * v[1], v[2])


def _wrap(x: float) -> float:
    return (x + 0.5) % 1.0 - 0.5


def _at(values: list, t_index: float):
    """A per-frame list read at a fractional frame (clamped), linear between frames."""
    n = len(values)
    if t_index <= 0:
        return values[0]
    if t_index >= n - 1:
        return values[-1]
    i = int(t_index)
    f = t_index - i
    a, b = values[i], values[i + 1]
    if isinstance(a, tuple):
        return tuple(x + (y - x) * f for x, y in zip(a, b))
    return a + (b - a) * f


def _bump(t: float, start: float, rise: float, hold: float, fall: float) -> float:
    """0 -> 1 -> 0: up over `rise` from `start`, held `hold`, down over `fall`."""
    if t < start or t > start + rise + hold + fall:
        return 0.0
    if t < start + rise:
        return smoothstep(0.0, 1.0, (t - start) / rise)
    if t < start + rise + hold:
        return 1.0
    return 1.0 - smoothstep(0.0, 1.0, (t - start - rise - hold) / fall)


def _events(rng: random.Random, seconds: float, gap: tuple[float, float], first: tuple[float, float]) -> list[float]:
    out, t = [], rng.uniform(*first)
    while t < seconds:
        out.append(t)
        t += rng.uniform(*gap)
    return out


def _solve_two(j, target, l1: float, l2: float, pole) -> tuple:
    """(knee, end, missed): two bones from j towards target, the knee bending towards `pole`."""
    d_vec = v_sub(target, j)
    d = v_len(d_vec)
    missed = False
    reach = (l1 + l2) * 0.999
    if d > reach:
        target = v_add(j, v_scale(d_vec, reach / d))
        d, missed = reach, True
    d = max(d, abs(l1 - l2) + 1e-6)
    u = v_unit(v_sub(target, j)) if v_len(v_sub(target, j)) > 1e-12 else (0.0, 0.0, -1.0)
    w = v_sub(pole, v_scale(u, v_dot(pole, u)))
    w = v_unit(w) if v_len(w) > 1e-9 else v_unit(v_cross(u, LATERAL))
    cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d)))
    sin_a = math.sqrt(max(0.0, 1 - cos_a * cos_a))
    knee = v_add(j, v_add(v_scale(u, l1 * cos_a), v_scale(w, l1 * sin_a)))
    end = v_add(j, v_scale(u, d))
    return knee, end, missed


# --------------------------------------------------------------------------------------------------------------------
# the skeleton's rest data
# --------------------------------------------------------------------------------------------------------------------

class Rig:
    """Rest frames and lengths of a body's bones, and the pose maths (Blender's: pose = parent pose * (parent rest^-1
    * rest) * basis)."""

    def __init__(self, body):
        self.body = body
        self.bones = {b.name: b for b in body.bones}
        self.order = [b.name for b in body.bones]
        self.rest_q = {b.name: frame_quat(v_sub(b.tail, b.head), b.ref) for b in body.bones}
        self.length = {b.name: v_len(v_sub(b.tail, b.head)) for b in body.bones}
        self.rel = {}
        for b in body.bones:
            parent = self.rest_q[b.parent] if b.parent else IDENTITY
            self.rel[b.name] = q_mul(q_conj(parent), self.rest_q[b.name])

    def child_default(self, name: str, pose_q: dict) -> tuple:
        b = self.bones[name]
        return q_mul(pose_q[b.parent], self.rel[name]) if b.parent else self.rest_q[name]

    def head_of(self, name: str, pose_q: dict, pose_h: dict):
        """Where a bone's head is, from its parent's pose (Blender's unconnected child)."""
        b = self.bones[name]
        p = self.bones[b.parent]
        delta = q_mul(pose_q[p.name], q_conj(self.rest_q[p.name]))
        return v_add(pose_h[p.name], q_rotate(delta, v_sub(b.head, p.head)))

    def point(self, name: str, rest_point, pose_q: dict, pose_h: dict):
        """A rest point carried by bone `name` to its posed place."""
        delta = q_mul(pose_q[name], q_conj(self.rest_q[name]))
        return v_add(pose_h[name], q_rotate(delta, v_sub(rest_point, self.bones[name].head)))

    def basis(self, name: str, pose_q: dict) -> tuple:
        b = self.bones[name]
        parent = pose_q[b.parent] if b.parent else IDENTITY
        rest_parent = self.rest_q[b.parent] if b.parent else IDENTITY
        return q_norm(q_mul(q_mul(q_conj(self.rest_q[name]), rest_parent), q_mul(q_conj(parent), pose_q[name])))


def forward(body, keys: Keys, frame: int, rig: Rig | None = None) -> dict:
    """{bone: (head, rotation)} in the armature's frame, from the keys alone (what Blender will show)."""
    rig = rig or Rig(body)
    pose_q, pose_h = {}, {}
    for name in rig.order:
        b = rig.bones[name]
        basis = keys.rotations[name][frame]
        if not b.parent:
            pose_q[name] = q_mul(rig.rest_q[name], basis)
            pose_h[name] = v_add(b.head, q_rotate(rig.rest_q[name], keys.hips_location[frame]))
        else:
            pose_q[name] = q_mul(q_mul(pose_q[b.parent], rig.rel[name]), basis)
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
    return {name: (pose_h[name], pose_q[name]) for name in rig.order}


def _side_axis(q) -> tuple:
    """The X axis of a frame (a bone's side axis)."""
    return q_rotate(q, (1.0, 0.0, 0.0))


def _turn_lateral(v, angle: float):
    """v turned about the body's side axis (+Y): a positive angle tips a downward vector forwards."""
    c, s = math.cos(angle), math.sin(angle)
    return (v[0] * c - v[2] * s, v[1], v[0] * s + v[2] * c)
