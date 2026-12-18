"""
The procedural quadruped's body (pure Python, no bpy): a skeleton and skinned parts built from a species' data
(quadruped_species.py), at its natural proportions, then fitted to the item's size (origin at the bottom centre,
forward +X, like every animal of the library).

    body = build(key, size, color, variant=None, color_asked=False) -> Body
    body.bones        [Bone] parents first: name, parent, head, tail, ref (the bone's Z), deform
    body.parts        [lib_parts.Part] with skin weights ({bone: [weight per vertex]}) and coat masks
    body.joints       the points the motion needs: hip and shoulder joints, the feet's rest places, lengths
    static_builder(key) -> builder(size, color, material, rng, **_)    the library's still form (lib_registry)

Parts: "body" (trunk and neck, one smooth loft), "head" (skull and upper muzzle), "jaw", "ear{side}", "leg{k}"
(k: 0 front left, 1 front right, 2 hind left, 3 hind right), "paw{k}", "tail", the eyes ("eye{side}" eyeball,
"iris{side}", "pupil{side}", "glint{side}"), "lid{side}" (the upper eyelids that blink), "nose", "mouth" (inside,
dark red), "tongue", "teeth", optional "whiskers", "mane", "antlers" / "horns". The coat parts use the "coat"
material (materials_coat.py): the base colour, the paler underside, the pattern and the points read from per-vertex
masks ("under", "points", "tip", "plain") and the vertices' rest places (quadruped_rig.py writes them as "coat_co"),
so the coat stays on the skin as it moves.

Bones: hips (the root), spine, chest, ribs (breathing), neck1, neck2, head, jaw, ear.L/R, lid.L/R, tail1..n, and per
leg: front scapula, upperarm, forearm, metacarpus, fingers; hind thigh, shin, metatarsus, toes. Side L is +Y.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache

from .lib_parts import Part, tint
from .meshes import ellipsoid, merge, sphere, tube
from .motion_math import v_add, v_cross, v_len, v_scale, v_sub, v_unit
from .quadruped_geometry import cap, lerp, loft, path, rotate, shell, smoothstep
from .quadruped_species import species

LEGS = ("front.L", "front.R", "hind.L", "hind.R")
FRONT_BONES = ("scapula", "upperarm", "forearm", "metacarpus", "fingers")
HIND_BONES = ("thigh", "shin", "metatarsus", "toes")
HOOF = (0.035, 0.03, 0.028)
SCLERA = (0.05, 0.04, 0.035)
MOUTH = (0.18, 0.02, 0.025)
TONGUE = (0.62, 0.20, 0.22)
TOOTH = (0.80, 0.78, 0.70)
WHISKER = (0.75, 0.74, 0.70)
LID_OPEN_BACK = math.radians(62.0)      # the open eyelid's pole: this far behind straight up (the iris is clear)
LID_REACH = math.radians(94.0)          # the eyelid covers this much round its pole


@dataclass
class Bone:
    name: str
    parent: str
    head: tuple
    tail: tuple
    ref: tuple                          # the direction the bone's Z points to (its roll)
    deform: bool = True


@dataclass
class Body:
    key: str
    size: tuple
    bones: list = field(default_factory=list)
    parts: list = field(default_factory=list)
    joints: dict = field(default_factory=dict)
    spec: dict = field(default_factory=dict)

    def bone(self, name: str) -> Bone:
        return next(b for b in self.bones if b.name == name)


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


@lru_cache(maxsize=64)
def _natural(key: str) -> tuple:
    """The species at withers height 1: (bones, parts as (name, kind, verts, faces, weights, masks, extra), joints)."""
    sp = species(key)
    p = _skeleton_points(sp)
    T, D, back = p["T"], p["D"], p["back"]
    bones: list[Bone] = []
    parts: list = []
    lateral = (0.0, 1.0, 0.0)

    def ref_of(head, tail):
        return v_cross(v_unit(v_sub(tail, head)), lateral)

    # ---- trunk and neck: hips, spine, chest, neck1, neck2 along the loft's path
    trunk = _trunk(sp, p)
    centres = [st[0] for st in trunk.stations]
    s_values = [st[6] for st in trunk.stations]
    total = s_values[-1]
    x_mid = p["x_rump"] + 0.45 * T
    x_chest = p["x_front"] - 0.12 * T
    spine_z = lambda x: back(x) - 0.24 * D                       # noqa: E731
    hips_head = (p["x_rump"] + 0.08 * T, 0.0, spine_z(p["x_rump"] + 0.08 * T))
    spine_head = (x_mid, 0.0, spine_z(x_mid))
    chest_head = (x_chest, 0.0, spine_z(x_chest) + 0.02)
    neck1_head = v_add(p["neck_base"], v_scale(p["neck_dir"], 0.05 * D))
    neck2_head = lerp(neck1_head, p["neck_end"], 0.5)
    head_head = p["neck_end"]
    bones += [Bone("hips", "", hips_head, spine_head, ref_of(hips_head, spine_head)),
              Bone("spine", "hips", spine_head, chest_head, ref_of(spine_head, chest_head)),
              Bone("chest", "spine", chest_head, neck1_head, ref_of(chest_head, neck1_head)),
              Bone("neck1", "chest", neck1_head, neck2_head, ref_of(neck1_head, neck2_head)),
              Bone("neck2", "neck1", neck2_head, head_head, ref_of(neck2_head, head_head))]
    ribs_head = (x_mid + 0.1 * T, 0.0, back(x_mid + 0.1 * T) - 0.5 * D)
    bones.append(Bone("ribs", "spine", ribs_head, v_add(ribs_head, (0.3 * T, 0.0, 0.0)), (0.0, 0.0, 1.0)))

    def s_near(point):
        return s_values[min(range(len(centres)), key=lambda i: math.dist(centres[i], point))]

    chain = [("hips", 0.0, s_near(spine_head)), ("spine", s_near(spine_head), s_near(chest_head)),
             ("chest", s_near(chest_head), s_near(neck1_head)), ("neck1", s_near(neck1_head), s_near(neck2_head)),
             ("neck2", s_near(neck2_head), total)]
    weights = _chain_weights(trunk.s, chain, 0.10 * T)
    rib_s, rib_w = s_near((x_mid + 0.22 * T, 0.0, 0.0)), 0.25 * T
    weights["ribs"] = [0.55 * max(0.0, 1 - abs(s - rib_s) / rib_w)
                       * (0.5 + 0.5 * smoothstep(0.6, -0.6, trunk.across[i][1])) for i, s in enumerate(trunk.s)]
    joints: dict = {}
    legs = {}
    for leg in LEGS:
        legs[leg] = _leg_chain(sp, p, leg)
    for leg in ("hind.L", "hind.R"):                             # the skin over the hips follows the thigh
        hip = legs[leg][0]
        name = f"thigh.{leg[-1]}"
        weights[name] = [0.45 * max(0.0, 1 - math.dist(v, hip) / (0.42 * D)) ** 2
                         * (1.0 if v[2] < hip[2] + 0.1 else 0.4)
                         if (v[1] > 0) == (hip[1] > 0) else 0.0 for v in trunk.verts]
    for leg in ("front.L", "front.R"):
        shoulder = legs[leg][1]
        name = f"upperarm.{leg[-1]}"
        weights[name] = [0.35 * max(0.0, 1 - math.dist(v, shoulder) / (0.38 * D)) ** 2
                         if (v[1] > 0) == (shoulder[1] > 0) else 0.0 for v in trunk.verts]
    parts.append(("body", "coat", trunk.verts, trunk.faces, _normalised(weights, len(trunk.verts)),
                  _coat_masks(trunk.verts, trunk.s, trunk.across, "trunk", sp), {}))

    # ---- head, jaw, mouth, nose, teeth, whiskers
    head, jaw, head_up, pivot, chin, mouth_z = _head(sp, p)
    nose_tip = head.stations[-1][0]
    bones.append(Bone("head", "neck2", head_head, nose_tip, head_up))
    bones.append(Bone("jaw", "head", pivot, chin, head_up))
    head_total = head.stations[-1][6]
    head_w = {"head": [1.0] * len(head.verts)}
    neck_blend = [0.6 * (1 - smoothstep(0.0, 0.22 * head_total, s)) for s in head.s]
    head_w["neck2"] = neck_blend
    head_w["head"] = [1.0 - b for b in neck_blend]
    parts.append(("head", "coat", head.verts, head.faces, _normalised(head_w, len(head.verts)),
                  _coat_masks(head.verts, head.s, head.across, "head", sp, head_total), {}))
    parts.append(("jaw", "coat", jaw.verts, jaw.faces, _rigid("jaw", len(jaw.verts)),
                  _coat_masks(jaw.verts, jaw.s, jaw.across, "jaw", sp), {}))
    hdir, L, hd, sw = p["head_dir"], p["head_len"], p["head_depth"], p["skull_w"]
    mouth_c = v_add(v_add(p["head_back"], v_scale(hdir, 0.68 * L)), v_scale(head_up, mouth_z - 0.04 * hd))
    mouth = ellipsoid(0.27 * L, 0.20 * sw, 0.10 * hd, mouth_c, 6, 10)
    parts.append(("mouth", "skin", mouth[0], mouth[1], _rigid("head", len(mouth[0])), None, {"color": MOUTH}))
    tongue_c = v_add(v_add(p["head_back"], v_scale(hdir, 0.74 * L)), v_scale(head_up, mouth_z - 0.05 * hd))
    tongue = ellipsoid(0.20 * L, 0.12 * sw, 0.035 * hd, tongue_c, 5, 10)
    parts.append(("tongue", "skin", tongue[0], tongue[1], _rigid("jaw", len(tongue[0])), None, {"color": TONGUE}))
    nose_c = v_add(nose_tip, v_add(v_scale(hdir, -0.03 * L), v_scale(head_up, 0.02 * hd)))
    nose_r = (0.09 if not sp.get("snout") else 0.16) * sw
    nose = ellipsoid(nose_r * 0.8, nose_r, nose_r * 0.7, nose_c, 6, 10)
    parts.append(("nose", "skin", nose[0], nose[1], _rigid("head", len(nose[0])), None,
                  {"color": tuple(sp.get("nose") or (0.02, 0.02, 0.02)), "glossy": True}))
    if sp["plan"] in ("feline", "canine", "ursine", "rodent", "lagomorph"):
        teeth = []
        if sp["plan"] in ("rodent", "lagomorph"):
            for side in (-1, 1):
                at = v_add(v_add(p["head_back"], v_scale(hdir, 0.965 * L)), v_add(v_scale(head_up, mouth_z),
                                                                                  (0.0, side * 0.025 * sw, 0.0)))
                teeth.append(tube(at, v_add(at, v_scale(head_up, -0.07 * hd)), 0.022 * sw, 6, 0.02 * sw))
        else:
            for side in (-1, 1):
                at = v_add(v_add(p["head_back"], v_scale(hdir, 0.90 * L)), v_add(v_scale(head_up, mouth_z + 0.02 * hd),
                                                                                 (0.0, side * 0.09 * sw, 0.0)))
                teeth.append(tube(at, v_add(at, v_scale(head_up, -0.09 * hd)), 0.022 * sw, 6, 0.004 * sw))
        t_mesh = merge(*teeth)
        parts.append(("teeth", "ceramic", t_mesh[0], t_mesh[1], _rigid("head", len(t_mesh[0])), None,
                      {"color": TOOTH}))
    if sp.get("whiskers"):
        whiskers = []
        root = v_add(v_add(p["head_back"], v_scale(hdir, 0.86 * L)), v_scale(head_up, mouth_z + 0.12 * hd))
        for side in (-1, 1):
            for k, rise in enumerate((0.25, 0.05, -0.15)):
                start = v_add(root, (0.0, side * 0.22 * sw, k * -0.02 * hd))
                end = v_add(start, v_add(v_scale(hdir, -0.15 * L), v_add((0.0, side * 0.30 * L, 0.0),
                                                                          v_scale(head_up, rise * L))))
                whiskers.append(tube(start, end, 0.006 * sw + 0.0015, 4, 0.0008))
        w_mesh = merge(*whiskers)
        parts.append(("whiskers", "plastic", w_mesh[0], w_mesh[1], _rigid("head", len(w_mesh[0])), None,
                      {"color": WHISKER}))

    # ---- eyes and eyelids, ears
    eyes = {}
    for side_name, side in (("L", 1.0), ("R", -1.0)):
        eye = _eye(sp, p, head_up, side)
        eyes[side_name] = eye
        bones.append(Bone(f"lid.{side_name}", "head", eye["centre"],
                          v_add(eye["centre"], v_scale(eye["lid_axis"], eye["r"])), eye["up"]))
        n = len(eye["ball"][0])
        parts.append((f"eye.{side_name}", "plastic", eye["ball"][0], eye["ball"][1], _rigid("head", n), None,
                      {"color": SCLERA, "glossy": True}))
        parts.append((f"iris.{side_name}", "plastic", eye["iris"][0], eye["iris"][1],
                      _rigid("head", len(eye["iris"][0])), None, {"color": tuple(eye["iris_rgb"]), "glossy": True,
                                                                  "iris": True}))
        parts.append((f"pupil.{side_name}", "plastic", eye["pupil"][0], eye["pupil"][1],
                      _rigid("head", len(eye["pupil"][0])), None, {"color": (0.003, 0.003, 0.003), "glossy": True}))
        parts.append((f"glint.{side_name}", "emissive", eye["glint"][0], eye["glint"][1],
                      _rigid("head", len(eye["glint"][0])), None, {"color": (1.0, 1.0, 1.0), "strength": 3.0}))
        lid_v, lid_f = eye["lid"]
        parts.append((f"lid.{side_name}", "coat", lid_v, lid_f, _rigid(f"lid.{side_name}", len(lid_v)),
                      {name: [0.0] * len(lid_v) for name in ("under", "points", "tip", "plain")}, {}))
    for side_name, side in (("L", 1.0), ("R", -1.0)):
        (ev, ef), (iv, iff), base, tip, facing = _ear(sp, p, head_up, side)
        bones.append(Bone(f"ear.{side_name}", "head", base, tip, facing))
        parts.append((f"ear.{side_name}", "coat", ev, ef, _rigid(f"ear.{side_name}", len(ev)),
                      _coat_masks(ev, [0.0] * len(ev), [], "ear", sp), {}))
        if iv:
            parts.append((f"earin.{side_name}", "skin", iv, iff, _rigid(f"ear.{side_name}", len(iv)), None,
                          {"color": (0.55, 0.30, 0.28) if sp["plan"] in ("feline", "lagomorph", "rodent")
                           else tint(sp["coat"]["base"], 1.4)}))

    # ---- tail
    tail_mesh, tail_points = _tail(sp, p)
    n_tail = len(tail_points) - 1
    tail_chain = []
    tail_s = [0.0]
    for a, b in zip(tail_points, tail_points[1:]):
        tail_s.append(tail_s[-1] + math.dist(a, b))
    for i in range(n_tail):
        parent = "hips" if i == 0 else f"tail{i}"
        bones.append(Bone(f"tail{i + 1}", parent, tail_points[i], tail_points[i + 1],
                          ref_of(tail_points[i], tail_points[i + 1])))
        tail_chain.append((f"tail{i + 1}", tail_s[i], tail_s[i + 1]))
    t_total = tail_mesh.stations[-1][6]
    scale_s = [s / max(1e-9, t_total) * tail_s[-1] for s in tail_mesh.s]
    tail_w = _chain_weights(scale_s, tail_chain, 0.4 * tail_s[-1] / n_tail)
    tail_w["hips"] = [0.5 * (1 - smoothstep(0.0, 0.25 * tail_s[-1] / n_tail, s)) for s in scale_s]
    tail_w["tail1"] = [w * (1 - h) for w, h in zip(tail_w["tail1"], tail_w["hips"])]
    parts.append(("tail", "coat", tail_mesh.verts, tail_mesh.faces, _normalised(tail_w, len(tail_mesh.verts)),
                  _coat_masks(tail_mesh.verts, scale_s, tail_mesh.across, "tail", sp, tail_s[-1]), {}))

    # ---- legs
    for k, leg in enumerate(LEGS):
        side = leg[-1]
        front = leg.startswith("front")
        js = legs[leg]
        mesh, paw, hoof, top = _leg(sp, js, front)
        if front:
            names = [f"{b}.{side}" for b in FRONT_BONES]
            withers, shoulder, elbow, wrist, ball, tip = js
            bones.append(Bone(names[0], "chest", withers, shoulder, v_cross(v_unit(v_sub(shoulder, withers)),
                                                                            lateral)))
            seq = [(names[1], shoulder, elbow), (names[2], elbow, wrist), (names[3], wrist, ball),
                   (names[4], ball, tip)]
            parent = names[0]
            first = shoulder
            body_bone = "chest"
        else:
            names = [f"{b}.{side}" for b in HIND_BONES]
            hip, knee, hock, ball, tip = js
            seq = [(names[0], hip, knee), (names[1], knee, hock), (names[2], hock, ball), (names[3], ball, tip)]
            parent = "hips"
            first = hip
            body_bone = "hips"
        for name, a, b in seq:
            bones.append(Bone(name, parent, a, b, _leg_ref(a, b, front)))
            parent = name
        # skin weights along the leg's loft by arc length (the top, inside the body, shared with the body)
        st = mesh.stations
        s_at = lambda point: min(st, key=lambda q: math.dist(q[0], point))[6]      # noqa: E731
        bounds = [s_at(first)] + [s_at(b) for _n, _a, b in seq[:-1]]
        leg_chain = [(seq[0][0], 0.0, bounds[1])] + [(seq[i][0], bounds[i], bounds[i + 1])
                                                     for i in range(1, len(seq) - 1)]
        w = _chain_weights(mesh.s, leg_chain, 0.07)
        top_share = [0.65 * (1 - smoothstep(0.0, bounds[0] + 0.05, s)) for s in mesh.s]
        w = {name: [v * (1 - t) for v, t in zip(values, top_share)] for name, values in w.items()}
        if front:                                                # above the shoulder: the shoulder blade
            w[names[0]] = [0.7 * t for t in top_share]
            w[body_bone] = [0.3 * t for t in top_share]
        else:
            w[body_bone] = top_share
        inward = -1.0 if side == "L" else 1.0
        masks = _coat_masks(mesh.verts, mesh.s, mesh.across, "leg", sp, inward)
        parts.append((f"leg.{leg}", "coat", mesh.verts, mesh.faces, _normalised(w, len(mesh.verts)), masks, {}))
        toes = names[-1]
        if paw is not None:
            parts.append((f"paw.{leg}", "coat", paw[0], paw[1], _rigid(toes, len(paw[0])),
                          {"under": [0.0] * len(paw[0]), "points": [1.0] * len(paw[0]), "tip": [0.0] * len(paw[0]),
                           "plain": [1.0] * len(paw[0])},
                          {}))
        if hoof is not None:
            parts.append((f"hoof.{leg}", "plastic", hoof[0], hoof[1], _rigid(toes, len(hoof[0])), None,
                          {"color": HOOF}))
        joints[leg] = {"bones": [n for n, _a, _b in seq], "first": first, "ball": js[-2], "tip": js[-1],
                       "front": front, "scapula": names[0] if front else ""}

    # ---- extras: mane, antlers, horns
    if sp.get("mane"):
        if sp["plan"] == "feline":
            centre = lerp(p["neck_end"], p["neck_base"], 0.35)
            mane = ellipsoid(0.55 * L, 0.62 * sw + 0.12, 0.75 * L, centre, 10, 16)
            parts.append(("mane", "coat", mane[0], mane[1],
                          _normalised({"neck2": [0.6] * len(mane[0]), "neck1": [0.4] * len(mane[0])}, len(mane[0])),
                          {"under": [0.0] * len(mane[0]), "points": [0.0] * len(mane[0]), "tip": [1.0] * len(mane[0]),
                           "plain": [1.0] * len(mane[0])},
                          {"mane": True}))
        else:
            ridge = [v_add(lerp(p["neck_base"], p["neck_end"], t), (0.0, 0.0, 0.0)) for t in (0.0, 0.35, 0.7, 1.0)]
            crest = []
            ndir = p["neck_dir"]
            nup = v_unit(v_cross(v_cross(ndir, (0.0, 0.0, 1.0)), ndir))
            for i, c in enumerate(ridge):
                top = v_add(c, v_scale(nup, 0.30 * D + 0.06))
                crest.append(tube(v_add(c, v_scale(nup, 0.12 * D)), top, 0.05, 6, 0.03))
            m_mesh = merge(*crest)
            n = len(m_mesh[0])
            parts.append(("mane", "coat", m_mesh[0], m_mesh[1], _normalised({"neck1": [0.5] * n, "neck2": [0.5] * n},
                                                                            n),
                          {"under": [0.0] * n, "points": [0.0] * n, "tip": [1.0] * n, "plain": [1.0] * n},
                          {"mane": True}))
    if sp.get("antlers") or sp.get("horns"):
        prongs = []
        top = v_add(v_add(p["head_back"], v_scale(hdir, 0.25 * L)), v_scale(head_up, 0.42 * hd))
        for side in (-1, 1):
            base = v_add(top, (0.0, side * 0.22 * sw, 0.0))
            if sp.get("antlers"):
                beam = [base, v_add(base, (-0.10, side * 0.12, 0.30)), v_add(base, (-0.05, side * 0.24, 0.55)),
                        v_add(base, (0.04, side * 0.30, 0.72))]
                for a, b in zip(beam, beam[1:]):
                    prongs.append(tube(a, b, 0.022, 6, 0.016))
                for a in beam[1:3]:
                    prongs.append(tube(a, v_add(a, (0.14, side * 0.03, 0.12)), 0.014, 5, 0.004))
            else:
                prongs.append(tube(base, v_add(base, (-0.08, side * 0.12, 0.20)), 0.035, 6, 0.005))
        h_mesh = merge(*prongs)
        parts.append(("antlers", "bark" if sp.get("antlers") else "ceramic", h_mesh[0], h_mesh[1],
                      _rigid("head", len(h_mesh[0])), None, {"color": (0.30, 0.22, 0.14) if sp.get("antlers")
                                                             else (0.55, 0.50, 0.42)}))
    joints["eyes"] = {name: {"closed": lid_angle_closed(eye)} for name, eye in eyes.items()}
    return tuple(bones), tuple(parts), joints


def _leg_ref(a, b, front: bool):
    """A leg bone's Z: in the leg's plane, square to the bone, towards the front (so its X is the knee's axis)."""
    d = v_unit(v_sub(b, a))
    return v_cross(d, (0.0, 1.0, 0.0))


# --------------------------------------------------------------------------------------------------------------------
# fitted to the item's size
# --------------------------------------------------------------------------------------------------------------------

def natural_bounds(key: str) -> tuple:
    """(min, max) corners of the species at withers height 1 (what the item's size must agree with)."""
    _bones, parts, _joints = _natural(key)
    xs, ys, zs = [], [], []
    for part in parts:
        for v in part[2]:
            xs.append(v[0])
            ys.append(v[1])
            zs.append(v[2])
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _colours(sp: dict, color, variant: dict | None, color_asked: bool) -> dict:
    """The coat: the species' own, or the colour asked (the species' pattern kept only when it is its nature),
    then a variant's pattern and part colours."""
    coat = dict(sp["coat"])
    variant = variant or {}
    if color_asked:
        base = tuple(float(c) for c in tuple(color)[:3])
        coat["base"] = base
        if not coat.get("keep"):
            coat["pattern"] = "solid"
            coat["under"] = None
            coat["points"] = None
            coat["tip"] = None
    if variant.get("pattern") in ("spots", "stripes"):
        coat["pattern"] = {"stripes": "tabby" if sp["plan"] == "feline" and sp["key"] == "cat" else "stripes"}.get(
            variant["pattern"], variant["pattern"])
        if variant.get("pattern_color"):
            coat["mark"] = tuple(variant["pattern_color"])
        elif not sp["coat"].get("keep"):
            base = coat["base"]
            lum = 0.2126 * base[0] + 0.7152 * base[1] + 0.0722 * base[2]
            coat["mark"] = (0.02, 0.018, 0.016) if lum > 0.06 else (0.7, 0.68, 0.64)
    if variant.get("two_tone"):
        coat["under"] = tuple(variant.get("pattern_color") or (0.78, 0.77, 0.74))
    if coat.get("under") is None:
        coat["under"] = tint(coat["base"], 1.35)
    colours = (variant.get("colors") or {})
    if "belly" in colours:
        coat["under"] = tuple(colours["belly"])
    return coat


def build(key: str, size, color=(0.5, 0.5, 0.5), variant: dict | None = None, color_asked: bool = False,
          uniform: bool = False) -> Body:
    """The species fitted to `size` about the bottom centre, its coat from the colour and the variant. Per axis (the
    library's exact box), or uniform: its own proportions at the height of `size` (the rig: never distorted)."""
    bones0, parts0, joints0 = _natural(key)
    sp = species(key)
    (x0, y0, z0), (x1, y1, z1) = natural_bounds(key)
    sz = float(size[2]) / max(1e-9, z1 - z0)
    if uniform:
        sx = sy = sz
        size = ((x1 - x0) * sz, (y1 - y0) * sz, float(size[2]))
    else:
        sx = float(size[0]) / max(1e-9, x1 - x0)
        sy = float(size[1]) / max(1e-9, y1 - y0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def fit(v):
        return ((v[0] - cx) * sx, (v[1] - cy) * sy, (v[2] - z0) * sz)

    def fit_dir(d):
        return v_unit((d[0] * sx, d[1] * sy, d[2] * sz)) if v_len(d) > 1e-12 else d

    body = Body(key=key, size=tuple(float(v) for v in size), spec=sp)
    for b in bones0:
        body.bones.append(Bone(b.name, b.parent, fit(b.head), fit(b.tail), fit_dir(b.ref), b.deform))
    coat = _colours(sp, color, variant, color_asked)
    variant = variant or {}
    part_colours = variant.get("colors") or {}
    dims = [round(float(v), 4) for v in size]
    for name, kind, verts, faces, weights, masks, extra in parts0:
        verts = [fit(v) for v in verts]
        if kind == "coat":
            base = coat["base"]
            for part_word, prefixes in (("tail", ("tail",)), ("ears", ("ear.",)), ("legs", ("leg.", "paw.")),
                                        ("head", ("head", "jaw", "lid."))):
                if part_word in part_colours and name.startswith(prefixes):
                    base = tuple(part_colours[part_word])
            if extra.get("mane"):
                base = tint(coat["base"], 0.55) if sp["plan"] == "feline" else tint(coat["base"], 0.35)
            shade = {"under": [round(c, 4) for c in coat["under"]], "pattern": coat["pattern"],
                     "mark": [round(c, 4) for c in coat["mark"]], "dims": dims,
                     "points": [round(c, 4) for c in coat["points"]] if coat.get("points") else None,
                     "tip": [round(c, 4) for c in coat["tip"]] if coat.get("tip") else None,
                     "wool": bool(sp.get("wool")), "plan": sp["plan"]}
            if name.startswith(("lid.", "mane", "paw.")) and not coat.get("points"):
                shade["points"] = None
            part = Part(name, (verts, [tuple(f) for f in faces]), "coat", base, subsurf=1,
                        shade={k: v for k, v in shade.items() if v is not None},
                        attrs={**(masks or {}), "coat_co": [tuple(v) for v in verts]})
        else:
            colour = tuple(extra.get("color", (0.5, 0.5, 0.5)))
            if extra.get("iris") and "eyes" in part_colours:
                colour = tuple(part_colours["eyes"])
            shade = {}
            if extra.get("glossy"):
                shade["glossy"] = True
            if "strength" in extra:
                shade["strength"] = extra["strength"]
            smooth = not name.startswith(("whiskers",))
            part = Part(name, (verts, [tuple(f) for f in faces]), kind, colour, smooth=smooth,
                        subsurf=1 if name.startswith(("eye.", "nose", "mouth", "tongue")) else 0, shade=shade)
        part.weights = weights
        body.parts.append(part)
    body.joints = _fitted_joints(joints0, fit)
    body.joints["ground"] = 0.0
    return body


def _fitted_joints(joints0: dict, fit) -> dict:
    out = {}
    for name, value in joints0.items():
        if name in LEGS:
            out[name] = {**value, "first": fit(value["first"]), "ball": fit(value["ball"]), "tip": fit(value["tip"])}
        else:
            out[name] = value
    return out


def static_builder(key: str):
    """The library builder of a species: its body at rest (no armature), for lib_registry."""
    def build_static(size, color, material, rng, **_):
        body = build(key, size, color)
        for part in body.parts:
            part.weights = {}
        return body.parts
    build_static.__name__ = key
    return build_static
