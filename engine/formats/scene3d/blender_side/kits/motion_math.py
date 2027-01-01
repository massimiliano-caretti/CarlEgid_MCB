"""
Small rotation maths for the motion helpers (pure Python, no bpy): quaternions (w, x, y, z), 3-vectors and the
glTF-to-Blender axis change. Kept tiny and exact so the retargeting and the gait maths are unit-tested outside Blender.
"""

from __future__ import annotations

import math

Quat = tuple[float, float, float, float]
Vec = tuple[float, float, float]

IDENTITY: Quat = (1.0, 0.0, 0.0, 0.0)
# glTF is +Y up, Blender +Z up: Blender = Rx(+90 deg) * glTF (what Blender's own glTF importer does)
Y_UP_TO_Z_UP: Quat = (math.sqrt(0.5), math.sqrt(0.5), 0.0, 0.0)


def q_mul(a: Quat, b: Quat) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def q_conj(q: Quat) -> Quat:
    return (q[0], -q[1], -q[2], -q[3])


def q_norm(q: Quat) -> Quat:
    n = math.sqrt(sum(c * c for c in q))
    if n < 1e-12:
        return IDENTITY
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def q_dot(a: Quat, b: Quat) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def q_axis_angle(axis: Vec, angle: float) -> Quat:
    x, y, z = v_unit(axis)
    s = math.sin(angle / 2.0)
    return (math.cos(angle / 2.0), x * s, y * s, z * s)


def q_rotate(q: Quat, v: Vec) -> Vec:
    w, x, y, z = q
    # v' = v + 2w (u x v) + 2 u x (u x v), u = (x, y, z)
    cx, cy, cz = (y * v[2] - z * v[1], z * v[0] - x * v[2], x * v[1] - y * v[0])
    return (v[0] + 2.0 * (w * cx + y * cz - z * cy),
            v[1] + 2.0 * (w * cy + z * cx - x * cz),
            v[2] + 2.0 * (w * cz + x * cy - y * cx))


def q_between(a: Vec, b: Vec) -> Quat:
    """The shortest rotation taking direction a onto direction b."""
    a, b = v_unit(a), v_unit(b)
    d = v_dot(a, b)
    if d > 1.0 - 1e-9:
        return IDENTITY
    if d < -1.0 + 1e-9:                             # opposite: any axis perpendicular to a
        axis = v_cross(a, (1.0, 0.0, 0.0))
        if v_len(axis) < 1e-6:
            axis = v_cross(a, (0.0, 1.0, 0.0))
        return q_axis_angle(axis, math.pi)
    c = v_cross(a, b)
    return q_norm((1.0 + d, c[0], c[1], c[2]))


def q_slerp(a: Quat, b: Quat, t: float) -> Quat:
    d = q_dot(a, b)
    if d < 0.0:
        b, d = (-b[0], -b[1], -b[2], -b[3]), -d
    if d > 0.9995:
        return q_norm(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))
    theta = math.acos(max(-1.0, min(1.0, d)))
    s = math.sin(theta)
    wa, wb = math.sin((1.0 - t) * theta) / s, math.sin(t * theta) / s
    return tuple(wa * a[i] + wb * b[i] for i in range(4))


def q_from_matrix(m) -> Quat:
    """Quaternion of a 3x3 rotation matrix given as rows (also accepts the 3x3 corner of a 4x4)."""
    m00, m01, m02 = m[0][0], m[0][1], m[0][2]
    m10, m11, m12 = m[1][0], m[1][1], m[1][2]
    m20, m21, m22 = m[2][0], m[2][1], m[2][2]
    trace = m00 + m11 + m22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
        q = ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
        q = ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
        q = ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)
    return q_norm(q)


def q_continuous(seq: list[Quat]) -> list[Quat]:
    """The same rotations with signs chosen so consecutive keys never flip (no spins when Blender interpolates)."""
    out: list[Quat] = []
    for q in seq:
        if out and q_dot(out[-1], q) < 0.0:
            q = (-q[0], -q[1], -q[2], -q[3])
        out.append(q)
    return out


def q_angle(q: Quat) -> float:
    """The rotation angle of q in radians (0..pi)."""
    return 2.0 * math.acos(min(1.0, abs(q_norm(q)[0])))


def v_add(a: Vec, b: Vec) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a: Vec, k: float) -> Vec:
    return (a[0] * k, a[1] * k, a[2] * k)


def v_dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def v_len(a: Vec) -> float:
    return math.sqrt(v_dot(a, a))


def v_unit(a: Vec) -> Vec:
    n = v_len(a)
    return (0.0, 0.0, 1.0) if n < 1e-12 else (a[0] / n, a[1] / n, a[2] / n)


def v_lerp(a: Vec, b: Vec, t: float) -> Vec:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def to_z_up_vec(v: Vec) -> Vec:
    """A glTF (+Y up) position in Blender's +Z-up frame: (x, y, z) -> (x, -z, y)."""
    return (v[0], -v[2], v[1])


def to_z_up_quat(q: Quat) -> Quat:
    """A glTF world rotation in Blender's frame: C q C^-1 (C = Rx(+90 deg))."""
    return q_mul(q_mul(Y_UP_TO_Z_UP, q), q_conj(Y_UP_TO_Z_UP))
