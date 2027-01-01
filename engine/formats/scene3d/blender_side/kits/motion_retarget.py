"""
Retargeting a clip of the CC0 animation library onto the MakeHuman (MPFB) "game_engine" rig, in pure Python.

The two skeletons share the Unreal-style bone names (pelvis, spine_01..03, thigh_l, calf_l, foot_l, ball_l...), both
face -Y in Blender, but their rest poses differ (the library's rig rests in a T-pose, MPFB's in an A-pose, with other
proportions). Copying local rotations would put the arms 45 degrees too low, so the transfer works on directions:

    D_b(t) = Ps_b(t) * Rs_b^-1        the world rotation that takes the source bone from its rest to frame t
    Q_b    = shortest arc (target rest direction -> source rest direction), from the bone chain table below
    Pt_b(t)= D_b(t) * Q_b * Rt_b      the target bone points where the source bone points, at every frame

Then Pt_b is turned into Blender's pose-bone basis (relative to the rest and to the posed parent). The pelvis moves
by the source pelvis offset scaled by the ratio of hip heights. Everything is in Blender's armature space (+Z up).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .motion_gltf import Rig
from .motion_math import (IDENTITY, Quat, Vec, q_between, q_conj, q_from_matrix, q_mul, q_rotate, to_z_up_quat,
                          to_z_up_vec, v_add, v_scale, v_sub)

# Target bone -> the child whose head gives the bone's direction (the same names exist in the source rig)
CHAIN = {
    "pelvis": "spine_01", "spine_01": "spine_02", "spine_02": "spine_03", "spine_03": "neck_01", "neck_01": "head",
    **{f"{a}_{s}": b for s in ("l", "r") for a, b in (
        ("clavicle", f"upperarm_{s}"), ("upperarm", f"lowerarm_{s}"), ("lowerarm", f"hand_{s}"),
        ("hand", f"middle_01_{s}"), ("thigh", f"calf_{s}"), ("calf", f"foot_{s}"), ("foot", f"ball_{s}"))},
    **{f"{f}_0{i}_{s}": f"{f}_0{i + 1}_{s}" for f in ("index", "middle", "ring", "pinky", "thumb")
       for i in (1, 2) for s in ("l", "r")},
}
# Leaves whose direction comes from a source-only end bone (the library has *_04_leaf and ball_leaf bones)
SOURCE_LEAF = {
    **{f"ball_{s}": f"ball_leaf_{s}" for s in ("l", "r")},
    **{f"{f}_03_{s}": f"{f}_04_leaf_{s}" for f in ("index", "middle", "ring", "pinky", "thumb") for s in ("l", "r")},
}
NOT_ANIMATED = {"root", "Root"}                     # the in-place clips keep the root still; actors move as objects


def default_bone_map(target_names, source_names) -> dict[str, str]:
    """Target bone -> source node of the same name, ignoring case (MPFB says "head", the library "Head")."""
    by_lower = {name.lower(): name for name in source_names}
    return {name: by_lower[name.lower()] for name in target_names
            if name.lower() in by_lower and name not in NOT_ANIMATED}


@dataclass
class Bone:
    name: str
    parent: str | None
    head: Vec
    tail: Vec
    rot: Quat                                       # the rest orientation (bone.matrix_local's rotation)


@dataclass
class TargetRest:
    """The target armature at rest, bones listed parents first (what Blender's armature.bones gives)."""

    bones: list[Bone]

    @classmethod
    def from_rows(cls, rows: list[dict]) -> TargetRest:
        """From [{"name", "parent", "head", "tail", "matrix": 3x3 or 4x4 rows}], e.g. read from bpy in the kit."""
        return cls([Bone(r["name"], r.get("parent"), tuple(r["head"]), tuple(r["tail"]), q_from_matrix(r["matrix"]))
                    for r in rows])

    def by_name(self) -> dict[str, Bone]:
        return {bone.name: bone for bone in self.bones}

    def hip_height(self) -> float:
        bones = self.by_name()
        thighs = [bones[n].head[2] for n in ("thigh_l", "thigh_r") if n in bones]
        return sum(thighs) / len(thighs) if thighs else 0.9


@dataclass
class Cycle:
    """One loop of a gait on the target rig: world rotations of the bones and the pelvis offset, per sample."""

    name: str
    duration: float                                 # seconds of one loop at the native speed
    rotations: list[dict[str, Quat]]                # per sample: bone -> world rotation (armature space)
    pelvis: list[Vec]                               # per sample: pelvis offset from its rest position (metres)
    notes: list[str] = field(default_factory=list)
    contacts: list[set[str]] = field(default_factory=list)   # per sample: sole points on the ground (gait maths)

    @property
    def samples(self) -> int:
        return len(self.rotations)


def _source_frames(rig: Rig, clip_name: str, samples: int):
    clip = rig.clips[clip_name]
    for k in range(samples):
        yield [(to_z_up_vec(p), to_z_up_quat(q)) for p, q, _s in rig.world(clip, clip.duration * k / samples)]


def alignment(rig: Rig, target: TargetRest, bone_map: dict[str, str]) -> dict[str, Quat]:
    """Q_b for every mapped target bone: the rotation that makes the target rest bone point like the source one."""
    index = rig.index()
    rest = [to_z_up_vec(p) for p, _q, _s in rig.world()]
    bones = target.by_name()
    out: dict[str, Quat] = {}
    for bone in target.bones:
        parent_q = out.get(bone.parent, IDENTITY) if bone.parent else IDENTITY
        if bone.name not in bone_map:
            out[bone.name] = parent_q
            continue
        src = index[bone_map[bone.name]]
        child = CHAIN.get(bone.name)
        if child in bones and child in bone_map:
            t_dir, s_child = v_sub(bones[child].head, bone.head), index[bone_map[child]]
        elif bone.name in SOURCE_LEAF and SOURCE_LEAF[bone.name] in index:
            t_dir, s_child = v_sub(bone.tail, bone.head), index[SOURCE_LEAF[bone.name]]
        else:
            out[bone.name] = parent_q                  # no direction to compare (the head): follow the parent
            continue
        out[bone.name] = q_between(t_dir, v_sub(rest[s_child], rest[src]))
    return out


def retarget(rig: Rig, clip_name: str, target: TargetRest, bone_map: dict[str, str] | None = None,
             sample_rate: float = 30.0) -> Cycle:
    """The clip as a Cycle on the target rig: samples at sample_rate over one loop (the last sample is not repeated)."""
    if clip_name not in rig.clips:
        raise KeyError(f"clip {clip_name!r} not in the file")
    names = [bone.name for bone in target.bones]
    bone_map = bone_map or default_bone_map(names, [node.name for node in rig.nodes])
    index = rig.index()
    q_align = alignment(rig, target, bone_map)
    rest_src = [(to_z_up_vec(p), to_z_up_quat(q)) for p, q, _s in rig.world()]
    pelvis_src = index.get(bone_map.get("pelvis", ""), -1)
    src_hip = sum(rest_src[index[n]][0][2] for n in ("thigh_l", "thigh_r") if n in index) / 2.0 or 0.92
    k = target.hip_height() / src_hip
    clip = rig.clips[clip_name]
    samples = max(2, round(clip.duration * sample_rate))
    bones = target.by_name()
    rotations, pelvis = [], []
    for frame in _source_frames(rig, clip_name, samples):
        world: dict[str, Quat] = {}
        for bone in target.bones:
            if bone.name in bone_map:
                i = index[bone_map[bone.name]]
                delta = q_mul(frame[i][1], q_conj(rest_src[i][1]))
                world[bone.name] = q_mul(delta, q_mul(q_align[bone.name], bone.rot))
            elif bone.parent in world:                # unmapped: carried rigidly by the posed parent
                parent = bones[bone.parent]
                world[bone.name] = q_mul(world[bone.parent], q_mul(q_conj(parent.rot), bone.rot))
            else:
                world[bone.name] = bone.rot
        rotations.append(world)
        offset = v_sub(frame[pelvis_src][0], rest_src[pelvis_src][0]) if pelvis_src >= 0 else (0.0, 0.0, 0.0)
        pelvis.append(v_scale(offset, k))
    return Cycle(name=clip_name, duration=clip.duration, rotations=rotations, pelvis=pelvis,
                 notes=[f"{clip_name}: {samples} samples, scale {k:.3f}"])


def to_basis(target: TargetRest, cycle: Cycle) -> tuple[dict[str, list[Quat]], list[Vec]]:
    """Blender pose-bone keys: rotation_quaternion per bone per sample, and the pelvis location per sample.

    Blender: posed = posed_parent * rest_parent^-1 * rest * basis  =>  basis = rest^-1 * rest_parent * posed_parent^-1
    * posed (rotations); a root bone's basis is rest^-1 * posed. The pelvis location is its offset in its rest frame.
    """
    bones = target.by_name()
    keys: dict[str, list[Quat]] = {bone.name: [] for bone in target.bones}
    for world in cycle.rotations:
        for bone in target.bones:
            posed = world[bone.name]
            if bone.parent and bone.parent in world:
                parent = bones[bone.parent]
                local = q_mul(q_conj(bone.rot), q_mul(parent.rot, q_mul(q_conj(world[bone.parent]), posed)))
            else:
                local = q_mul(q_conj(bone.rot), posed)
            keys[bone.name].append(local)
    pelvis_rot = bones["pelvis"].rot if "pelvis" in bones else IDENTITY
    locations = [q_rotate(q_conj(pelvis_rot), offset) for offset in cycle.pelvis]
    return keys, locations


def forward_points(target: TargetRest, world: dict[str, Quat], pelvis_offset: Vec,
                   points: dict[str, tuple[str, Vec]]) -> dict[str, Vec]:
    """Where rest-space points carried by bones go in one posed sample (forward kinematics from the pelvis).

    points: label -> (bone, rest position). Used for the feet (heel, ball, toe) and the hands.
    """
    bones = target.by_name()
    heads: dict[str, Vec] = {}
    for bone in target.bones:
        if bone.parent is None or bone.parent not in heads:
            head = bone.head
        else:
            parent = bones[bone.parent]
            moved = q_mul(world[bone.parent], q_conj(parent.rot))
            head = v_add(heads[bone.parent], q_rotate(moved, v_sub(bone.head, parent.head)))
        heads[bone.name] = v_add(head, pelvis_offset) if bone.name == "pelvis" else head
    out = {}
    for label, (name, rest) in points.items():
        bone = bones[name]
        moved = q_mul(world[name], q_conj(bone.rot))
        out[label] = v_add(heads[name], q_rotate(moved, v_sub(rest, bone.head)))
    return out
