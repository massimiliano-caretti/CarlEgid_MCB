"""
Reads the skeleton and the animation clips of a binary glTF (.glb) in pure Python, without Blender's importer.

Why: the run and walk cycles come from a CC0 animation library shipped as one GLB (about 45 clips, a mannequin mesh).
Importing it into Blender costs a second and leaves objects to clean up; parsing only the nodes and the few clips we
need takes milliseconds, keeps the scene clean, and lets the retargeting be unit-tested outside Blender.

The file is untrusted data: sizes and indices are checked, nothing in it is ever executed.
"""

from __future__ import annotations

import bisect
import json
import struct
from dataclasses import dataclass, field

from .motion_math import IDENTITY, Quat, Vec, q_mul, q_norm, q_rotate, q_slerp, v_add, v_lerp, v_scale

MAX_GLB_BYTES = 256 * 1024 * 1024
_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
_FORMATS = {5126: ("f", 4, None), 5120: ("b", 1, 127.0), 5121: ("B", 1, 255.0), 5122: ("h", 2, 32767.0),
            5123: ("H", 2, 65535.0), 5125: ("I", 4, None)}


class GlbError(ValueError):
    """The file is not a GLB this reader understands (or it is damaged)."""


@dataclass
class Node:
    name: str
    parent: int                                   # -1 for a root
    translation: Vec = (0.0, 0.0, 0.0)
    rotation: Quat = IDENTITY                     # (w, x, y, z)
    scale: float = 1.0                            # uniform part of the node's scale (rigs here are uniform)


@dataclass
class Track:
    times: list[float]
    values: list[tuple]                           # Vec for translation, Quat (w, x, y, z) for rotation
    step: bool = False

    def sample(self, t: float):
        times, values = self.times, self.values
        if t <= times[0]:
            return values[0]
        if t >= times[-1]:
            return values[-1]
        i = bisect.bisect_right(times, t) - 1
        if self.step:
            return values[i]
        t0, t1 = times[i], times[i + 1]
        k = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
        a, b = values[i], values[i + 1]
        return q_slerp(a, b, k) if len(a) == 4 else v_lerp(a, b, k)


@dataclass
class Clip:
    name: str
    duration: float
    translation: dict[int, Track] = field(default_factory=dict)
    rotation: dict[int, Track] = field(default_factory=dict)


@dataclass
class Rig:
    nodes: list[Node]
    clips: dict[str, Clip]

    def index(self) -> dict[str, int]:
        return {node.name: i for i, node in enumerate(self.nodes)}

    def world(self, clip: Clip | None = None, t: float = 0.0) -> list[tuple[Vec, Quat, float]]:
        """(position, rotation, uniform scale) of every node in the file's frame, at time t of the clip (None = rest)."""
        out: list[tuple[Vec, Quat, float] | None] = [None] * len(self.nodes)

        def solve(i: int) -> tuple[Vec, Quat, float]:
            if out[i] is not None:
                return out[i]
            node = self.nodes[i]
            loc, rot = node.translation, node.rotation
            if clip is not None:
                if i in clip.translation:
                    loc = clip.translation[i].sample(t)
                if i in clip.rotation:
                    rot = q_norm(clip.rotation[i].sample(t))
            if node.parent < 0:
                result = (loc, rot, node.scale)
            else:
                ploc, prot, pscale = solve(node.parent)
                result = (v_add(ploc, q_rotate(prot, v_scale(loc, pscale))), q_mul(prot, rot), pscale * node.scale)
            out[i] = result
            return result

        return [solve(i) for i in range(len(self.nodes))]


def _chunks(data: bytes) -> tuple[dict, bytes]:
    if len(data) < 20 or len(data) > MAX_GLB_BYTES:
        raise GlbError("not a GLB (size)")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or length > len(data):
        raise GlbError("not a glTF 2.0 binary file")
    offset, doc, binary = 12, None, b""
    while offset + 8 <= length:
        size, kind = struct.unpack_from("<I4s", data, offset)
        body = data[offset + 8: offset + 8 + size]
        if len(body) != size:
            raise GlbError("truncated chunk")
        if kind == b"JSON" and doc is None:
            doc = json.loads(body.decode("utf-8"))
        elif kind == b"BIN\x00" and not binary:
            binary = body
        offset += 8 + size                        # chunk lengths are padded to 4 bytes by the format itself
    if not isinstance(doc, dict):
        raise GlbError("no JSON chunk")
    return doc, binary


def _accessor(doc: dict, binary: bytes, index: int) -> list[tuple]:
    accessors, views = doc.get("accessors", []), doc.get("bufferViews", [])
    if not 0 <= index < len(accessors):
        raise GlbError(f"accessor {index} out of range")
    acc = accessors[index]
    if "sparse" in acc:
        raise GlbError("sparse accessors are not supported")
    width = _COMPONENTS.get(acc.get("type"))
    fmt = _FORMATS.get(acc.get("componentType"))
    count = int(acc.get("count", 0))
    if width is None or fmt is None or count < 0 or "bufferView" not in acc:
        raise GlbError(f"accessor {index}: unsupported layout")
    view_index = acc["bufferView"]
    if not 0 <= view_index < len(views):
        raise GlbError(f"accessor {index}: bad buffer view")
    view = views[view_index]
    code, size, norm = fmt
    stride = view.get("byteStride") or size * width
    start = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    end = start + stride * (count - 1) + size * width if count else start
    if start < 0 or end > len(binary) or end > int(view.get("byteOffset", 0)) + int(view.get("byteLength", 0)):
        raise GlbError(f"accessor {index}: data outside its buffer")
    unpack = struct.Struct("<" + code * width).unpack_from
    scale = (1.0 / norm) if (norm and acc.get("normalized", code in "bh")) else 1.0
    return [tuple(v * scale for v in unpack(binary, start + i * stride)) for i in range(count)]


def read_glb(data: bytes, clip_names: set[str] | None = None) -> Rig:
    """The node tree (rest pose) and the clips named in clip_names (all when None) of a GLB file's bytes."""
    doc, binary = _chunks(data)
    raw_nodes = doc.get("nodes", [])
    parents = [-1] * len(raw_nodes)
    for i, node in enumerate(raw_nodes):
        for child in node.get("children", []):
            if not 0 <= child < len(raw_nodes) or parents[child] != -1:
                raise GlbError("bad node tree")
            parents[child] = i
    nodes = []
    for i, node in enumerate(raw_nodes):
        x, y, z, w = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
        sx, sy, sz = node.get("scale", (1.0, 1.0, 1.0))
        nodes.append(Node(name=str(node.get("name", f"node{i}")), parent=parents[i],
                          translation=tuple(float(v) for v in node.get("translation", (0.0, 0.0, 0.0))),
                          rotation=q_norm((float(w), float(x), float(y), float(z))),
                          scale=(abs(float(sx)) + abs(float(sy)) + abs(float(sz))) / 3.0))
    clips: dict[str, Clip] = {}
    for anim in doc.get("animations", []):
        name = str(anim.get("name", ""))
        if clip_names is not None and name not in clip_names:
            continue
        clip = Clip(name=name, duration=0.0)
        samplers = anim.get("samplers", [])
        for channel in anim.get("channels", []):
            target, sampler_index = channel.get("target", {}), channel.get("sampler", -1)
            path, node_index = target.get("path"), target.get("node", -1)
            if path not in ("translation", "rotation") or not 0 <= node_index < len(nodes):
                continue
            if not 0 <= sampler_index < len(samplers):
                raise GlbError("bad sampler")
            sampler = samplers[sampler_index]
            interpolation = sampler.get("interpolation", "LINEAR")
            if interpolation == "CUBICSPLINE":
                raise GlbError("cubic-spline animation is not supported")
            times = [t[0] for t in _accessor(doc, binary, sampler["input"])]
            values = _accessor(doc, binary, sampler["output"])
            if not times or len(times) != len(values):
                raise GlbError(f"clip {name}: keys and values differ")
            if path == "rotation":
                values = [q_norm((v[3], v[0], v[1], v[2])) for v in values]
            track = Track(times=times, values=values, step=interpolation == "STEP")
            (clip.rotation if path == "rotation" else clip.translation)[node_index] = track
            clip.duration = max(clip.duration, times[-1])
        clips[name] = clip
    return Rig(nodes=nodes, clips=clips)
