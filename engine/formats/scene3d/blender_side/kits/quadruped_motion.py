"""
How the procedural quadruped moves (pure Python, no bpy): from where its body goes on every frame to the rotation of
every bone, as keys the rig kit (quadruped_rig.py) writes onto the armature.

    keys = animate(body, origins, yaws, speeds, fps, motion, seed) -> Keys
    forward(body, keys, frame) -> {bone: (head, rotation)}     the pose in the armature's frame (tests, checks)

origins: the ground point under the body's centre on every frame (world, metres); yaws: its heading (radians);
speeds: its speed over the ground (m/s). motion: the plan's motion ({"kind", "acts": [{"action", "t0", "t1"}]}).

The gait follows the speed as animals do (Alexander's dynamic similarity): the Froude number v^2 / (g h) of the hip
height picks walk, trot (or pace) and gallop (or bound), and the stride is 2.3 Fr^0.3 h, kept within the legs' reach.
Each leg has its own phase, pulled towards the gait's pattern (walk: lateral sequence; trot: diagonal pairs; gallop,
bound), so a change of gait is smooth. A foot in stance is PLANTED: it stays at one place on the ground (world) until
it lifts; in swing it goes on an arc to where the body will be over it at the middle of its next stance (read ahead
on the body's own path), so the feet never slide and never float, whatever the speed, the turns or the stops. The
legs reach their feet by two-bone IK (hip, knee, hock; shoulder, elbow, wrist; the foot's last bone set by the
phase). When the body stands still a foot far from its place steps back under it.

On top: the body's bob and pitch by gait, its bend into turns, breathing (the ribs), the head kept level and looking
about, blinking eyelids, the jaw opening (meow, panting, a roar, chewing: the species' voice), the ears twitching
and laid back at speed, the tail carried as the species carries it with a travelling sway, wag or swish; sitting on
the haunches, grazing (the head down to the ground) and looking round as acts of a sequence.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .motion_math import IDENTITY, q_axis_angle, q_conj, q_mul, q_norm, q_rotate, q_slerp, v_add, v_cross, \
    v_dot, v_len, v_scale, v_sub, v_unit
from .quadruped_geometry import frame_quat, lerp, smoothstep

G = 9.81
UP = (0.0, 0.0, 1.0)
LATERAL = (0.0, 1.0, 0.0)
# duty: the share of a cycle a foot is down; offsets: where each foot's cycle starts (front.L, front.R, hind.L,
# hind.R); bob: the body's dip (of the hip height) and its beats per cycle; pitch: the body's rocking (radians);
# lift: how high a foot swings (of the hip height)
GAITS = {
    "walk": {"duty": 0.66, "offsets": (0.25, 0.75, 0.0, 0.5), "bob": 0.018, "beats": 2, "pitch": 0.0, "lift": 0.10},
    "trot": {"duty": 0.46, "offsets": (0.0, 0.5, 0.5, 0.0), "bob": 0.035, "beats": 2, "pitch": 0.01, "lift": 0.15},
    "pace": {"duty": 0.50, "offsets": (0.0, 0.5, 0.0, 0.5), "bob": 0.03, "beats": 2, "pitch": 0.0, "lift": 0.13},
    "gallop": {"duty": 0.32, "offsets": (0.52, 0.62, 0.0, 0.1), "bob": 0.06, "beats": 1, "pitch": 0.10,
               "lift": 0.22},
    "bound": {"duty": 0.36, "offsets": (0.54, 0.58, 0.0, 0.03), "bob": 0.09, "beats": 1, "pitch": 0.18,
              "lift": 0.24},
}
LEGS = ("front.L", "front.R", "hind.L", "hind.R")
STILL_SPEED = 0.03            # m/s under which the body stands
COUPLING = 3.0                # how fast a leg's phase is pulled to the gait's pattern (1/s)
SWING_MIN_S = 0.2             # a foot left in the air when the body stops lands within this
MIN_DUTY = 0.2                # the shortest stance (share of a cycle) at full speed
META_SWING = 0.9              # how much of the leg's swing the third bone follows (a pendulum leg)
SIT_DEG = {"feline": 40.0, "canine": 36.0, "lagomorph": 22.0, "rodent": 28.0, "ursine": 40.0, "suine": 28.0}
TAIL_WAG = {"cervid": ("flick", 0.6, 10.0), "equine": ("swish", 0.35, 14.0), "bovine": ("swish", 0.4, 16.0),
            "ovine": ("flick", 1.2, 8.0), "suine": ("flick", 0.8, 10.0), "camelid": ("swish", 0.3, 8.0),
            "lagomorph": ("flick", 0.5, 6.0), "rodent": ("sway", 0.7, 10.0)}
VOICE = {   # how often the mouth opens (s between), how wide (degrees), how long it stays open (s)
    "meow": ((2.4, 4.2), 30.0, 0.45), "roar": ((3.5, 6.0), 38.0, 0.9), "pant": ((0.0, 0.0), 14.0, 0.0),
    "chew": ((3.0, 5.0), 16.0, 0.5), "nibble": ((1.6, 3.0), 10.0, 0.25),
}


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


# --------------------------------------------------------------------------------------------------------------------
# the acts of a sequence: sitting, grazing, looking
# --------------------------------------------------------------------------------------------------------------------

def _act_weight(acts: list, names: tuple, t: float, blend: float = 0.6) -> float:
    w = 0.0
    for act in acts or ():
        if act.get("action") not in names:
            continue
        t0, t1 = float(act.get("t0", 0.0)), float(act.get("t1", 0.0))
        rise = min(blend, (t1 - t0) / 3)
        w = max(w, smoothstep(t0, t0 + rise, t) * (1.0 - smoothstep(t1 - 0.05, t1 + blend, t)) if t1 > t0 else 0.0)
    return w


def _act(motion: dict, t: float) -> str:
    for act in motion.get("acts") or ():
        if float(act.get("t0", 0.0)) <= t <= float(act.get("t1", 0.0)):
            return str(act.get("action", ""))
    return ""


# --------------------------------------------------------------------------------------------------------------------
# the animation
# --------------------------------------------------------------------------------------------------------------------

def animate(body, origins: list, yaws: list, speeds: list, fps: float, motion: dict | None = None,
            seed: int = 0) -> Keys:
    motion = motion or {}
    sp = body.spec
    rig = Rig(body)
    n = len(origins)
    dt = 1.0 / max(1e-6, fps)
    seconds = n * dt
    rng = random.Random(f"{seed}:{body.key}:quadruped")
    keys = Keys(frames=n, rotations={name: [] for name in rig.order})
    acts = motion.get("acts") or []
    kind = str(motion.get("kind", ""))
    gaits = sp["gaits"]
    sits = bool(sp.get("sits"))

    # ---- measures
    legs = {leg: body.joints[leg] for leg in LEGS}
    hip_h = sum(rig.bones[legs[leg]["bones"][0]].head[2] for leg in ("hind.L", "hind.R")) / 2
    withers = max(1e-3, sum(rig.bones[f"scapula.{s}"].head[2] for s in "LR") / 2)
    homes = {leg: legs[leg]["ball"] for leg in LEGS}
    ball_z = {leg: legs[leg]["ball"][2] for leg in LEGS}
    pivot = tuple(sum(rig.bones[legs[leg]["bones"][0]].head[i] for leg in ("hind.L", "hind.R")) / 2 for i in range(3))
    l_leg = {}
    for leg in LEGS:
        names = legs[leg]["bones"]
        l_leg[leg] = (rig.length[names[0]], rig.length[names[1]], rig.length[names[2]], rig.length[names[3]])
    rest_meta = {leg: v_unit(v_sub(rig.bones[legs[leg]["bones"][2]].tail, rig.bones[legs[leg]["bones"][2]].head))
                 for leg in LEGS}
    rest_toes = {leg: v_unit(v_sub(rig.bones[legs[leg]["bones"][3]].tail, rig.bones[legs[leg]["bones"][3]].head))
                 for leg in LEGS}
    plantigrade = sp["stance"] == "plantigrade"

    def meta_dir(leg: str, angle: float, s: float, sit_e: float):
        """The direction of a leg's third bone (metacarpus, metatarsus): swung with the leg like a pendulum, flexed
        in swing (the paw folds back under), laid flat under the haunches when it sits."""
        front = legs[leg]["front"]
        m = rest_meta[leg]
        m = _turn_lateral(m, (META_SWING * angle) if not plantigrade else -0.25 * max(0.0, -angle))
        if s > 0:
            flex = math.radians(75.0 if front else 32.0) if sp["foot"] == "paw" else math.radians(60 if front else 40)
            m = _turn_lateral(m, (-1.0 if front else 0.6) * flex * math.sin(math.pi * s))
        if not front and sit_e > 0:
            m = v_unit(lerp(m, (1.0, 0.0, 0.0), sit_e))
        return m

    def reachable(leg: str, dx: float, raise_z: float) -> bool:
        joint = legs[leg]["first"]
        joint = (joint[0], joint[1], joint[2] + raise_z)
        target = (homes[leg][0] + dx, homes[leg][1], homes[leg][2])
        angle = math.atan2(target[0] - joint[0], max(1e-3, joint[2] - target[2]))
        ankle = v_sub(target, v_scale(meta_dir(leg, angle, 0.0, 0.0), l_leg[leg][2]))
        d = math.dist(ankle, joint)
        return abs(l_leg[leg][0] - l_leg[leg][1]) * 1.05 < d < 0.97 * (l_leg[leg][0] + l_leg[leg][1])

    def half_stance(raise_z: float) -> float:
        """How far (m) every foot can go both ahead of and behind its place with the body raised by raise_z."""
        out = []
        for leg in LEGS:
            for sign in (1.0, -1.0):
                lo, hi = 0.0, 1.5 * hip_h
                for _ in range(22):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if reachable(leg, sign * mid, raise_z) else (lo, mid)
                out.append(lo)
        return min(out)

    pivot_x = sum(rig.bones[legs[leg]["bones"][0]].head[0] for leg in ("hind.L", "hind.R")) / 2
    span_x = max(abs(legs[leg]["first"][0] - pivot_x) for leg in LEGS)
    lo, hi = 0.0, hip_h
    for _ in range(22):                    # how far the body can rise with every foot still at its place
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if all(reachable(leg, 0.0, mid) for leg in LEGS) else (lo, mid)
    rise_room = lo
    a_gait, sway_gain = {}, {}             # per gait: the half stance length, and how much of its bob and rocking
    for name, g in GAITS.items():          # these legs allow (half of their room to rise)
        up = (g["bob"] * hip_h if g["beats"] == 1 else 0.0) + math.sin(g["pitch"]) * span_x
        sway_gain[name] = min(1.0, 0.5 * rise_room / up) if up > 1e-9 else 1.0
        a_gait[name] = 0.92 * half_stance(up * sway_gain[name])

    # ---- the body's path, read at any time
    def where(t_index: float, leg: str, home=None):
        o = _at(origins, t_index)
        yaw = _at(yaws, t_index)
        local = home or homes[leg]
        p = _rz(yaw, (local[0], local[1], 0.0))
        return (o[0] + p[0], o[1] + p[1], o[2] + local[2])

    # ---- sitting: the hind feet forward under the haunches, the hips low, the body pitched up
    sit_pitch = math.radians(SIT_DEG.get(sp["plan"], 35.0))
    thigh_len = l_leg["hind.L"][0]
    sit_home = {leg: (rig.bones[legs[leg]["bones"][0]].head[0] + 0.55 * thigh_len, homes[leg][1], ball_z[leg])
                for leg in ("hind.L", "hind.R")}
    hip_sit_z = 0.42 * hip_h if sp["stance"] != "unguligrade" else 0.6 * hip_h
    front_len = sum(l_leg["front.L"][:3]) + ball_z["front.L"]
    shoulder_rest = rig.bones["upperarm.L"].head
    d_hs = max(1e-3, shoulder_rest[0] - pivot[0])
    sit_pitch = min(sit_pitch, math.asin(max(0.0, min(0.95, (0.97 * front_len - hip_sit_z) / d_hs))))

    # ---- phases and feet
    gait = "walk"
    phase_ref = 0.0
    psi = {leg: GAITS[gait]["offsets"][k] for k, leg in enumerate(LEGS)}
    planted = {leg: where(0, leg) for leg in LEGS}
    swing = {leg: None for leg in LEGS}           # (start position, target, psi at lift, duty at lift)
    level = 0.0
    run_level = 0.0
    blink = _events(rng, seconds, (2.2, 5.0), (0.4, 1.4))
    voice = sp.get("voice", "meow")
    gap, open_deg, hold = VOICE.get(voice, VOICE["meow"])
    calls = _events(rng, seconds, gap, (0.7, 1.5)) if gap[1] > 0 else []
    looks = _events(rng, seconds, (1.4, 3.2), (0.3, 1.0))
    look_to = [(rng.uniform(-0.55, 0.55), rng.uniform(-0.12, 0.10)) for _ in looks]
    twitch = {s: _events(rng, seconds, (1.8, 4.5), (0.5, 2.5)) for s in "LR"}
    wag = sp.get("tail_pose", {}).get("wag") or TAIL_WAG.get(sp["plan"], ("sway", 0.5, 10.0))
    tail_names = [b.name for b in body.bones if b.name.startswith("tail")]
    tail_rest = sp["tail"][3:5]
    tail_pose = sp.get("tail_pose") or {}
    mass = 300.0 * body.size[0] * body.size[1] * body.size[2]
    breath_hz = 53.5 * max(0.01, mass) ** -0.26 / 60.0
    closed = {s: body.joints["eyes"][s]["closed"] for s in "LR"}
    prev_yaw = yaws[0]
    pitch_lag = 0.0
    tail_lag = [0.0] * len(tail_names)

    for i in range(n):
        t = i * dt
        v = max(0.0, float(speeds[i])) if i < len(speeds) else 0.0
        act = _act(motion, t)
        moving = v > STILL_SPEED
        fr = v * v / (G * max(1e-3, hip_h))
        asked_run = kind == "run" or act == "run"
        if not moving:
            new_gait = gait
        elif fr < (0.30 if gait != "walk" else 0.42) and not asked_run:
            new_gait = gaits[0]
        elif fr < (1.0 if asked_run else 2.2):
            new_gait = gaits[1] if (fr > 0.30 or asked_run) else gaits[0]
        else:
            new_gait = gaits[2]
        gait = new_gait
        g = GAITS[gait]
        level += ((1.0 if moving else 0.0) - level) * min(1.0, dt / 0.25)
        run_level += ((min(1.0, fr / 1.5) if moving else 0.0) - run_level) * min(1.0, dt / 0.4)
        stride = 2.3 * (max(fr, 1e-6) ** 0.3) * hip_h
        # a stride longer than the legs reach in one stance shortens the stance first (faster animals spend less of
        # the cycle on the ground: an aerial phase), then the stride
        duty_now = max(MIN_DUTY, min(g["duty"], 2 * a_gait[gait] / max(1e-6, stride)))
        stride = max(0.1 * hip_h, min(stride, 2 * a_gait[gait] / duty_now))
        freq = v / stride if moving else 0.0
        phase_ref += freq * dt
        w_sit = _act_weight(acts, ("sit",), t) if sits else 0.0
        w_graze = _act_weight(acts, ("graze", "drink"), t)
        w_look = _act_weight(acts, ("look",), t)
        current_homes = dict(homes)
        for leg in ("hind.L", "hind.R"):
            if w_sit > 0.02:
                current_homes[leg] = lerp(homes[leg], sit_home[leg], smoothstep(0.0, 0.5, w_sit))

        # ---- the feet: phases, lift-off, landing
        for k, leg in enumerate(LEGS):
            duty = duty_now
            step = max(0.0, freq + COUPLING * _wrap(phase_ref + g["offsets"][k] - psi[leg])) * dt if moving else 0.0
            if swing[leg] is not None and not moving:             # a foot in the air when the body stops lands
                step = max(step, (1.0 - swing[leg][3]) * dt / SWING_MIN_S)
            psi[leg] += step
            if swing[leg] is not None:
                if math.floor(psi[leg]) > math.floor(swing[leg][2]):
                    planted[leg] = swing[leg][1]                    # it lands exactly where it was going
                    swing[leg] = None
                continue
            frac = psi[leg] - math.floor(psi[leg])
            settle = False
            if not moving and all(swing[o] is None for o in LEGS):
                here = where(i, leg, current_homes[leg])
                settle = math.dist(planted[leg][:2], here[:2]) > (0.10 if w_sit > 0.02 else 0.16) * hip_h
            behind = False
            if moving:                                              # lift on the frame nearest the phase's lift,
                local = _rz(-_at(yaws, i), v_sub(planted[leg], _at(origins, i)))      # or when the leg is out of reach
                behind = local[0] - current_homes[leg][0] < -a_gait[gait] / 0.92
            if (moving and (frac >= duty - 0.5 * freq * dt or behind)) or settle:
                if settle:
                    psi[leg] = math.floor(psi[leg]) + duty
                    t_ahead = SWING_MIN_S
                else:
                    t_ahead = (math.floor(psi[leg]) + 1.0 - psi[leg]) / freq + duty / 2 / freq
                lifted = psi[leg] - math.floor(psi[leg])
                swing[leg] = (planted[leg], where(i + t_ahead * fps, leg, current_homes[leg]), psi[leg], lifted)
        # foot positions this frame (world)
        feet_world, lifts = {}, {}
        for leg in LEGS:
            if swing[leg] is None:
                feet_world[leg] = planted[leg]
                lifts[leg] = 0.0
            else:
                start, target, psi0, duty0 = swing[leg]
                span = max(1e-6, math.floor(psi0) + 1.0 - psi0)
                s = max(0.0, min(1.0, (psi[leg] - psi0) / span))
                e = s * s * s * (10 - 15 * s + 6 * s * s)
                height = g["lift"] * hip_h * (0.35 + 0.65 * level) * math.sin(math.pi * s)
                pos = lerp(start, target, e)
                feet_world[leg] = (pos[0], pos[1], pos[2] + height)
                lifts[leg] = s
            keys.feet.setdefault(leg, []).append(feet_world[leg])
            keys.stance.setdefault(leg, []).append(swing[leg] is None)
        keys.gait.append(gait if moving else "still")

        # ---- the body
        origin, yaw = origins[i], yaws[i]
        turn = _wrap((yaw - prev_yaw) / (2 * math.pi)) * 2 * math.pi * fps if i else 0.0
        prev_yaw = yaw
        cyc = 2 * math.pi * phase_ref
        gain = sway_gain[gait] * level
        bob = -g["bob"] * hip_h * gain * (0.5 + 0.5 * math.cos(g["beats"] * cyc)) if g["beats"] == 2 else \
            g["bob"] * hip_h * gain * math.sin(cyc + 0.6)
        rock = g["pitch"] * gain * math.sin(cyc + 1.2)
        sway = 0.006 * withers * math.sin(2 * math.pi * 0.13 * t + 0.7) * (1 - level)
        sit_e = smoothstep(0.0, 1.0, w_sit)
        drop = sit_e * (pivot[2] - hip_sit_z)
        body_pitch = rock + sit_e * sit_pitch
        bend = max(-0.35, min(0.35, 0.18 * turn)) * level
        rb = q_mul(q_axis_angle(UP, bend * 0.4), q_axis_angle(LATERAL, -body_pitch))
        shift = (0.0, sway, bob - drop)
        pose_q, pose_h = {}, {}
        pose_q["hips"] = q_mul(rb, rig.rest_q["hips"])
        pose_h["hips"] = v_add(v_add(pivot, shift), q_rotate(rb, v_sub(rig.bones["hips"].head, pivot)))
        flex = 0.5 * g["pitch"] * gain * math.sin(cyc + 2.2) if gait in ("gallop", "bound") else 0.0
        turn_q = q_axis_angle(UP, bend * 0.3)
        for name, delta in (("spine", q_mul(turn_q, q_axis_angle(LATERAL, flex))),
                            ("chest", q_mul(turn_q, q_axis_angle(LATERAL, -flex - 0.15 * sit_e)))):
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
            pose_q[name] = q_mul(delta, rig.child_default(name, pose_q))
        pose_h["ribs"] = rig.head_of("ribs", pose_q, pose_h)
        pose_q["ribs"] = rig.child_default("ribs", pose_q)

        # ---- neck and head: level, looking about, nodding, down to graze
        look_yaw, look_pitch = 0.0, 0.0
        for start, (ly, lp) in zip(looks, look_to):
            if start <= t:
                ease = smoothstep(start, start + 0.45, t)
                look_yaw += (ly * (1 - 0.7 * level) - look_yaw) * ease
                look_pitch += (lp - look_pitch) * ease
        look_yaw += w_look * 0.6 * math.sin(2 * math.pi * 0.25 * t)
        nod = (0.06 if sp["foot"] == "hoof" else 0.025) * level * math.sin(2 * cyc + 0.4)
        graze = w_graze * math.radians(70.0 if sp["plan"] not in ("feline", "canine") else 55.0)
        head_pitch = look_pitch + nod + graze
        target_head = q_mul(q_axis_angle(UP, look_yaw + bend * 0.8),
                            q_mul(q_axis_angle(LATERAL, head_pitch), rig.rest_q["head"]))
        default = rig.child_default("neck1", pose_q)
        default = q_mul(q_mul(default, rig.rel["neck2"]), rig.rel["head"])
        delta = q_mul(target_head, q_conj(default))
        for name, share in (("neck1", 0.38), ("neck2", 0.34), ("head", 0.28)):
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
            pose_q[name] = q_mul(q_slerp(IDENTITY, delta, share), rig.child_default(name, pose_q))
        # jaw, eyelids, ears
        jaw_open = 0.0
        if voice == "pant" and level > 0.1 or voice == "pant" and run_level > 0.05:
            jaw_open = (10.0 + 6.0 * math.sin(2 * math.pi * 2.4 * t)) * max(level * 0.8, run_level)
        for start in calls:
            jaw_open = max(jaw_open, open_deg * _bump(t, start, 0.12, hold, 0.22))
        if voice == "pant" and not calls:
            jaw_open = max(jaw_open, (7.0 + 3.0 * math.sin(2 * math.pi * 2.0 * t)) * (1 - level))
        if w_graze > 0.3 and voice in ("chew", "nibble"):
            jaw_open = max(jaw_open, 6.0 * (0.5 + 0.5 * math.sin(2 * math.pi * 1.6 * t)) * w_graze)
        keys.jaw.append(jaw_open)
        pose_h["jaw"] = rig.head_of("jaw", pose_q, pose_h)
        pose_q["jaw"] = q_mul(q_axis_angle(_side_axis(pose_q["head"]), -math.radians(jaw_open)),
                              rig.child_default("jaw", pose_q))
        lid = max((_bump(t, b, 0.07, 0.05, 0.12) for b in blink), default=0.0)
        keys.lids.append(lid)
        for s in "LR":
            name = f"lid.{s}"
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
            axis = q_rotate(rig.child_default(name, pose_q), (0.0, 1.0, 0.0))     # the eyelid's hinge
            pose_q[name] = q_mul(q_axis_angle(axis, closed[s] * lid), rig.child_default(name, pose_q))
            name = f"ear.{s}"
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
            flick = max((_bump(t, b, 0.06, 0.08, 0.2) for b in twitch[s]), default=0.0)
            default_q = rig.child_default(name, pose_q)
            ear_axis = q_rotate(default_q, (1.0, 0.0, 0.0))
            ear_dir = q_rotate(default_q, (0.0, 1.0, 0.0))
            back = math.radians(30.0) * run_level + math.radians(18.0) * flick
            pose_q[name] = q_mul(q_mul(q_axis_angle(ear_dir, math.radians(25.0) * flick * (1 if s == "L" else -1)),
                                       q_axis_angle(ear_axis, back)), default_q)

        # ---- tail: carried by the act, a travelling sway, lagging the body
        mode = "run" if run_level > 0.5 else ("walk" if level > 0.5 else "idle")
        carry, curl = tail_pose.get(mode, tail_rest)
        if mode != "idle" and "idle" in tail_pose:
            a = tail_pose.get("walk" if mode == "walk" else "run", tail_rest)
            b = tail_pose.get("idle")
            mix = level if mode == "walk" else 1.0
            carry, curl = b[0] + (a[0] - b[0]) * mix, b[1] + (a[1] - b[1]) * mix
        elif mode == "idle" and "walk" in tail_pose:
            a, b = tail_pose["walk"], tail_pose.get("idle", tail_rest)
            carry, curl = b[0] + (a[0] - b[0]) * level, b[1] + (a[1] - b[1]) * level
        if sit_e > 0:
            carry, curl = carry + (-25.0 - carry) * sit_e, curl + (30.0 - curl) * sit_e
        d_carry = math.radians(carry - tail_rest[0])
        d_curl = math.radians(curl - tail_rest[1])
        style, hz, deg = wag
        amp = math.radians(deg) * (0.6 + 0.4 * level if style != "wag" else 1.0 - 0.5 * run_level)
        if style == "flick":
            amp *= 0.4 + 0.6 * max(0.0, math.sin(2 * math.pi * 0.21 * t)) ** 4
        pitch_lag += (bob / max(1e-3, hip_h) * 2.5 - pitch_lag) * min(1.0, dt / 0.12)
        count = max(1, len(tail_names))
        for k, name in enumerate(tail_names):
            pose_h[name] = rig.head_of(name, pose_q, pose_h)
            share = k / max(1, count - 1)
            pitch_k = (d_carry if k == 0 else 0.0) - d_curl * (share ** 1.5) / count * 2.0
            pitch_k -= pitch_lag * 0.25 * (k / count)
            sway_k = amp / count * 1.6 * math.sin(2 * math.pi * hz * t - 0.7 * k) * (0.5 + share)
            tail_lag[k] += (sway_k - tail_lag[k]) * min(1.0, dt / (0.03 + 0.02 * k))
            delta_q = q_mul(q_axis_angle(UP, tail_lag[k]), q_axis_angle(LATERAL, pitch_k))
            pose_q[name] = q_mul(delta_q, rig.child_default(name, pose_q))

        # ---- legs: scapula, then IK to the planted (or swinging) foot
        for leg in LEGS:
            names = legs[leg]["bones"]
            front = legs[leg]["front"]
            target = v_sub(feet_world[leg], origin)
            target = _rz(-yaw, target)
            l1, l2, l3, _l4 = l_leg[leg]
            if front:
                scap = legs[leg]["scapula"]
                pose_h[scap] = rig.head_of(scap, pose_q, pose_h)
                default_q = rig.child_default(scap, pose_q)
                shoulder_now = rig.point(scap, rig.bones[scap].tail, {**pose_q, scap: default_q}, pose_h)
                angle = math.atan2(target[0] - shoulder_now[0], max(1e-3, shoulder_now[2] - target[2]))
                pose_q[scap] = q_mul(q_axis_angle(LATERAL, -0.35 * angle), default_q)
                joint = rig.head_of(names[0], pose_q, pose_h)
            else:
                joint = rig.head_of(names[0], pose_q, pose_h)
            angle = math.atan2(target[0] - joint[0], max(1e-3, joint[2] - target[2]))
            s = lifts[leg]
            m = meta_dir(leg, angle, s, sit_e)
            ankle = v_sub(target, v_scale(m, l3))
            pole = (1.0, 0.0, 0.0) if not front else (-1.0, 0.0, 0.0)
            pole = q_rotate(rb, pole)
            knee, end, missed = _solve_two(joint, ankle, l1, l2, pole)
            if missed and swing[leg] is None:
                keys.reach_misses += 1
            ball = v_add(end, v_scale(m, l3))
            toes = rest_toes[leg] if sp["foot"] == "hoof" else (1.0, 0.0, 0.0)
            if s > 0:
                toes = _turn_lateral(toes, -math.radians(40.0) * math.sin(math.pi * s))
            seq = ((names[0], joint, knee), (names[1], knee, end), (names[2], end, ball))
            for name, a, b in seq:
                pose_h[name] = rig.head_of(name, pose_q, pose_h)
                d = v_sub(b, a)
                pose_q[name] = frame_quat(d, v_cross(v_unit(d), LATERAL))
            pose_h[names[3]] = rig.head_of(names[3], pose_q, pose_h)
            pose_q[names[3]] = frame_quat(toes, v_cross(v_unit(toes), LATERAL))

        # ---- breathing
        breath = 1.0 + (0.022 + 0.02 * run_level) * math.sin(2 * math.pi * breath_hz * (1 + 1.5 * run_level) * t)
        keys.ribs_scale.append(breath)
        keys.sit.append(sit_e)
        # ---- the keys: each bone's basis
        for name in rig.order:
            if name not in pose_q:
                pose_h[name] = rig.head_of(name, pose_q, pose_h) if rig.bones[name].parent else rig.bones[name].head
                pose_q[name] = rig.child_default(name, pose_q)
            basis = rig.basis(name, pose_q)
            prev = keys.rotations[name][-1] if keys.rotations[name] else None
            if prev is not None and sum(a * b for a, b in zip(prev, basis)) < 0:
                basis = tuple(-c for c in basis)
            keys.rotations[name].append(basis)
        loc_world = v_sub(pose_h["hips"], rig.bones["hips"].head)
        keys.hips_location.append(q_rotate(q_conj(rig.rest_q["hips"]), loc_world))
    return keys


def _side_axis(q) -> tuple:
    """The X axis of a frame (a bone's side axis)."""
    return q_rotate(q, (1.0, 0.0, 0.0))


def _turn_lateral(v, angle: float):
    """v turned about the body's side axis (+Y): a positive angle tips a downward vector forwards."""
    c, s = math.cos(angle), math.sin(angle)
    return (v[0] * c - v[2] * s, v[1], v[0] * s + v[2] * c)
