"""
What the 3D scene could not give as asked (engine/formats/scene3d/fidelity.py), without Blender:
  - a "realistic horse" drawn with the low-poly Quaternius horse is a gap (stylized, search "horse", animated when it
    moves); the same scene with no word for realism has none;
  - realism said of one thing is that thing's ("un cavallo realistico vicino a un albero": the horse only), said of the
    scene or of nothing in particular it is the whole scene's, in the five languages; "real-time" is no realism;
  - a name the object library does not know (a simple shape) is always a gap; a procedural builder asked realistic is
    one; a realistic model from the person's library is none;
  - the lines for the model offer a search and never run one; nothing here touches the network.
"""

from __future__ import annotations

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.fidelity import gap_lines, gaps, level_of, realism, wants_realism
from engine.formats.scene3d.spec import parse_spec
from tests.unit.formats.scene3d.test_composer_quaternius import _install

KITS = plans.available_kits()


def _summary(raw: dict, assets_dir: str = "", library_dir: str = "") -> dict:
    spec, _ = parse_spec({"seed": 3, "seconds": 4, **raw})
    plan, _ = plans.build_plan(spec, engine="eevee", device="GPU", assets_dir=assets_dir, kits=KITS,
                               library_dir=library_dir)
    return plan["summary"]


HORSE = {"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo", "motion": "run"}, {"what": "albero"}]}


def test_a_realistic_horse_from_the_low_poly_pack_is_a_gap(tmp_path):
    summary = _summary(HORSE, _install(tmp_path))
    source = next(s for s in summary["sources"] if s["key"] == "horse")
    assert source["asset"] == {"pack": "quaternius", "id": "quaternius_farm_animals/Horse"}
    found = gaps(summary, "fammi un video 3d di un cavallo realistico che corre su un prato con un albero")
    assert len(found) == 1
    gap = found[0]
    assert gap["reason"] == "stylized" and gap["query"] == "horse" and gap["animated"] is True
    assert gap["fidelity"] == "stylized" and "Quaternius" in gap["made_from"] and gap["item"] == "horse"
    lines = gap_lines(found)
    assert "OFFER" in lines[-1] and "find_3d_asset" in lines[-1] and "Do not search or download" in lines[-1]
    assert "'horse', animated" in lines[0]


def test_no_word_for_realism_no_gap(tmp_path):
    summary = _summary(HORSE, _install(tmp_path))
    assert gaps(summary, "fammi un video 3d di un cavallo che corre su un prato") == []
    assert gap_lines([]) == []


def test_the_whole_scene_asked_realistic_flags_every_stylized_thing(tmp_path):
    summary = _summary(HORSE, _install(tmp_path))
    found = gaps(summary, "a realistic 3D video: a horse running in a meadow by a tree")
    assert {gap["query"] for gap in found} == {"horse", "tree"}          # the tree: the procedural builder


@pytest.mark.parametrize("request_text, expected", [
    ("fammi un video 3d di un cavallo realistico che corre vicino a un albero", [True, False]),
    ("a realistic horse next to a tree, 3D animation", [True, False]),
    ("un video 3d realistico: un cavallo su un prato con un albero", [True, True]),
    ("un cheval réaliste et un arbre en 3D", [True, False]),
    ("un caballo realista y un árbol, animación 3d", [True, False]),
    ("ein 3D Video mit einem realistischen Pferd und einem Baum", [True, False]),
    ("photorealistic 3d scene with a horse and a tree", [True, True]),
    ("animazione 3d di un cavallo e un albero", [False, False]),
    ("a real-time 3d render of a horse and a tree", [False, False]),
])
def test_realism_belongs_to_its_thing_or_to_the_scene(request_text, expected):
    assert realism(["horse", "tree"], ["horse", "tree"], request_text) == expected


def test_the_name_itself_can_ask_and_the_words_are_five_languages():
    assert realism(["realistic horse", "tree"], ["horse", "tree"], "video 3d") == [True, False]
    for word in ("realistico", "realistic", "réaliste", "realista", "realistisch", "fotorealistico", "lifelike"):
        assert wants_realism(f"un cavallo {word}"), word
    assert not wants_realism("render in real time") and not wants_realism("un cavallo marrone")


def test_an_unknown_thing_is_always_a_gap_and_a_realistic_library_model_never():
    summary = {"sources": [{"name": "zorblax", "key": "primitive", "motion": "none", "asset": None},
                           {"name": "realistic horse", "key": "horse", "motion": "walk",
                            "asset": {"pack": "user", "id": "sketchfab_abc"}},
                           {"name": "tavolo", "key": "table", "motion": "none", "asset": None}]}
    found = gaps(summary, "una scena 3d", {"sketchfab_abc": "realistic"})
    assert [(g["reason"], g["query"]) for g in found] == [("missing", "zorblax")]
    assert "simple shape" in found[0]["made_from"]
    found = gaps(summary, "una scena 3d realistica", {"sketchfab_abc": "realistic"})
    assert [(g["reason"], g["query"]) for g in found] == [("missing", "zorblax"), ("stylized", "table")]


def test_fidelity_is_data_per_source():
    assert level_of(None, "primitive") == "placeholder" and level_of(None, "horse") == "stylized"
    assert level_of({"pack": "polyhaven", "id": "x"}, "table") == "realistic"
    assert level_of({"pack": "quaternius", "id": "x"}, "horse") == "stylized"
    assert level_of({"pack": "user", "id": "x"}, "horse", "realistic") == "realistic"
