"""
Objects without a name (engine/formats/scene3d/nameless.py). Live 2026-12-17, qwen3.5:4b, the owner's horse request:
two calls refused "objects[0].what: say what the object is" because the model put the horse's motion and its name in
two entries, or a place in `of`. Now the meaning is recovered (merge, a place to the landscape, the name in `of`, the
request's own thing), never a refusal when it can be; the two live specs, then general cases in five languages.
"""

from __future__ import annotations

import pytest

from engine.formats.scene3d.completion import complete
from engine.formats.scene3d.nameless import name_objects
from engine.formats.scene3d.spec import SpecError, parse_spec
from engine.formats.scene3d.storyline import complete_story
from engine.formats.scene3d.tidy import tidy
from engine.tools.media.scene3d_schemas import choice_words, to_spec

HORSE = ("voglio che mi crei un video 3d di 20 secondi renderizzato dove si vede un cavallo ch ecorre in un bosco tra "
         "gli alberi e arriva ad un lago bellissimo tra le montagne e li si ferma a pascolare")
LIVE_FIRST = {"seconds": 20, "setting": "forest", "light": "sunset", "objects": [
    {"count": 1, "motion": "run", "of": "albero verde"}, {"count": 1, "motion": "path", "of": "lago blu"},
    {"count": 50, "motion": "none", "what": "albero verde"},
    {"count": 20, "motion": "none", "of": "lago blu", "where": "behind"}],
    "people": [], "shot": "tracking", "move": "follow", "quality": "high"}
LIVE_SECOND = {"seconds": 20, "setting": "forest", "light": "sunset", "objects": [
    {"count": 1, "motion": "run", "of": "bosco verde"}, {"count": 1, "motion": "path", "of": "lago blu"},
    {"what": "horse"}, {"where": "behind"}],
    "people": [], "shot": "tracking", "move": "follow", "quality": "high"}


def _scene(arguments: dict, request: str):
    data, notes = name_objects(to_spec(choice_words(arguments)), request)
    spec, parsed = parse_spec(data, 60.0, "standard")
    spec, _ = tidy(spec)
    spec, _ = complete(spec, request)
    spec, _ = complete_story(spec, request, 60.0)
    return spec, notes + parsed


def _things(spec) -> dict:
    from engine.formats.scene3d.library import match_item

    return {match_item(obj.name)[0]: obj for obj in spec.objects}


def test_the_first_live_spec_is_a_horse_among_trees_by_a_lake():
    spec, notes = _scene(LIVE_FIRST, HORSE)
    things = _things(spec)
    assert set(things) == {"horse", "tree"}
    assert things["horse"].name == "cavallo" and things["horse"].motion != "none"      # it moves, then grazes
    assert "graze" in [action for action, _place in things["horse"].sequence]
    assert spec.environment.kind == "forest" and "lake" in spec.environment.features
    assert "objects[0] had no name: the request's 'cavallo' does the run" in notes
    assert any("'lago blu' is a place, not a thing" in note for note in notes)
    assert spec.seconds == 20


def test_the_second_live_spec_merges_the_horse_with_its_run():
    spec, notes = _scene(LIVE_SECOND, HORSE)
    things = _things(spec)
    assert things["horse"].name == "horse" and things["horse"].count == 1
    assert "graze" in [action for action, _place in things["horse"].sequence]
    assert "lake" in spec.environment.features
    assert any("one thing, the horse (run)" in note for note in notes)
    assert sum(1 for obj in spec.objects if obj.name == "horse") == 1


def test_a_spec_with_every_object_named_is_unchanged():
    data = to_spec({"setting": "room", "objects": [{"what": "pesce rosso", "where": "in", "of": "acquario"},
                                                   {"what": "acquario", "motion": "none"}]})
    assert name_objects(data, "un pesce rosso in un acquario") == (data, [])


@pytest.mark.parametrize("arguments,request_text,key,motion", [
    ({"setting": "meadow", "objects": [{"motion": "run", "of": "meadow"}, {"what": "dog"}]},
     "a dog running in a meadow", "dog", "run"),
    ({"setting": "forest", "objects": [{"motion": "walk", "of": "forêt"}]},
     "un chien qui marche dans la forêt", "dog", "walk"),
    ({"setting": "lake", "objects": [{"motion": "run"}, {"what": "caballo"}]},
     "un caballo que corre junto a un lago", "horse", "run"),
    ({"setting": "forest", "objects": [{"motion": "run", "of": "Wald"}, {"what": "Pferd"}]},
     "ein Pferd läuft durch den Wald zum See", "horse", "run"),
    ({"setting": "meadow", "objects": [{"what": "albero"}, {"motion": "walk", "of": "albero", "where": "next_to"}]},
     "una mucca che cammina vicino a un albero", "cow", "walk"),
])
def test_the_subject_of_a_motion_is_recovered_in_five_languages(arguments, request_text, key, motion):
    spec, notes = _scene(arguments, request_text)
    things = _things(spec)
    assert key in things and notes
    moved = things[key]
    assert moved.motion == motion or motion in [action for action, _place in moved.sequence]


def test_a_thing_in_of_that_no_entry_is_becomes_the_name():
    data, notes = name_objects(to_spec({"setting": "room", "objects": [{"of": "vaso rosso"}, {"what": "tavolo"}]}))
    assert [entry.get("what") for entry in data["objects"]] == ["vaso rosso", "tavolo"]
    assert notes == ["objects[0] had no name: 'vaso rosso', written in `of`, is the thing itself"]


def test_a_relation_target_the_scene_has_is_never_taken_as_the_name():
    data, notes = name_objects(to_spec({"setting": "room", "objects": [
        {"what": "tavolo"}, {"where": "next_to", "of": "tavolo", "count": 2}]}))
    assert [entry.get("what") for entry in data["objects"]] == ["tavolo"]
    assert notes == ["objects[1] named nothing the scene or the request has: left out"]


def test_a_thing_that_cannot_do_the_motion_is_never_merged_with_it():
    data, notes = name_objects(to_spec({"setting": "forest", "objects": [{"motion": "run"}, {"what": "albero"}]}))
    assert data["objects"] == [{"what": "albero"}]
    assert "left out" in notes[-1]


def test_a_place_in_a_room_is_no_feature_and_the_place_alone_is_left_out():
    data, notes = name_objects(to_spec({"setting": "room", "objects": [{"what": "sedia"}, {"of": "lago"}]}))
    assert data["objects"] == [{"what": "sedia"}] and "features" not in data["environment"]
    assert notes == ["objects[1]: lake is a place, not a thing: left out of the objects"]


def test_nothing_recoverable_is_still_refused():
    data, notes = name_objects(to_spec({"setting": "room", "objects": [{"where": "behind"}]}), "una stanza")
    assert notes == []
    with pytest.raises(SpecError, match="say what the object is"):
        parse_spec(data)


@pytest.mark.parametrize("objects", [
    [{"motion": "run"}, {"what": "horse"}, {"what": "cow"}],
    [{"what": "horse"}, {"motion": "run", "of": "lake"}, {"of": "tree"}, {}],
    [{"motion": "swim", "of": "acquario"}, {"what": "pesce rosso"}, {"what": "acquario"}],
    [{"motion": "fly"}, {"motion": "run"}, {"what": "uccello"}, {"what": "cane"}],
])
def test_fuzz_never_refused_and_idempotent(objects):
    data, _ = name_objects(to_spec({"setting": "meadow", "objects": objects}), "un cane e un uccello")
    parse_spec(data)                                                    # no SpecError
    assert name_objects(data, "un cane e un uccello") == (data, [])
    assert all(entry.get("what") for entry in data["objects"])
