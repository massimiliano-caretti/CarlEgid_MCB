"""
The director's framing (engine/formats/scene3d/blender_side/kits/framing.py, pure maths) and its use by the shot plan
(shot_math.plan_shot):
  - the projection puts the look point at the centre and the frame's edges at 1;
  - fit_distance puts the box at exactly the asked share of the frame, nearer for a smaller box or a longer lens;
  - keep_in_frame moves back only the cameras that cut the box, along their line of sight;
  - a slow orbit's arc follows the length, within its range; the aperture is wide for a small subject seen close and
    closes for a deep one, within its limits;
  - a small subject's focus box brings the camera close: the goldfish's bowl fills a good part of the frame on every
    frame of a slow orbit.
"""

from __future__ import annotations

import math

import pytest

from engine.formats.scene3d.blender_side.kits import framing, shot_math

BOWL = (-0.15, -0.15, 0.75, 0.15, 0.15, 1.01)


def test_the_projection_centre_and_edges():
    cam, look = (0.0, -2.0, 1.0), (0.0, 0.0, 1.0)
    assert framing.project(cam, look, 50.0, look)[:2] == pytest.approx((0.0, 0.0))
    tan_w, _tan_h = framing.half_tangents(50.0)
    x, y, depth = framing.project(cam, look, 50.0, (2.0 * tan_w, 0.0, 1.0))      # on the right edge
    assert (x, y, depth) == pytest.approx((1.0, 0.0, 2.0))
    assert framing.project(cam, look, 50.0, (0.0, -3.0, 1.0))[0] == math.inf  # behind the camera


@pytest.mark.parametrize("fill", [0.5, 0.74])
def test_fit_distance_fills_the_frame_as_asked(fill):
    direction = (0.3, -1.0, 0.25)
    d = framing.fit_distance(BOWL, direction, 50.0, fill)
    middle = framing.centre(BOWL)
    unit = [v / math.sqrt(sum(c * c for c in direction)) for v in direction]
    cam = tuple(middle[k] + unit[k] * d for k in range(3))
    assert framing.extent(cam, middle, 50.0, BOWL) == pytest.approx(fill, abs=1e-3)
    bigger = (BOWL[0] - 0.2, BOWL[1] - 0.2, BOWL[2], BOWL[3] + 0.2, BOWL[4] + 0.2, BOWL[5] + 0.3)
    assert framing.fit_distance(bigger, direction, 50.0, fill) > d
    assert framing.fit_distance(BOWL, direction, 85.0, fill) > d


def test_keep_in_frame_moves_back_only_the_cameras_that_cut():
    look = framing.centre(BOWL)
    near = (look[0], look[1] - 0.25, look[2] + 0.05)           # far too close: the bowl overflows the frame
    fine = (look[0], look[1] - 3.0, look[2] + 0.4)
    out = framing.keep_in_frame([near, fine], [look, look], 50.0, BOWL)
    assert out[1] == fine
    assert framing.extent(out[0], look, 50.0, BOWL) <= 0.94
    before, after = [c - l for c, l in zip(near, look)], [c - l for c, l in zip(out[0], look)]
    ratio = after[1] / before[1]
    assert ratio > 1 and after == pytest.approx([v * ratio for v in before])    # straight back along its view


def test_orbit_span_and_aperture_limits():
    assert framing.orbit_span(0.5) == framing.ORBIT_RANGE[0]
    assert framing.orbit_span(4.0) == pytest.approx(28.0)
    assert framing.orbit_span(60.0) == framing.ORBIT_RANGE[1]
    close = framing.aperture(1.0, framing.SHARP * 0.3, 50.0)
    assert 2.0 <= close <= 8.0                                  # a bowl seen close: the room behind goes soft
    assert framing.aperture(1.0, 1.2, 50.0) > close             # a deeper subject: more of it sharp
    assert framing.aperture(30.0, 5.0, 35.0) == 2.0             # far away everything is already sharp
    assert framing.aperture(0.3, 3.0, 85.0) == 16.0


def test_a_small_subject_fills_the_frame_through_a_slow_orbit():
    table = (-0.5, -0.5, 0.0, 0.5, 0.5, 1.01)
    cams, looks, lens = shot_math.plan_shot(table, 48, "wide", "orbit", 50.0, walls=(-2.5, -2.1, 2.5, 2.1),
                                            ceiling=2.7, seconds=2.0, focus=BOWL)
    fills = [framing.extent(cam, look, lens, BOWL) for cam, look in zip(cams, looks)]
    assert min(fills) > 0.45 and max(fills) <= 0.95           # close on the bowl, and never cut off
    turned = [math.degrees(math.atan2(c[1] - lk[1], c[0] - lk[0])) for c, lk in zip(cams, looks)]
    assert 5.0 < abs(turned[-1] - turned[0]) <= framing.ORBIT_RANGE[0] + 1.0       # 2 s: a short, slow arc
