"""
The procedural fish and the bowl's weed (blender_side/kits/lib_fish.py, lib_leaves.py, pure Python):
  - every fish style is a smooth body (many rounded sections, deepest behind the head), a fan or crescent tail and
    membrane fins, two eyes; its proportions are those of its library item, so fitting it to the item's box does not
    squash it;
  - swimming is two shape keys of a travelling wave: one moved vertex per vertex, the head nearly still and the tail
    swinging most, sideways for a fish and up and down for a dolphin's or a whale's flukes;
  - the fins carry fin_u (0 at the body, 1 at the free edge) and fin_v for every vertex;
  - the bowl's weed is thin curved ribbons that sway, rooted on the gravel inside the bowl.
"""

from __future__ import annotations

import math
import random

import pytest

from engine.formats.scene3d.blender_side.kits import lib_registry
from engine.formats.scene3d.blender_side.kits.lib_fish import FISH_STYLES, body_profile, build_fish, wave_offsets
from engine.formats.scene3d.blender_side.kits.lib_leaves import weed
from engine.formats.scene3d.blender_side.kits.lib_parts import parts_bounds
from engine.formats.scene3d.library import ITEMS


def _parts(style: str) -> dict:
    return {p.name: p for p in build_fish((1.0, 0.3, 0.5), (0.85, 0.22, 0.02), FISH_STYLES[style])}


@pytest.mark.parametrize("style", sorted(FISH_STYLES))
def test_a_smooth_body_with_fins_and_eyes(style):
    parts = _parts(style)
    assert {"body", "tail", "pectoral-1", "pectoral1", "eye-1", "eye1", "pupil-1", "pupil1"} <= set(parts)
    verts, faces = parts["body"].mesh
    assert len(verts) > 400 and len(faces) > 400                   # a loft of rounded sections, not boxes
    deepest = max((body_profile(u / 20, FISH_STYLES[style])[0], u / 20) for u in range(21))
    assert 0.3 < deepest[1] < 0.8                                  # deepest in the middle, not at the ends
    assert body_profile(0.0, FISH_STYLES[style])[0] < deepest[0] / 2
    assert parts["tail"].shade["thin"] and parts["pectoral1"].anim["kind"] == "swing"
    assert parts["body"].shade.get("tone") == FISH_STYLES[style].get("tone")      # a goldfish's orange (materials)


@pytest.mark.parametrize("style", sorted(FISH_STYLES))
def test_the_proportions_are_the_items_own(style):
    item = ITEMS[style]
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(build_fish(item.size, (0.5, 0.5, 0.5), FISH_STYLES[style]))
    length = x1 - x0
    w, d, h = item.size
    assert (z1 - z0) / length == pytest.approx(h / w, rel=0.25)
    assert (y1 - y0) / length == pytest.approx(d / w, rel=0.35)


@pytest.mark.parametrize("style", sorted(FISH_STYLES))
def test_the_wave_keys_swing_the_tail_not_the_head(style):
    parts = _parts(style)
    body = parts["body"]
    verts = body.mesh[0]
    sin_key, cos_key = body.keys["wave_sin"], body.keys["wave_cos"]
    assert len(sin_key) == len(cos_key) == len(verts)
    axis = 2 if FISH_STYLES[style].get("flukes") else 1
    still = [k for k in range(3) if k != axis]
    for key in (sin_key, cos_key):
        assert all(moved[k] == pytest.approx(v[k]) for moved, v in zip(key, verts) for k in still)
    swing = [math.hypot(s[axis] - v[axis], c[axis] - v[axis]) for s, c, v in zip(sin_key, cos_key, verts)]
    head = max(sw for sw, v in zip(swing, verts) if v[0] > 0.8)
    tail = max(sw for sw, v in zip(swing, verts) if v[0] < 0.1)
    assert tail > 5 * head
    assert all(p.anim and p.anim["kind"] == "wave" for p in parts.values() if p.keys)


def test_wave_offsets_are_an_exact_travelling_wave():
    style = FISH_STYLES["goldfish"]
    points = [(1.0 - s, 0.0, 0.0) for s in (0.0, 0.25, 0.5, 0.75, 1.0)]
    sin_key, cos_key = wave_offsets(points, style, 1.0, 0.0)
    phase = 0.7                                   # A sin(ks - wt) = sin_key cos(wt) - cos_key sin(wt)
    k = 2 * math.pi * style["waves"]
    for s, a, b in zip((0.0, 0.25, 0.5, 0.75, 1.0), sin_key, cos_key):
        amp = style["wave"] * (0.03 + 0.97 * s * s)
        assert a[1] * math.cos(phase) - b[1] * math.sin(phase) == pytest.approx(amp * math.sin(k * s - phase))


@pytest.mark.parametrize("style", sorted(FISH_STYLES))
def test_the_fins_carry_their_attributes(style):
    for part in _parts(style).values():
        if part.material != "fin":
            continue
        n = len(part.mesh[0])
        assert len(part.attrs["fin_u"]) == len(part.attrs["fin_v"]) == n
        assert min(part.attrs["fin_u"]) == pytest.approx(0.0) and max(part.attrs["fin_u"]) == pytest.approx(1.0)


def test_the_goldfish_fits_its_item_and_the_registry_moves_its_keys():
    item = ITEMS["goldfish"]
    parts = lib_registry.build_parts("goldfish", item.size, (0.85, 0.22, 0.02), item.material, 3)
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    assert (x1 - x0, y1 - y0, z1 - z0) == pytest.approx(item.size, rel=1e-3)
    body = next(p for p in parts if p.name == "body")
    for key in body.keys.values():                               # the keys were fitted with the mesh
        assert max(abs(a[0] - b[0]) for a, b in zip(key, body.mesh[0])) < 1e-9


def test_the_weed_is_thin_swaying_ribbons_inside_the_bowl():
    part = weed(random.Random(4), 0.1, 0.02, 0.15)
    verts, faces = part.mesh
    assert part.material == "leaf" and part.shade.get("thin") and part.anim["kind"] == "wave"
    assert len(part.keys["wave_sin"]) == len(verts) and len(faces) >= 7 * 8
    assert all(math.hypot(x, y) < 0.1 for x, y, z in verts if z < 0.02 + 1e-4)   # rooted on the floor
    assert min(z for _x, _y, z in verts) == pytest.approx(0.02, abs=1e-6)
    assert max(z for _x, _y, z in verts) <= 0.02 + 0.15 + 1e-6
    again = weed(random.Random(4), 0.1, 0.02, 0.15)
    assert again.mesh == part.mesh                                   # deterministic for a seed
