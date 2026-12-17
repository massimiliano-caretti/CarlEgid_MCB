"""
The pure-Python motion of the actors kit (engine/formats/scene3d/blender_side/kits/motion_*.py), no Blender needed:
  - quaternion helpers agree with each other (rotation, between, slerp, matrix, Y-up to Z-up);
  - the GLB reader reads a tiny hand-made file (nodes, a rotation clip) and refuses damaged ones;
  - the bone map pairs the library's names with the MPFB "game_engine" rig regardless of case;
  - the fitted gait loops (procedural always; the CC0 library when it is installed) keep the planted foot still at
    the target ground speed (slide under 2 cm), never put a sole under the ground, loop without a jump, and play at
    the cadence of the pace; the library's deep game-style crouch is limited; the 2-bone IK reaches its goal;
  - gait timing: per-person phase and speed, side lean.
The MPFB rig at rest is a fixture (tests/fixtures/scene3d/mpfb_game_engine_rest.json, read from MPFB 2.0.18).
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest

from engine.formats.scene3d.blender_side.kits import motion_cycles, motion_gait
from engine.formats.scene3d.blender_side.kits.motion_blender import gait_times, side_lean
from engine.formats.scene3d.blender_side.kits.motion_footlock import solve_two_bone
from engine.formats.scene3d.blender_side.kits.motion_gltf import GlbError, read_glb
from engine.formats.scene3d.blender_side.kits.motion_math import (q_axis_angle, q_between, q_conj, q_from_matrix,
                                                                  q_mul, q_rotate, q_slerp, to_z_up_quat,
                                                                  to_z_up_vec)
from engine.formats.scene3d.blender_side.kits.motion_procedural import procedural_cycle
from engine.formats.scene3d.blender_side.kits.motion_retarget import TargetRest, default_bone_map, forward_points

REST = Path(__file__).resolve().parents[3] / "fixtures" / "scene3d" / "mpfb_game_engine_rest.json"


@pytest.fixture(scope="module")
def target() -> TargetRest:
    return TargetRest.from_rows(json.loads(REST.read_text()))


def _close(a, b, tol=1e-6):
    return all(abs(x - y) < tol for x, y in zip(a, b))


def test_quaternion_helpers_agree():
    q = q_axis_angle((0.0, 0.0, 1.0), math.pi / 2)
    assert _close(q_rotate(q, (1.0, 0.0, 0.0)), (0.0, 1.0, 0.0))
    assert _close(q_rotate(q_mul(q, q_conj(q)), (0.3, 0.2, 0.1)), (0.3, 0.2, 0.1))
    between = q_between((1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    assert _close(q_rotate(between, (1.0, 0.0, 0.0)), (0.0, 0.0, 1.0))
    assert _close(q_rotate(q_between((1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)), (1.0, 0.0, 0.0)), (-1.0, 0.0, 0.0))
    half = q_slerp((1.0, 0.0, 0.0, 0.0), q, 0.5)
    assert _close(q_rotate(half, (1.0, 0.0, 0.0)), (math.sqrt(0.5), math.sqrt(0.5), 0.0))
    matrix = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
    m = q_from_matrix(matrix)
    assert _close(q_rotate(m, (1.0, 0.0, 0.0)), (0.0, 1.0, 0.0))
    # glTF is Y-up: its up (0, 1, 0) is Blender's +Z, its forward +Z is Blender's -Y
    assert _close(to_z_up_vec((0.0, 1.0, 0.0)), (0.0, 0.0, 1.0))
    assert _close(to_z_up_vec((0.0, 0.0, 1.0)), (0.0, -1.0, 0.0))
    spin = to_z_up_quat(q_axis_angle((0.0, 1.0, 0.0), 0.7))           # about glTF's up = about Blender's Z
    assert _close(q_rotate(spin, (0.0, 0.0, 1.0)), (0.0, 0.0, 1.0))


def _glb(doc: dict, binary: bytes) -> bytes:
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    binary += b"\0" * (-len(binary) % 4)
    total = 12 + 8 + len(body) + 8 + len(binary)
    return (struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(body), b"JSON") + body
            + struct.pack("<I4s", len(binary), b"BIN\x00") + binary)


def _tiny_glb() -> bytes:
    times = struct.pack("<2f", 0.0, 1.0)
    s = math.sqrt(0.5)
    rotations = struct.pack("<8f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, s, s)       # identity, then 90 deg about Z
    doc = {"asset": {"version": "2.0"},
           "nodes": [{"name": "root", "children": [1]}, {"name": "thigh_l", "translation": [0.0, 1.0, 0.0]}],
           "buffers": [{"byteLength": 40}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 8},
                           {"buffer": 0, "byteOffset": 8, "byteLength": 32}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2, "type": "SCALAR"},
                         {"bufferView": 1, "componentType": 5126, "count": 2, "type": "VEC4"}],
           "animations": [{"name": "Spin", "samplers": [{"input": 0, "output": 1}],
                           "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}]},
                          {"name": "Other", "samplers": [], "channels": []}]}
    return _glb(doc, times + rotations)


def test_glb_reader_reads_nodes_and_clips():
    rig = read_glb(_tiny_glb(), {"Spin"})
    assert [n.name for n in rig.nodes] == ["root", "thigh_l"] and rig.nodes[1].parent == 0
    assert list(rig.clips) == ["Spin"] and rig.clips["Spin"].duration == 1.0
    rest = rig.world()
    assert _close(rest[1][0], (0.0, 1.0, 0.0))
    turned = rig.world(rig.clips["Spin"], 1.0)
    assert _close(turned[1][0], (-1.0, 0.0, 0.0), 1e-5)                   # the child swings with the root
    half = rig.world(rig.clips["Spin"], 0.5)
    assert _close(half[1][0], (-math.sqrt(0.5), math.sqrt(0.5), 0.0), 1e-5)


@pytest.mark.parametrize("damage", ["magic", "truncated", "accessor"])
def test_glb_reader_refuses_damaged_files(damage):
    data = bytearray(_tiny_glb())
    if damage == "magic":
        data[0:4] = b"gltf"
    elif damage == "truncated":
        data = data[:-12]
        data[8:12] = struct.pack("<I", len(data))
    else:
        doc_len = struct.unpack_from("<I", data, 12)[0]
        doc = json.loads(bytes(data[20:20 + doc_len]))
        doc["accessors"][1]["count"] = 99
        binary = bytes(data[20 + doc_len + 8:])
        data = bytearray(_glb(doc, binary))
    with pytest.raises(GlbError):
        read_glb(bytes(data))


def test_bone_map_ignores_case_and_skips_unknown(target):
    names = [b.name for b in target.bones]
    mapping = default_bone_map(names, ["root", "pelvis", "Head", "thigh_l", "ball_leaf_l", "Weapon"])
    assert mapping.get("head") == "Head" and mapping.get("thigh_l") == "thigh_l"
    assert "Weapon" not in mapping.values()


@pytest.mark.parametrize("kind, pace_name", [("runner", "race"), ("runner", "easy"), ("walker", "easy")])
def test_procedural_gait_is_planted_grounded_and_seamless(target, kind, pace_name):
    speed, cadence, duty, _clip = motion_gait.pace(kind, pace_name)
    source = procedural_cycle(target, "walk" if kind == "walker" else "run")
    cycle, report = motion_cycles.fit(target, source, speed, cadence, duty, 24.0)
    assert report.max_slide_cm < 2.0
    assert report.min_sole_z_cm > -0.5 and report.max_float_cm < 5.0
    assert report.seam_deg < 8.0
    assert abs(report.cadence - cadence) / cadence < 0.15
    assert report.contact_time > 0.05
    assert cycle.samples == len(cycle.rotations) == len(cycle.pelvis)


def _planted_leg_ratios(target, cycle) -> list[float]:
    """hip-to-ankle distance / leg length of every planted leg over the loop (1 = straight)."""
    bones = target.by_name()
    points = {f"{k}_{s}": (bones[b].name, bones[b].head) for s in ("l", "r")
              for k, b in (("hip", f"thigh_{s}"), ("ankle", f"foot_{s}"))}
    length = math.dist(bones["thigh_l"].head, bones["calf_l"].head) + math.dist(bones["calf_l"].head,
                                                                                 bones["foot_l"].head)
    out = []
    for world, pelvis, labels in zip(cycle.rotations, cycle.pelvis, cycle.contacts):
        where = forward_points(target, world, pelvis, points)
        out += [math.dist(where[f"hip_{s}"], where[f"ankle_{s}"]) / length for s in {x[-1] for x in labels}]
    return out


def test_library_gait_when_installed(target):
    path, _note = motion_cycles.find_library("")
    if not path:
        pytest.skip("the CC0 animation library is not installed (scripts/install/fetch_3d_assets.py)")
    for kind, pace_name in (("runner", "race"), ("runner", "easy"), ("walker", "easy")):
        speed, cadence, duty, clip = motion_gait.pace(kind, pace_name)
        source = motion_cycles.retarget(motion_cycles.load_library(path), clip, target)
        cycle, report = motion_cycles.fit(target, source, speed, cadence, duty, 24.0)
        assert report.max_slide_cm < 2.0 and report.min_sole_z_cm > -0.5 and report.seam_deg < 3.0
        assert report.max_float_cm < 2.5                                 # no planted foot hovering
        # the game clip's deep crouch (knee ~90 deg, ratio 0.69) is limited: ratio 0.85 = knee ~60 deg at worst
        assert min(_planted_leg_ratios(target, cycle)) > 0.85
        if kind == "runner":
            assert 0.12 <= report.contact_time <= 0.3 and report.max_flight_cm < 25.0


def test_paces_are_believable():
    assert 5.0 <= motion_gait.pace("runner", "race")[0] <= 5.5
    assert 2.7 <= motion_gait.pace("runner", "easy")[0] <= 3.3
    assert 1.2 <= motion_gait.pace("walker", "easy")[0] <= 1.6
    assert all(7.0 <= motion_gait.pace("cyclist", p)[0] <= 9.0 for p in ("easy", "race"))
    assert motion_gait.pace("runner", "sprint") == motion_gait.pace("runner", "easy")
    with pytest.raises(ValueError):
        motion_gait.pace("swimmer", "easy")


def test_two_bone_ik_reaches_and_keeps_lengths():
    hip, knee, ankle = (0.0, 0.0, 1.0), (0.0, -0.05, 0.55), (0.0, 0.0, 0.1)
    goal = (0.0, -0.2, 0.2)
    new_knee, new_ankle = solve_two_bone(hip, knee, ankle, goal)
    assert math.dist(new_ankle, goal) < 1e-6
    assert abs(math.dist(hip, new_knee) - math.dist(hip, knee)) < 1e-6
    assert abs(math.dist(new_knee, new_ankle) - math.dist(knee, ankle)) < 1e-6
    assert new_knee[1] < 0.0                                             # the knee still bends forward (-Y)


def test_gait_times_follow_speed_and_phase():
    times = gait_times([5.0] * 5, loop_speed=5.0, loop_frames=16.0, phase=0.25, fps=24)
    assert times == [4.0, 5.0, 6.0, 7.0, 8.0]
    faster = gait_times([5.25] * 3, loop_speed=5.0, loop_frames=16.0, phase=0.0, fps=24)
    assert faster[-1] == pytest.approx(2.1)
    lean = side_lean([0.0, 4.0, 8.0], 16.0, 0.03, 0.9)
    assert lean[0] == 0.0 and lean[1] > 0.0 and abs(lean[2]) < 1e-12
