"""
The procedural quadruped's pieces (pure Python, no bpy), out of quadruped_body.py, which assembles them: skin weights
along bone chains, the skeleton's key points from a species' data, and the meshes of the trunk, the head, the legs,
the tail, the ears and the eyes (with the eyelids' blink angle), and the coat masks the "coat" material reads.
"""

from __future__ import annotations

import math

from .meshes import ellipsoid, sphere, tube
from .motion_math import v_add, v_cross, v_scale, v_sub, v_unit
from .quadruped_geometry import cap, lerp, loft, path, rotate, shell, smoothstep

LID_OPEN_BACK = math.radians(62.0)      # the open eyelid's pole: this far behind straight up (the iris is clear)
LID_REACH = math.radians(94.0)          # the eyelid covers this much round its pole


# --------------------------------------------------------------------------------------------------------------------
# weights
# --------------------------------------------------------------------------------------------------------------------

def _chain_weights(s_values: list, chain: list[tuple[str, float, float]], blend: float) -> dict:
    """{bone: [weight]} for vertices at arc lengths s along a chain of (bone, s0, s1): each its bone's, blended
    smoothly with the next across a window of `blend` round every joint."""
    out = {name: [0.0] * len(s_values) for name, _a, _b in chain}
    for i, s in enumerate(s_values):
        for k, (name, s0, s1) in enumerate(chain):
            if s <= s1 or k == len(chain) - 1:
                w_here = 1.0
                if k + 1 < len(chain) and s > s1 - blend:
                    t = smoothstep(s1 - blend, s1 + blend, s)
                    out[chain[k + 1][0]][i] += t
                    w_here = 1.0 - t
                if k > 0 and s < s0 + blend:
                    t = smoothstep(s0 - blend, s0 + blend, s)
                    out[chain[k - 1][0]][i] += (1.0 - t) * w_here
                    w_here *= t
                out[name][i] += w_here
                break
    return out


def _rigid(name: str, n: int) -> dict:
    return {name: [1.0] * n}


def _normalised(weights: dict, n: int) -> dict:
    totals = [sum(w[i] for w in weights.values()) for i in range(n)]
    return {name: [w[i] / totals[i] if totals[i] > 1e-9 else 0.0 for i in range(n)] for name, w in weights.items()
            if any(v > 1e-6 for v in w)}


# --------------------------------------------------------------------------------------------------------------------
# the natural body (withers height 1)
# --------------------------------------------------------------------------------------------------------------------

def _leg_side(side: str) -> float:
    return 1.0 if side == "L" else -1.0


def _skeleton_points(sp: dict) -> dict:
    """The key points of the body at withers height 1: trunk line, neck, head, legs."""
    T, D = sp["trunk"], sp["chest"]
    croup = sp["croup"]
    width = sp["wide"] * D
    x_rump, x_front = -T / 2, T / 2
    back = lambda x: croup + (1.0 - croup) * smoothstep(x_rump, x_front - 0.2 * T, x)        # noqa: E731
    shoulder_x = x_front - 0.17 * T + sp["shoulder"][0]
    hip_x = x_rump + 0.20 * T + sp["hip"][0]
    neck_len, neck_up = sp["neck"]
    head_len, muzzle, skull, depth = sp["head"]
    a = math.radians(neck_up)
    neck_base = (x_front - 0.10 * T, 0.0, 1.0 - 0.36 * D)
    neck_dir = (math.cos(a), 0.0, math.sin(a))
    neck_end = v_add(neck_base, v_scale(neck_dir, neck_len + 0.22 * D))
    dip = math.radians(0.5 * neck_up + 8.0)
    head_dir = (math.cos(dip), 0.0, -math.sin(dip))
    head_back = v_add(neck_end, v_scale(head_dir, -0.12 * head_len))
    nose = v_add(head_back, v_scale(head_dir, head_len))
    return {"T": T, "D": D, "width": width, "x_rump": x_rump, "x_front": x_front, "back": back,
            "shoulder_x": shoulder_x, "hip_x": hip_x, "neck_base": neck_base, "neck_end": neck_end,
            "neck_dir": neck_dir, "head_back": head_back, "nose": nose, "head_dir": head_dir,
            "head_len": head_len, "muzzle": muzzle, "skull": skull, "head_depth": depth * head_len,
            "skull_w": skull * head_len, "leg_y": 0.30 * width}


def _trunk(sp: dict, p: dict):
    """The trunk and the neck: one loft from behind the rump through the chest up the neck into the head."""
    T, D, width, back = p["T"], p["D"], p["width"], p["back"]
    tuck, x0 = sp["tuck"], p["x_rump"]
    rows = []                         # (x along the trunk, half width, half depth)
    for u, hd, hw in ((0.0, 0.34, 0.34), (0.035, 0.72, 0.66), (0.10, 0.90, 0.86), (0.24, 0.92, 0.90),
                      (0.44, 0.92 * tuck + 0.06, 0.86), (0.62, 0.97, 0.95), (0.80, 1.0, 1.0)):
        x = x0 + u * T
        hh = D / 2 * hd
        if sp.get("hump") and 0.35 < u < 0.7:
            hh *= 1.18
        rows.append(((x, 0.0, back(x) - hh), (width / 2 * hw, hh)))
    neck_r = max(0.28 * D, 0.55 * p["head_depth"] * 0.5 + 0.05)
    base, end, ndir = p["neck_base"], p["neck_end"], p["neck_dir"]
    rows.append((v_add(base, v_scale(ndir, 0.12 * D)), (width / 2 * 0.80, 0.42 * D)))
    rows.append((lerp(base, end, 0.55), (neck_r * 0.95, neck_r * 1.12)))
    rows.append((v_add(end, v_scale(ndir, -0.02)), (neck_r * 0.82, neck_r * 0.95)))
    points = [(*c, hw, hh) for c, (hw, hh) in rows]
    sampled = path(points, 34)
    centres = [q[:3] for q in sampled]
    radii = [(max(0.01, q[3]), max(0.01, q[4])) for q in sampled]
    flat = [0.12 * smoothstep(0.15, 0.4, i / 33) * (1 - smoothstep(0.7, 0.85, i / 33)) for i in range(34)]
    return loft(centres, radii, (0.0, 0.0, 1.0), ring=20, power=2.3, flatten=flat)


def _head(sp: dict, p: dict):
    """The skull and the upper muzzle (its underside is the mouth line), and the lower jaw."""
    hb, hdir, L = p["head_back"], p["head_dir"], p["head_len"]
    hd, sw, mz = p["head_depth"], p["skull_w"], p["muzzle"]
    up = v_unit(v_cross(v_cross(hdir, (0.0, 0.0, 1.0)), hdir))          # the head's own up
    stop = 1.0 - mz
    snout = sp.get("snout")
    rows = []
    for u, rh, rw, dz in ((0.0, 0.42, 0.42, 0.0), (0.08, 0.86, 0.84, 0.0), (0.26, 1.0, 1.0, 0.0),
                          (stop - 0.06, 0.90, 0.88, 0.02), (stop + 0.10 * mz, 0.66, 0.58, -0.06),
                          (stop + 0.55 * mz, 0.50, 0.44 if not snout else 0.5, -0.10),
                          (0.97, 0.40 if not snout else 0.48, 0.32 if not snout else 0.46, -0.11),
                          (1.0, 0.24 if not snout else 0.44, 0.2 if not snout else 0.42, -0.11)):
        c = v_add(v_add(hb, v_scale(hdir, u * L)), v_scale(up, dz * hd))
        rows.append((*c, sw / 2 * rw, hd / 2 * rh))
    sampled = path(rows, 22)
    head = loft([q[:3] for q in sampled], [(max(0.004, q[3]), max(0.004, q[4])) for q in sampled], up, ring=18,
                power=2.2, flatten=[0.25 * smoothstep(0.45, 0.7, i / 21) for i in range(22)])
    mouth_z = -0.27 * hd                                                 # the upper muzzle's underside
    jaw_rows = []
    for u, rh, rw in ((0.34, 0.30, 0.62), (0.55, 0.24, 0.50), (0.80, 0.18, 0.40), (0.95, 0.12, 0.28)):
        c = v_add(v_add(hb, v_scale(hdir, u * L)), v_scale(up, mouth_z - rh * hd * 0.45))
        jaw_rows.append((*c, sw / 2 * rw * 0.8, hd * rh * 0.5))
    jaw_s = path(jaw_rows, 12)
    jaw = loft([q[:3] for q in jaw_s], [(max(0.004, q[3]), max(0.004, q[4])) for q in jaw_s], up, ring=14,
               power=2.2)
    pivot = v_add(v_add(hb, v_scale(hdir, 0.30 * L)), v_scale(up, mouth_z + 0.02 * hd))
    chin = v_add(v_add(hb, v_scale(hdir, 0.95 * L)), v_scale(up, mouth_z - 0.1 * hd))
    return head, jaw, up, pivot, chin, mouth_z


def _leg_chain(sp: dict, p: dict, leg: str) -> list:
    """The rest joints of one leg (front: withers top, shoulder, elbow, wrist, ball, toe tip; hind: hip, stifle,
    hock, ball, toe tip)."""
    side = _leg_side(leg[-1])
    y = side * p["leg_y"]
    if leg.startswith("front"):
        sx, sz = p["shoulder_x"], sp["shoulder"][1]
        joints = [(sx + 0.10, y * 0.7, 0.97), (sx, y, sz)]
        joints += [(sx + dx, y, z) for dx, z in sp["front"]]
    else:
        hx, hz = p["hip_x"], sp["hip"][1] * max(1.0, sp["croup"]) ** 0.5
        joints = [(hx, y, hz)] + [(hx + dx, y, z) for dx, z in sp["hind"]]
    return joints


def _leg(sp: dict, joints: list, front: bool):
    """A leg as a loft down its joints (thick at the top, inside the body), and its paw or hoof."""
    r = sp["leg_r"]
    chain = joints[1:] if front else joints
    top = v_add(chain[0], (0.0, 0.0, 0.16 if front else 0.12))
    # radii (lateral half width, fore-aft half depth) at the top, each joint and the ball
    if front:
        prof = [(r * 1.15, r * 1.7), (r * 1.05, r * 1.45), (r * 0.82, r * 0.95), (r * 0.62, r * 0.66),
                (r * 0.55, r * 0.58), (r * 0.5, r * 0.5)]
    else:
        prof = [(r * 1.35, r * 2.2), (r * 1.25, r * 2.0), (r * 0.9, r * 1.25), (r * 0.6, r * 0.7),
                (r * 0.52, r * 0.56), (r * 0.5, r * 0.5)]
    points = [top] + chain[:-1]
    rows = [(*pt, a, b) for pt, (a, b) in zip(points, prof)]
    sampled = path(rows, 26)
    mesh = loft([q[:3] for q in sampled], [(q[3], q[4]) for q in sampled], (1.0, 0.0, 0.0), ring=12, power=2.1)
    ball, tip = chain[-2], chain[-1]
    if sp["foot"] == "hoof":
        hoof = tube((ball[0], ball[1], ball[2] + r * 0.2), (tip[0] + r * 0.2, tip[1], 0.0), r * 0.62, 10, r * 0.82)
        paw = None
    else:
        length = math.dist(ball, tip) + r
        centre = lerp(ball, tip, 0.55)
        paw = ellipsoid(length * 0.62, r * 0.95, r * 0.62, (centre[0], centre[1], max(r * 0.6, centre[2])), 7, 12)
        hoof = None
    return mesh, paw, hoof, top


def _tail(sp: dict, p: dict):
    length, r0, r1, carry, curl, bushy = sp["tail"]
    start = (p["x_rump"] + 0.06 * p["T"], 0.0, p["back"](p["x_rump"]) - 0.12 * p["D"])
    n = 6 if length > 0.5 else 3
    points, direction = [start], math.radians(180.0 - carry)
    seg = length / n
    for i in range(n):
        bend = math.radians(curl) * (i / max(1, n - 1)) ** 1.5 / max(1, n - 1) * 2.0
        direction += bend
        last = points[-1]
        points.append((last[0] + seg * math.cos(direction), 0.0, last[2] + seg * math.sin(direction)))
    for i, pt in enumerate(points):                              # never through the ground
        points[i] = (pt[0], pt[1], max(0.08 + 0.02 * i, pt[2]))
    radii = []
    tuft = sp.get("tuft")
    for i in range(len(points)):
        t = i / (len(points) - 1)
        rr = r0 + (r1 - r0) * t
        if bushy > 1.0:
            rr *= 1.0 + (bushy - 1.0) * math.sin(math.pi * min(1.0, 0.15 + 0.85 * t)) ** 0.8
        if tuft and t > 0.8:
            rr *= 1.0 + 1.6 * smoothstep(0.8, 0.95, t)
        radii.append(rr)
    rows = [(*pt, rr, rr) for pt, rr in zip(points, radii)]
    sampled = path(rows, 6 * n + 4)
    mesh = loft([q[:3] for q in sampled], [(q[3], q[4]) for q in sampled], (0.0, 0.0, 1.0), ring=10, power=2.0)
    return mesh, points


def _ear(sp: dict, p: dict, head_up, side: float):
    shape, length, width, out = sp["ears"]
    hb, hdir, L = p["head_back"], p["head_dir"], p["head_len"]
    hd, sw = p["head_depth"], p["skull_w"]
    at = {"floppy": 0.24, "long": 0.16, "round": 0.18, "leaf": 0.16}.get(shape, 0.2)
    lateral = (0.0, side, 0.0)
    base = v_add(v_add(hb, v_scale(hdir, at * L)), v_add(v_scale(head_up, 0.36 * hd), v_scale(lateral, 0.30 * sw)))
    o = math.radians(out)
    if shape == "floppy":
        axis = v_unit(v_add(v_scale(lateral, 0.55), (0.05, 0.0, -1.0)))
        base = v_add(base, v_scale(lateral, 0.12 * sw))
    elif shape == "long":
        axis = v_unit(v_add(v_scale(head_up, math.cos(o)), v_add(v_scale(lateral, math.sin(o)), (-0.25, 0.0, 0.0))))
    else:
        axis = v_unit(v_add(v_scale(head_up, math.cos(o)), v_add(v_scale(lateral, math.sin(o)), (-0.08, 0.0, 0.0))))
    facing = v_unit(v_sub(hdir, v_scale(axis, hdir[0] * axis[0] + hdir[2] * axis[2])))   # the open side, forwards
    across = v_unit(v_cross(axis, facing))
    n = 7
    outer_v, outer_f = [], []
    profile = {"pointed": lambda t: math.sin(math.pi * min(1.0, 0.5 + 0.5 * t)) * (1 - t) ** 0.3 + 0.02,
               "round": lambda t: math.sqrt(max(0.0, 1 - (2 * t - 1) ** 2)) * 0.9 + 0.05 * (1 - t),
               "floppy": lambda t: math.sqrt(max(0.0, 1 - (2 * t - 1) ** 2)) * 0.9 + 0.1 * (1 - t),
               "long": lambda t: math.sin(math.pi * min(1.0, 0.25 + 0.75 * t)) ** 0.7 * (1 - 0.6 * t ** 4) + 0.03,
               "leaf": lambda t: math.sin(math.pi * min(1.0, 0.35 + 0.65 * t)) ** 0.8 + 0.03}[shape]
    rows = []
    for i in range(n):
        t = i / (n - 1)
        half = width * 0.5 * profile(t)
        rows.append((v_add(base, v_scale(axis, length * t)), half))
    columns = 5
    for centre, half in rows:                      # a cupped ear: the middle set back, thicker at the base
        for j in range(columns):
            c = (j / (columns - 1)) * 2 - 1
            depth = -0.35 * half * (1 - c * c)
            outer_v.append(v_add(centre, v_add(v_scale(across, c * half), v_scale(facing, depth))))
    thick = max(0.008, 0.10 * width)
    inner_v = [v_add(v, v_scale(facing, -thick * (1 - 0.6 * (k // columns) / (n - 1)))) for k, v in
               enumerate(outer_v)]
    verts = outer_v + inner_v
    m = len(outer_v)
    for i in range(n - 1):
        for j in range(columns - 1):
            a, b = i * columns + j, (i + 1) * columns + j
            outer_f.append((a, a + 1, b + 1, b))
            outer_f.append((m + a, m + b, m + b + 1, m + a + 1))
    for i in range(n - 1):                         # the rims
        for j in (0, columns - 1):
            a, b = i * columns + j, (i + 1) * columns + j
            outer_f.append((a, b, m + b, m + a) if j == 0 else (b, a, m + a, m + b))
    for j in range(columns - 1):
        outer_f.append((j + 1, j, m + j, m + j + 1))
        top = (n - 1) * columns
        outer_f.append((top + j, top + j + 1, m + top + j + 1, m + top + j))
    inside_v, inside_f = [], []
    for i in range(1, n - 1):
        centre, half = rows[i]
        for j in range(3):
            c = (j - 1) * 0.62
            depth = -0.35 * half * (1 - c * c) + 0.02 * width
            inside_v.append(v_add(centre, v_add(v_scale(across, c * half), v_scale(facing, depth))))
    for i in range(n - 3):
        for j in range(2):
            a, b = i * 3 + j, (i + 1) * 3 + j
            inside_f.append((a, a + 1, b + 1, b))
    tip = v_add(base, v_scale(axis, length))
    return (verts, outer_f), (inside_v, inside_f), base, tip, facing


def _eye(sp: dict, p: dict, head_up, side: float):
    radius_k, outwards, iris_rgb, pupil = sp["eyes"]
    hb, hdir, L = p["head_back"], p["head_dir"], p["head_len"]
    hd, sw, mz = p["head_depth"], p["skull_w"], p["muzzle"]
    r = radius_k * L
    u = max(0.30, 1.0 - mz - 0.07)
    lateral = (0.0, side, 0.0)
    a = math.radians(outwards)
    look = v_unit(v_add(v_scale(hdir, math.cos(a)), v_add(v_scale(lateral, math.sin(a)), v_scale(head_up, 0.08))))
    frontal = outwards < 30                                      # a hunter's eyes: on the face, close together
    out = v_scale(lateral, (0.31 if frontal else 0.40) * sw)
    if frontal:
        u = max(0.30, 1.0 - mz - 0.03)
    surface = v_add(v_add(hb, v_scale(hdir, u * L)), v_add(v_scale(head_up, (0.20 if frontal else 0.16) * hd), out))
    centre = v_add(surface, v_scale(look, -0.35 * r))
    upv = v_unit(v_sub(head_up, v_scale(look, look[0] * head_up[0] + look[1] * head_up[1] + look[2] * head_up[2])))
    across = v_unit(v_cross(upv, look))
    axes = (look, across, upv)
    ball = sphere(r, centre, 10, 16)
    iris = cap(centre, axes, r * 1.015, math.radians(54.0), math.radians(54.0), 4, 20)
    ax, az = {"slit": (11.0, 46.0), "round": (24.0, 24.0), "bar": (40.0, 13.0)}[pupil]
    if iris_rgb[0] + iris_rgb[1] + iris_rgb[2] < 0.1:           # dark eyes: a round pupil, just darker
        ax, az = 30.0, 30.0
    pupil_mesh = cap(centre, axes, r * 1.03, math.radians(ax), math.radians(az), 3, 16)
    glint_dir = v_unit(v_add(look, v_add(v_scale(upv, 0.45), v_scale(across, -0.25 * side))))
    glint = sphere(r * 0.12, v_add(centre, v_scale(glint_dir, r * 1.0)), 4, 8)
    lid_axis = v_unit(v_cross(look, upv))                     # the eyelid turns about the eye's side axis
    pole_open = _lid_pole(upv, look)
    lid = shell(centre, pole_open, r * 1.07, LID_REACH, 6, 18, thickness=r * 0.05)
    return {"ball": ball, "iris": iris, "pupil": pupil_mesh, "glint": glint, "lid": lid, "centre": centre, "r": r,
            "look": look, "up": upv, "lid_axis": lid_axis, "iris_rgb": iris_rgb}


def _lid_pole(up, look):
    """The open eyelid's pole: up, leaning back away from the look direction (the iris and the pupil are clear)."""
    return v_unit(v_sub(v_scale(up, math.cos(LID_OPEN_BACK)), v_scale(look, math.sin(LID_OPEN_BACK))))


def lid_angle_closed(eye: dict) -> float:
    """The eyelid's turn (radians, about its bone's axis) that brings its pole onto the look direction: closed."""
    pole_open = _lid_pole(eye["up"], eye["look"])
    best, best_d = 0.0, 9.0
    for k in range(-360, 361):
        a = math.radians(k * 0.5)
        d = math.dist(rotate(pole_open, eye["lid_axis"], a), eye["look"])
        if d < best_d:
            best, best_d = a, d
    return best


def _coat_masks(verts, s, across, kind: str, sp: dict, extra=None) -> dict:
    """The per-vertex masks the coat material reads: under (pale underside), points (dark socks), tip (tail tip),
    plain (no pattern: the muzzle, the jaw)."""
    under, points, tip, plain = [], [], [], []
    for i, v in enumerate(verts):
        cy, cz = across[i] if i < len(across) else (0.0, 0.0)
        u, p, t, q = 0.0, 0.0, 0.0, 0.0
        if kind == "trunk":
            u = smoothstep(-0.15, -0.75, cz)
        elif kind == "leg":
            inside = smoothstep(0.2, 0.9, -cy * extra) if extra else 0.0
            u = 0.55 * inside * smoothstep(0.15, 0.45, v[2])
            p = smoothstep(0.42, 0.22, v[2])
        elif kind == "tail":
            u = 0.5 * smoothstep(-0.2, -0.8, cz)
            t = smoothstep(0.72, 0.86, s[i] / (extra or 1.0))
        elif kind == "head":
            along = s[i] / (extra or 1.0)
            u = smoothstep(-0.35, -0.85, cz) * smoothstep(0.35, 0.7, along)
            q = smoothstep(0.55, 0.75, along)
        elif kind == "jaw":
            u, q = 0.85, 1.0
        elif kind == "ear":
            p = 1.0
        under.append(u)
        points.append(p)
        tip.append(t)
        plain.append(q)
    return {"under": under, "points": points, "tip": tip, "plain": plain}
