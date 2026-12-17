"""
The road bike as numbers (engine/formats/scene3d/blender_side/kits/bicycle_geometry.py), no Blender needed:
  - the frame is sized to the rider (a taller rider, a longer and taller frame) with road-bike proportions: wheels
    on the ground, a believable wheelbase, the bar ahead of the saddle and about level with it;
  - the parts are valid meshes (indices in range, one material slot per face);
  - wheels roll without skidding and the gear keeps the cadence realistic at road speeds;
  - the saddle height gives the asked leg extension with the pedal at the bottom.
"""

from __future__ import annotations

import math

import pytest

from engine.formats.scene3d.blender_side.kits import bicycle_geometry as geo


def test_frame_scales_with_the_rider_and_keeps_road_proportions():
    small, tall = geo.frame_points(1.60), geo.frame_points(1.90)
    for p in (small, tall):
        assert p["rear"][2] == pytest.approx(geo.WHEEL_RADIUS) and p["front"][2] == pytest.approx(geo.WHEEL_RADIUS)
        assert 0.92 <= geo.wheelbase(p) <= 1.06                          # road bikes: ~0.95-1.02 m
        assert p["front"][1] < p["bb"][1] < p["rear"][1]                  # forward is -Y
        assert p["rear"][1] == pytest.approx(-p["front"][1])               # origin halfway between the wheels
        assert p["bar"][1] < p["saddle"][1] and abs(p["bar"][2] - p["saddle"][2]) < 0.15
        assert p["hood_l"][0] == pytest.approx(geo.BAR_HALF_WIDTH) and p["hood_r"][0] == pytest.approx(-0.21)
    assert tall["head_top"][2] > small["head_top"][2] and tall["saddle"][2] > small["saddle"][2]


@pytest.mark.parametrize("mesh", [geo.wheel_mesh(), geo.frame_mesh(geo.frame_points(1.75)), geo.crank_mesh(),
                                  geo.pedal_mesh()])
def test_parts_are_valid_meshes(mesh):
    vertices, faces, slots = mesh
    assert vertices and faces and len(faces) == len(slots)
    assert all(0 <= i < len(vertices) for face in faces for i in face)
    assert all(len(set(face)) == len(face) >= 3 for face in faces)
    assert all(math.isfinite(c) for v in vertices for c in v)


def test_wheel_size_and_spokes():
    vertices, _faces, slots = geo.wheel_mesh(24)
    radius = max(math.hypot(v[1], v[2]) for v in vertices)
    assert radius == pytest.approx(geo.WHEEL_RADIUS, abs=0.002)
    assert set(slots) == {0, 1, 2}


def test_rolling_and_gearing():
    assert geo.wheel_angle(2.0 * math.pi * geo.WHEEL_RADIUS) == pytest.approx(2.0 * math.pi)
    for speed in (7.0, 9.0):
        ratio = geo.gear_ratio(speed)
        cadence = speed / (2.0 * math.pi * geo.WHEEL_RADIUS) / ratio * 60.0
        assert 1.5 <= ratio <= 4.2 and cadence == pytest.approx(geo.CADENCE_RPM, rel=0.01)
    assert geo.gear_ratio(30.0) == 4.2                                   # past the biggest gear the legs spin faster


def test_saddle_height_gives_the_leg_extension():
    upper, lower = 0.45, 0.43
    hip_from_saddle, ankle_from_pedal = (0.0, 0.0, 0.08), (0.0, 0.02, 0.09)
    saddle = geo.saddle_height(upper, lower, hip_from_saddle, ankle_from_pedal, 1.75, extension=0.95)
    p = geo.frame_points(1.75, saddle)
    hip = tuple(a + b for a, b in zip(p["saddle"], hip_from_saddle))
    ankle = tuple(a + b for a, b in zip((p["bb"][0], p["bb"][1], p["bb"][2] - geo.CRANK), ankle_from_pedal))
    assert math.dist(hip, ankle) == pytest.approx(0.95 * (upper + lower), abs=0.002)
