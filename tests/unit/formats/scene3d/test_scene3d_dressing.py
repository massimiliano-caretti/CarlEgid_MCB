"""
A room dressed so it reads as the room it is (engine/formats/scene3d/dressing.py), through the composer's plan:
  - the table: every role has a place, a Poly Haven model list or a library item, and a "beside" names a role before
    it; the request's words pick the room kind in five languages;
  - a living room gets a rug, a sofa, a lamp, chairs, a picture...: inside the walls, never on the person's objects
    (the rug lies under them), never in the camera's half of the room, never across a window, none on another;
  - deterministic for a seed; an "empty" room and outdoor scenes are not dressed; what the person asked for
    (their own sofa) is not added twice; nothing but furniture and decor is ever added;
  - with the Poly Haven index the pieces are its models, the walls its paint and the curtains its fabric.
"""

from __future__ import annotations

import json

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.dressing import ROOMS, STYLES, room_kind
from engine.formats.scene3d.layout import overlaps
from engine.formats.scene3d.library import ITEMS, family
from engine.formats.scene3d.spec import parse_spec

KITS = plans.available_kits()
GOLDFISH = {"seconds": 2, "environment": {"kind": "room"}, "objects": [
    {"what": "goldfish", "where": "in", "of": "fishbowl", "motion": "swim"},
    {"what": "fishbowl", "where": "on", "of": "round table"}, {"what": "round table"}]}
FURNITURE = {"rug", "sofa", "lamp_floor", "armchair", "shelf", "plant", "painting", "bed", "cabinet", "chair",
             "table", "clock", "primitive"}


def _plan(raw: dict, assets_dir: str = "", room: str = "", seed: int | None = None):
    spec, _ = parse_spec({**raw, **({"seed": seed} if seed is not None else {})})
    return plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir, kits=KITS, room=room)


def _step(plan: dict, kit: str) -> dict:
    return next(step["params"] for step in plan["steps"] if step["kit"] == kit)


def _box(item: dict) -> tuple:
    (x, y, z), (w, d, h) = item["location"], item["size"]
    if abs(item.get("yaw") or 0.0) % 180 == 90:
        w, d = d, w
    return (x - w / 2, y - d / 2, z, x + w / 2, y + d / 2, z + h)


def test_the_table_of_rooms():
    for kind, roles in ROOMS.items():
        seen = set()
        for role in roles:
            for place in role.place.split("|"):
                assert place in ("back", "side", "corner", "floor", "hang") or place.startswith("beside:"), role
                if place.startswith("beside:"):
                    assert place.split(":", 1)[1] in seen, role            # beside a piece placed before it
            assert role.models or role.item, role
            assert not role.item or role.item in ITEMS
            seen.add(role.name)
    assert all(style["walls"] and style["curtains"] and style["rug"] for style in STYLES)


@pytest.mark.parametrize("request_text, kind", [
    ("un pesce rosso in una boccia nel salotto", "living_room"), ("a cat on the bed in the bedroom", "bedroom"),
    ("una tazza sul tavolo della cucina", "kitchen"), ("ein Hund im Wohnzimmer", "living_room"),
    ("une lampe dans le bureau", "office"), ("una stanza vuota con un cubo", "empty"),
    ("un pesce rosso in una boccia su un tavolo", ""), ("", "")])
def test_the_room_kind_from_the_request(request_text, kind):
    assert room_kind(request_text) == kind


@pytest.mark.parametrize("seed", [0, 1, 7])
def test_a_living_room_is_dressed_round_the_persons_objects(seed):
    plan, notes = _plan(GOLDFISH, seed=seed)
    objects = _step(plan, "objects")["objects"]
    mine = [o for o in objects if not o.get("decor")]
    decor = [o for o in objects if o.get("decor")]
    assert {o["key"] for o in decor} >= {"rug", "sofa"} and set(o["key"] for o in decor) <= FURNITURE
    assert any(n.startswith("room dressed as a living room: rug, sofa") for n in notes)
    x0, y0, x1, y1 = _step(plan, "setting")["stage"]["walls"]
    middle = (y0 + y1) / 2 - 0.15 * (y1 - y0)
    standing = [o for o in decor if o["key"] != "rug"]
    for piece in standing:
        box = _box(piece)
        assert x0 - 1e-6 <= box[0] and box[3] <= x1 + 1e-6 and box[4] <= y1 + 1e-6
        assert box[1] >= middle - 1e-6                                     # the camera's half stays clear
        assert all(not overlaps(box, _box(o)) for o in mine)
        assert all(not overlaps(box, _box(o)) for o in standing if o is not piece)
    assert all(o["id"].startswith("decor_") and o["support"] == "" for o in decor)
    again, _ = _plan(GOLDFISH, seed=seed)
    assert again == plan                                                   # deterministic for a seed


def test_the_seed_picks_the_style_and_the_dressing_stays_off_the_windows():
    a, _ = _plan(GOLDFISH, seed=0)
    b, _ = _plan(GOLDFISH, seed=1)
    assert _step(a, "setting")["curtains"]["color"] != _step(b, "setting")["curtains"]["color"]
    for plan in (a, b):
        windows = _step(plan, "setting").get("windows", [])
        for piece in (o for o in _step(plan, "objects")["objects"] if o.get("decor") and o["key"] != "rug"):
            box = _box(piece)
            for window in windows:
                cx, cy, cz = window["centre"]
                w, h = window["size"]
                if box[5] <= cz - h / 2 + 0.02:
                    continue
                if window["wall"] == "back":
                    assert box[4] < y1_of(plan) - 0.7 or box[0] >= cx + w / 2 or box[3] <= cx - w / 2


def y1_of(plan: dict) -> float:
    return _step(plan, "setting")["stage"]["walls"][3]


def test_what_is_not_dressed():
    empty, notes = _plan(GOLDFISH, room="empty")
    assert not any(o.get("decor") for o in _step(empty, "objects")["objects"])
    assert not any(n.startswith("room dressed") for n in notes)
    beach, _ = _plan({"seconds": 2, "environment": {"kind": "beach"}, "objects": [{"what": "ball"}]})
    assert not any(o.get("decor") for step in beach["steps"] if step["kit"] == "objects"
                   for o in step["params"]["objects"])
    own_sofa, _ = _plan({"seconds": 2, "environment": {"kind": "room"}, "objects": [
        {"what": "cat", "where": "on", "of": "sofa"}, {"what": "sofa"}]})
    decor = [o for o in _step(own_sofa, "objects")["objects"] if o.get("decor")]
    assert decor and not any(family(o["key"]) in ("sofa", "bed") for o in decor)   # the person's sofa is the sofa


def test_a_bedroom_and_a_kitchen_get_their_own_furniture():
    for kind in ("bedroom", "kitchen", "office"):
        plan, notes = _plan(GOLDFISH, room=kind)
        keys = {o["key"] for o in _step(plan, "objects")["objects"] if o.get("decor")}
        assert keys and keys <= {role.item for role in ROOMS[kind]}         # only this room's pieces (a bed that
        assert any(n.startswith(f"room dressed as a {kind}") for n in notes)    # does not fit is left out)


def test_with_poly_haven_the_pieces_are_its_models(tmp_path):
    root = tmp_path / "polyhaven"
    root.mkdir()

    def model(dims):
        return {"type": "model", "files": {"gltf": "models/x/x.gltf"}, "dimensions_m": dims}

    def texture():
        return {"type": "texture", "files": {"diffuse": "t/d.jpg", "normal": "t/n.jpg", "rough": "t/r.jpg"}}

    assets = {"Sofa_01": model([1.9, 0.8, 0.75]), "sofa_02": model([1.8, 0.82, 0.71]),
              "potted_plant_01": model([0.4, 0.4, 0.9]), "fancy_picture_frame_02": model([0.66, 0.09, 0.77]),
              **{name: texture() for style in STYLES for name in style["walls"] + style["curtains"] + style["rug"]}}
    (root / "index.json").write_text(json.dumps({"licence": "CC0 1.0 Universal", "assets": assets}),
                                     encoding="utf-8")
    plan, _ = _plan(GOLDFISH, assets_dir=str(tmp_path), seed=0)
    decor = {o["key"]: o for o in _step(plan, "objects")["objects"] if o.get("decor")}
    assert decor["sofa"]["source"] == "asset" and decor["sofa"]["asset"]["id"] in ("Sofa_01", "sofa_02")
    assert decor["sofa"]["size"] == decor["sofa"]["asset"]["dims"]
    assert decor["rug"]["texture"]["id"] in STYLES[0]["rug"]
    setting = _step(plan, "setting")
    assert setting["textures"]["wall"]["id"] in STYLES[0]["walls"]
    assert setting["curtains"]["texture"]["id"] in STYLES[0]["curtains"]
