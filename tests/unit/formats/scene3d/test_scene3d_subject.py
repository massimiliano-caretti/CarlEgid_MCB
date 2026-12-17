"""
The goldfish reads as the subject of its scene (engine/formats/scene3d/subject.py; on the Blender side, pure Python:
compose_motion._to_front, lib_leaves.weed, framing.subject_view, lib_fish.scale_palette), without Blender:
  - a swimmer in a container is sized to it: a goldfish's body about 1/4-1/3 of its bowl's inner width, at most
    SWIMMER_GROWTH times its library size, less for a shoal, never when the name asked a size;
  - it swims in the half of the water nearer the camera's mean position, and the bowl's weed grows on the far side;
  - on the two live specs of 2026-12-17 (lamp-lit, a slow orbit), on every 8th frame the fish's box takes a
    readable share of the picture and the weed covers at most 30% of it (it covered 98% before);
  - a small hero inside an opaque container (goldfish in a ceramic bowl) is seen over the rim on every frame: the
    camera is raised (framing.rim_elevation), they swim in the far half, and in EEVEE the water's surface is a clear
    sheet (it was a grey disc hiding them);
  - the fish's colour: a goldfish asked red, orange or gold is a goldfish's orange (hue 28-36 degrees in its albedo:
    measured on a Cycles still under AgX, docs/SCENE3D.md), any other colour on scales keeps its hue, deepened.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.formats.scene3d import subject
from engine.formats.scene3d.blender_side.kits import framing, lib_registry, shot_math
from engine.formats.scene3d.blender_side.kits.compose_motion import _half, track
from engine.formats.scene3d.blender_side.kits.lib_fish import GOLDFISH_HUE, hsv_of, scale_palette
from engine.formats.scene3d.blender_side.kits.lib_leaves import weed
from engine.formats.scene3d.blender_side.kits.lib_parts import parts_bounds
from engine.formats.scene3d.library import ITEMS
from tests.unit.formats.scene3d.test_composer_tidy import INKLING_LAMP, _objects, _step, _tool_path

BOWL = {"shape": "sphere", "centre": [0.0, 0.0, 0.135], "radius": 0.144, "zmin": 0.018, "zmax": 0.25, "water": 0.208}
# the qwen3.5:4b spec of the same request, 2026-12-17 (four objects, the bowl named twice)
QWEN_LAMP = {"seconds": 10, "setting": "room", "light": "lamp", "objects": [
    {"count": 1, "motion": "swim", "what": "red goldfish", "where": "in"},
    {"count": 1, "motion": "none", "what": "spherical glass aquarium", "where": "on"},
    {"count": 1, "motion": "none", "what": "wooden table", "where": "in"},
    {"count": 1, "motion": "none", "what": "spherical glass aquarium on wooden table", "where": "in"}],
    "people": [], "shot": "orbit", "move": "orbit", "quality": "high"}
MIN_SHARE = 0.005             # the fish's box: half a percent of the picture at least (0.25% before)
MAX_HIDDEN = 0.3


# ---- the swimmer's size -------------------------------------------------------------------------------------------

def test_a_goldfish_is_sized_to_its_bowl_body_a_quarter_to_a_third_of_its_width():
    size = subject.swimmer_size(ITEMS["goldfish"].size, BOWL)
    body = size[0] / (1 + 0.62)                                    # the tail is 0.62 of the body (lib_fish)
    assert 0.25 <= body / subject.inner_width(BOWL) <= 1 / 3
    assert size[0] / size[2] == pytest.approx(ITEMS["goldfish"].size[0] / ITEMS["goldfish"].size[2], rel=1e-2)


def test_the_growth_is_bounded_less_for_a_shoal_and_never_for_an_asked_size():
    tank = {"shape": "box", "min": [-1.0, -0.4, 0.0], "max": [1.0, 0.4, 0.6]}
    fish = ITEMS["goldfish"].size
    assert subject.swimmer_size(fish, tank)[0] == pytest.approx(fish[0] * subject.SWIMMER_GROWTH, rel=1e-3)
    assert subject.swimmer_size(fish, BOWL, count=4)[0] < subject.swimmer_size(fish, BOWL)[0]
    assert subject.swimmer_size(fish, BOWL, asked=True) == fish
    shark = (2.0, 0.5, 0.6)
    assert subject.swimmer_size(shark, BOWL) == shark                # never shrunk here: the layout fits it


def test_the_engine_camera_table_is_the_shot_kits():
    for shot, (azimuth, _elevation, _margin) in shot_math.SHOTS.items():
        assert subject.CAMERA_AZIMUTH[shot] == azimuth, shot
    x, y = subject.toward_camera("orbit")
    assert (x, y) == pytest.approx((math.cos(math.radians(-125)), math.sin(math.radians(-125))), abs=1e-3)
    assert subject.toward_camera("orbit", view=-1) == pytest.approx((-x, -y), abs=1e-3)


def test_face_camera_marks_the_front_of_the_swim_and_the_back_of_the_turned_bowl():
    region = dict(BOWL)
    fish = {"id": "f", "relation": "in", "motion": {"kind": "swim", "region": region}}
    bowl = {"id": "b", "yaw": 90.0, "inner": dict(BOWL)}
    subject.face_camera([fish, bowl], (0.0, -1.0))
    assert region["front"] == [0.0, -1.0]
    assert bowl["inner"]["back"] == pytest.approx([1.0, 0.0], abs=1e-4)   # world +Y is the turned bowl's +X


# ---- in front of the weed -----------------------------------------------------------------------------------------

def test_the_swimmer_keeps_to_the_half_nearer_the_camera_and_still_crosses_the_view():
    region = {"shape": "sphere", "centre": [0.0, 0.0, 0.14], "radius": 0.07, "zmin": 0.09, "zmax": 0.17}
    motion = {"kind": "swim", "region": dict(region, front=[0.0, -1.0]), "speed": 0.08, "start": [0, 0, 0.14]}
    positions = track(motion, 480, 24.0).positions
    plain = track({**motion, "region": region}, 480, 24.0).positions
    half = _half(region)[1][0]
    assert sum(p[1] for p in positions) / len(positions) < -0.3 * half          # in front (towards -Y)
    assert max(p[1] for p in positions) < 0.15 * half                            # never far behind the middle
    assert sum(p[1] for p in plain) / len(plain) > -0.15 * half                  # (centred without a front)
    across = max(p[0] for p in positions) - min(p[0] for p in positions)
    assert across > 1.2 * half                                                   # it still swims across the view
    for x, y, z in positions:
        assert math.dist((x, y, z), region["centre"]) <= region["radius"] + 1e-9


@pytest.mark.parametrize("back", [(0.0, 1.0), (0.5736, 0.8192), (-1.0, 0.0)])
def test_the_weed_grows_on_the_far_side_inside_the_bowl(back):
    inner = dict(BOWL, back=list(back))
    parts = {p.name: p for p in lib_registry.build_parts("fishbowl", (0.3, 0.3, 0.26), (0.8, 0.8, 0.8), "glass", 3,
                                                         inner=inner, water=0.8)}
    verts = parts["weed"].mesh[0]
    roots = [v for v in verts if v[2] < min(z for _x, _y, z in verts) + 1e-4]
    mid = (sum(v[0] for v in roots) / len(roots), sum(v[1] for v in roots) / len(roots))
    assert mid[0] * back[0] + mid[1] * back[1] > 0.02                  # rooted behind the middle, seen from the camera
    for x, y, z in verts:                                              # inside the glass, under the water's surface
        assert math.dist((x, y, z), BOWL["centre"]) < BOWL["radius"]
        assert z < BOWL["water"]
    again = weed(random.Random(1), 0.065, 0.016, 0.15, back=back)
    assert again.mesh == weed(random.Random(1), 0.065, 0.016, 0.15, back=back).mesh


# ---- the picture: the fish is seen, the weed never hides it for long ----------------------------------------------

def test_subject_view_share_and_cover():
    cam, look = (0.0, -1.0, 0.0), (0.0, 0.0, 0.0)
    fish = framing.box_corners((0.0, 0.0, 0.0), (0.2, 0.05, 0.1))
    share, hidden = framing.subject_view(cam, look, 50.0, fish, [])
    tan_w, tan_h = framing.half_tangents(50.0)
    assert share == pytest.approx((0.2 / tan_w) * (0.1 / tan_h) / 4, rel=0.15) and hidden == 0.0
    left_half = framing.box_corners((-0.05, -0.2, 0.0), (0.1, 0.01, 0.4))       # in front, over the left half
    assert framing.subject_view(cam, look, 50.0, fish, [left_half])[1] == pytest.approx(0.5, abs=0.12)
    behind = framing.box_corners((0.0, 0.3, 0.0), (1.0, 0.01, 1.0))
    assert framing.subject_view(cam, look, 50.0, fish, [behind])[1] == 0.0


def _views(raw: dict) -> list[tuple[float, float]]:
    """(share, hidden) of the goldfish on every 8th frame of a live spec's plan, the weed as a solid box."""
    _spec, plan, _notes = _tool_path(raw)
    objects = _objects(plan)
    bowl, fish = objects["fishbowl"], objects["goldfish"]
    shot = _step(plan, "shot")
    frames, fps = plan["frame_end"], plan["fps"]
    cams, looks, lens = shot_math.plan_shot(shot["frame"], frames, shot["shot"], shot["move"], shot["lens_mm"],
                                            walls=shot.get("walls"), ceiling=shot.get("ceiling", 0.0),
                                            view=shot.get("view", 1), seconds=frames / fps, focus=shot.get("focus"))
    moved = track(fish["motion"], frames, fps, fish.get("yaw") or 0.0)
    x, y, z = bowl["location"]
    inner = dict(bowl["inner"], centre=[c - o for c, o in zip(bowl["inner"]["centre"], (x, y, z))])
    parts = lib_registry.build_parts("fishbowl", bowl["size"], bowl["color"], "glass", 1, inner=inner,
                                     water=bowl.get("water", 0.8))
    (x0, y0, z0), (x1, y1, z1) = parts_bounds([p for p in parts if p.name == "weed"])
    weed_box = framing.corners((x0 + x, y0 + y, z0 + z, x1 + x, y1 + y, z1 + z))
    return [framing.subject_view(cams[i], looks[i], lens,
                                 framing.box_corners(moved.positions[i], fish["size"], moved.yaw[i]), [weed_box])
            for i in range(0, frames, 8)]


@pytest.mark.parametrize("raw", [INKLING_LAMP, QWEN_LAMP], ids=["inkling", "qwen"])
def test_on_every_8th_frame_the_fish_is_seen_and_the_weed_hides_little_of_it(raw):
    views = _views(raw)
    assert len(views) >= 30
    assert min(share for share, _hidden in views) >= MIN_SHARE
    assert max(hidden for _share, hidden in views) <= MAX_HIDDEN


# ---- the colour of scales -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("named", [(0.62, 0.035, 0.03), (0.85, 0.22, 0.02), (0.80, 0.52, 0.12), (0.5, 0.02, 0.01)])
def test_a_goldfish_in_any_warm_colour_is_a_goldfish_orange_with_a_lighter_gold_belly(named):
    base, belly, back = scale_palette(named, "goldfish")
    hue, sat, value = hsv_of(base)
    assert GOLDFISH_HUE[0] - 0.5 <= hue <= GOLDFISH_HUE[1] + 0.5 and sat > 0.85 and 0.6 < value < 0.85
    belly_hue, belly_sat, belly_value = hsv_of(belly)
    assert belly_hue > hue and belly_sat < sat and belly_value > value            # lighter, golder, softer
    assert hsv_of(back)[2] < value


@pytest.mark.parametrize("named", [(0.05, 0.2, 0.8), (0.1, 0.5, 0.1), (0.62, 0.035, 0.03)])
def test_other_colours_on_scales_keep_their_hue_deepened(named):
    base, _belly, _back = scale_palette(named)                    # no goldfish tone: a red fish stays red
    asked, got = hsv_of(named), hsv_of(base)
    assert abs(got[0] - asked[0]) < 1.0 and got[1] == pytest.approx(asked[1], abs=0.02)
    assert got[2] == pytest.approx(asked[2] * 0.78, abs=0.02)
    silver = hsv_of(scale_palette((0.7, 0.72, 0.75), "goldfish")[0])
    assert silver[1] < 0.2                                        # a silver goldfish is not turned orange


# ---- a small hero inside an opaque container: seen over the rim ---------------------------------------------------

CERAMIC = {"setting": "room", "objects": [{"what": "table"}, {"what": "bowl", "where": "on", "of": "table"},
                                         {"what": "goldfish", "where": "in", "of": "bowl", "motion": "swim",
                                          "count": 3}]}


@pytest.mark.parametrize("distance, radius, depth, above", [(0.5, 0.064, 0.033, 0.0), (0.35, 0.064, 0.033, 0.035),
                                                            (1.2, 0.1, 0.06, 0.05), (2.0, 0.3, 0.1, 0.1)])
def test_rim_elevation_is_the_lowest_camera_that_sees_over_the_near_rim(distance, radius, depth, above):
    need = framing.rim_elevation(distance, radius, depth, above, margin=0.0)

    def sees(elevation):
        e = math.radians(elevation)
        return framing.over_rim((distance * math.cos(e), 0.0, distance * math.sin(e) - above), (0.0, 0.0, 0.0),
                                radius, depth)

    assert sees(need + 0.01) and not sees(need - 0.5)
    assert framing.rim_elevation(distance, radius, depth * 2, above) > framing.rim_elevation(distance, radius, depth,
                                                                                              above)
    assert framing.rim_elevation(distance, radius, 0.0, above) == 0.0      # nothing below the rim: no constraint


def test_over_rim_geometry():
    rim = (0.0, 0.0, 1.0)
    assert framing.over_rim((0.05, 0.0, 1.5), rim, 0.1, 0.05)                 # right above the opening
    assert not framing.over_rim((1.0, 0.0, 1.05), rim, 0.1, 0.05)             # low: only the bowl's side
    assert framing.over_rim((1.0, 0.0, 1.46), rim, 0.1, 0.05)                 # height x radius >= depth x run


def test_fish_in_an_opaque_bowl_are_seen_over_its_rim_on_every_frame_and_swim_in_its_far_half():
    _spec, plan, _notes = _tool_path(CERAMIC, "a table with a bowl and three goldfish swimming in it")
    items = _step(plan, "objects")["objects"]
    bowl = next(item for item in items if item["key"] == "bowl")
    fish = [item for item in items if item["key"] == "goldfish"]
    assert bowl["material"] != "glass" and len(fish) == 3
    shot = _step(plan, "shot")
    rim = shot["over_rim"]
    assert rim["rim"] == pytest.approx(bowl["location"][2] + bowl["size"][2], abs=1e-3) and rim["depth"] > 0
    frames, fps = plan["frame_end"], plan["fps"]
    kwargs = dict(walls=shot.get("walls"), ceiling=shot.get("ceiling", 0.0), seconds=frames / fps,
                  focus=shot.get("focus"))
    cams, _looks, _lens = shot_math.plan_shot(shot["frame"], frames, shot["shot"], shot["move"], shot["lens_mm"],
                                              rim=rim, **kwargs)
    centre = (*rim["centre"], rim["rim"])
    assert all(framing.over_rim(cam, centre, rim["radius"], rim["depth"]) for cam in cams)
    low, _looks, _lens = shot_math.plan_shot(shot["frame"], frames, shot["shot"], shot["move"], shot["lens_mm"],
                                             **kwargs)
    assert not any(framing.over_rim(cam, centre, rim["radius"], rim["depth"]) for cam in low)   # it was hidden
    toward = subject.toward_camera(shot["shot"])
    for item in fish:                                     # the far half is the one seen over the near rim
        assert item["motion"]["region"]["front"] == pytest.approx([-toward[0], -toward[1]])


def test_glass_keeps_the_low_camera_and_an_opaque_vessels_water_is_a_clear_sheet():
    _spec, plan, _notes = _tool_path(INKLING_LAMP)
    assert "over_rim" not in _step(plan, "shot")
    ceramic = {p.name: p for p in lib_registry.build_parts("bowl", (0.16, 0.16, 0.07), (0.9, 0.9, 0.9), "ceramic",
                                                           1, water=0.75)}
    glass = {p.name: p for p in lib_registry.build_parts("bowl", (0.16, 0.16, 0.07), (0.9, 0.9, 0.9), "glass", 1,
                                                         water=0.75)}
    assert ceramic["surface"].shade.get("sheet") and not glass["surface"].shade.get("sheet")
