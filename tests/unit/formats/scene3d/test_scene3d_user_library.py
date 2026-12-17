"""
The person's own 3D library in the composer (engine/formats/scene3d/assets_user.py, asset_pick.py), without Blender:
  - a downloaded realistic horse stands in for the Quaternius one: its files, its folder (the plan's "root" and
    library_dir, which the Blender sandbox may read), its real length with its own proportions, its clips by role
    (a rig's "Horse_Walk" walks), turned from glTF's forward; and the scene then has no gap;
  - the composer's other rules hold for it: a colour other than the item's keeps the builder, a material asked must
    be in its words, a thing it does not name never takes it; a name the object library does not know takes a
    downloaded model named like it;
  - without the library (or with an unreadable index) the plan is the same as before, byte for byte;
  - credits_for gives each asset's licence, author and page; add() never loses another entry.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.assets_quaternius import clip_for
from engine.formats.scene3d.assets_user import add, clip_roles, load_library
from engine.formats.scene3d.fidelity import gaps
from engine.formats.scene3d.library import ITEMS
from engine.formats.scene3d.runner import user_library
from engine.formats.scene3d.spec import parse_spec
from tests.unit.formats.scene3d.test_composer_quaternius import _install

KITS = plans.available_kits()
CLIPS = ["Horse_Idle", "Horse_Walk", "Horse_Gallop"]


def _entry(**more) -> dict:
    entry = {"type": "model", "name": "Realistic Horse", "tags": ["horse", "animal"], "item": "horse",
             "query": "horse", "source": "sketchfab", "page": "https://sketchfab.com/3d-models/x",
             "author": "Author B", "author_url": "", "licence": "CC BY 4.0",
             "licence_url": "https://creativecommons.org/licenses/by/4.0/", "attribution": True,
             "fidelity": "realistic", "files": {"glb": "sketchfab/abc/model.glb"}, "animations": CLIPS,
             "clip_roles": clip_roles(CLIPS), "approx_size_m": [0.6, 2.4, 1.6], "turn_deg": 90.0, "bytes": 10}
    entry.update(more)
    return entry


def _library(tmp_path: Path, entries: dict | None = None) -> str:
    folder = tmp_path / "library"
    for asset_id, entry in (entries or {"sketchfab_abc": _entry()}).items():
        for rel in entry["files"].values():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(b"glTF")
        add(folder, asset_id, entry)
    return str(folder)


def _plan(raw: dict, assets_dir: str = "", library_dir: str = ""):
    spec, _ = parse_spec({"seed": 3, "seconds": 4, **raw})
    return plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir, kits=KITS,
                            library_dir=library_dir)


def _objects(plan: dict) -> dict:
    step = next(s["params"] for s in plan["steps"] if s["kit"] == "objects")
    return {item["id"]: item for item in step["objects"]}


MEADOW = {"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo realistico", "motion": "walk"}]}


def test_the_downloaded_horse_is_preferred_to_the_pack(tmp_path):
    library = _library(tmp_path)
    plan, _ = _plan(MEADOW, _install(tmp_path), library)
    horse = _objects(plan)["horse_1_1"]
    asset = horse["asset"]
    assert asset["pack"] == "user" and asset["id"] == "sketchfab_abc" and asset["root"] == library
    assert asset["files"] == {"glb": "sketchfab/abc/model.glb"} and asset["turn_deg"] == 90.0
    assert asset["clip"]["name"] == "Horse_Walk"                                   # the rig's walk, by its role
    assert horse["size"][0] == pytest.approx(ITEMS["horse"].size[0])               # its real length...
    assert horse["size"][2] / horse["size"][0] == pytest.approx(1.6 / 2.4, rel=1e-3)   # ...its own proportions
    assert plan["library_dir"] == library
    path = tmp_path / "plan.json"
    path.write_text(plans.dumps(plan), encoding="utf-8")
    assert user_library(path) == [Path(library)]                                    # Blender may read it
    assert gaps(plan["summary"], "un cavallo realistico in 3d", {"sketchfab_abc": "realistic"}) == []
    assert "your library" not in " ".join(plan["summary"]["objects"])               # a known item: its own name


def test_the_rules_of_the_other_packs_hold(tmp_path):
    library = _library(tmp_path)
    white = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo bianco"}]}, "", library)[0]
    assert _objects(white)["horse_1_1"]["source"] == "procedural"                  # a colour of its own: the builder
    wooden = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo di legno"}]}, "", library)[0]
    assert _objects(wooden)["horse_1_1"]["source"] == "procedural"                 # the material is not in its words
    cow = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "mucca"}]}, "", library)[0]
    assert _objects(cow)["cow_1_1"]["source"] == "procedural"
    assert "library_dir" not in cow                                                 # no user asset: no extra folder


def test_an_unknown_name_takes_a_model_named_like_it(tmp_path):
    entry = _entry(name="Unicorn", tags=["unicorn", "fantasy"], item="", query="unicorn", attribution=False,
                   licence="CC0 1.0 Universal", files={"glb": "sketchfab/uni/model.glb"}, animations=[],
                   clip_roles={}, approx_size_m=[0.5, 2.0, 1.8])
    library = _library(tmp_path, {"sketchfab_uni": entry})
    plan, notes = _plan({"environment": {"kind": "meadow"}, "objects": [{"what": "unicorn"}]}, "", library)
    item = next(iter(_objects(plan).values()))
    assert item["asset"]["id"] == "sketchfab_uni" and "clip_roles" not in item["asset"]
    assert item["size"] == pytest.approx([2.0, 0.5, 1.8])                           # turned: its length along X
    assert any("your library's model sketchfab_uni" in note for note in notes)
    assert "your library sketchfab_uni" in plan["summary"]["objects"][0]


def test_without_a_library_the_plan_is_the_same(tmp_path):
    bare = _plan(MEADOW)[0]
    assert _plan(MEADOW, "", str(tmp_path / "none"))[0] == bare
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "index.json").write_text("{not json", encoding="utf-8")
    assert load_library(broken) is None and _plan(MEADOW, "", str(broken))[0] == bare


def test_credits_and_an_index_that_keeps_every_entry(tmp_path):
    folder = Path(_library(tmp_path))
    add(folder, "polyhaven_rock", _entry(name="Rock", item="rock", attribution=False, licence="CC0 1.0 Universal",
                                         author="Author P", files={"gltf": "polyhaven/rock/rock.gltf"}))
    library = load_library(folder)
    assert sorted(library.assets) == ["polyhaven_rock", "sketchfab_abc"]
    credits = library.credits_for(["sketchfab_abc", "quaternius_farm_animals/Horse", "polyhaven_rock",
                                   "sketchfab_abc"])
    assert [(c["id"], c["attribution"], c["licence"]) for c in credits] == [
        ("sketchfab_abc", True, "CC BY 4.0"), ("polyhaven_rock", False, "CC0 1.0 Universal")]
    assert json.loads((folder / "index.json").read_text())["source"] == "user"


def test_clip_roles_and_the_clip_they_play():
    roles = clip_roles(["Armature|Horse_Idle", "Armature|horse_trot", "Gallop_fast", "Take 001"])
    assert roles == {"idle": "Armature|Horse_Idle", "walk": "Armature|horse_trot", "run": "Gallop_fast"}
    asset = {"clips": list(roles.values()) + ["Take 001"], "clip_roles": roles}
    assert clip_for(asset, {"kind": "run", "speed": 6.0}, (2.3, 0.6, 1.7))["name"] == "Gallop_fast"
    assert clip_for(asset, None, (2.3, 0.6, 1.7))["name"] == "Armature|Horse_Idle"
