"""
Counts and parametric variants of the 3D scene composer's object names (engine/formats/scene3d/counts.py,
variants.py, tidy.py rule 0; the Blender side's lib_variants.py, pure Python here):
  - a number before the thing, in the five languages, 1 to 30, words, digits and phrases ("una coppia di", "a dozen",
    "vingt et un"), is its count when the spec's is 1, capped by the schema; the number leaves the name and is never
    noted; a number after the thing ("con tre code") is no count;
  - the variants table: a part's colour colours that part ("pinne blu"), a phrase sets a parameter (a fantail's
    double tail, a veil tail, bulging eyes, a crest, two tones, a table's legs, spots and stripes), and only what the
    item's builder has: the engine's table and the builders agree;
  - the builders make it: twin tails inside the item's box (the engine's size factor measured), blue fins, marks with
    their density, a table with three legs; no variant leaves every builder's parts exactly as they were.
"""

from __future__ import annotations

import random

import pytest

from engine.formats.scene3d import variants
from engine.formats.scene3d.blender_side.kits import lib_variants
from engine.formats.scene3d.blender_side.kits.lib_parts import parts_bounds
from engine.formats.scene3d.blender_side.kits.lib_registry import BUILDERS, build_parts
from engine.formats.scene3d.counts import counted, is_number_word, number_at
from engine.formats.scene3d.library import ITEMS, color_rgb, normalise, resolve
from engine.formats.scene3d.spec import MAX_COUNT, parse_spec
from engine.formats.scene3d.tidy import name_count, tidy


# ---- counts

@pytest.mark.parametrize("name, count, rest", [
    ("tre pesci rossi", 3, "pesci rossi"), ("three goldfish", 3, "goldfish"), ("deux chats", 2, "chats"),
    ("dos perros", 2, "perros"), ("zwei Katzen", 2, "Katzen"), ("three spotted dogs", 3, "spotted dogs"), ("drei Vasen", 3, "Vasen"), ("una coppia di gatti", 2, "gatti"),
    ("a pair of ducks", 2, "ducks"), ("a dozen apples", 12, "apples"), ("12 sedie", 12, "sedie"),
    ("vingt et un chats", 21, "chats"), ("venticinque pesci", 25, "pesci"), ("einundzwanzig Katzen", 21, "Katzen"),
    ("veintidós peces", 22, "peces"), ("twenty-two cats", 22, "cats"), ("thirty fish", 30, "fish"),
    ("tre piccoli pesci rossi", 3, "piccoli pesci rossi"), ("une douzaine de pommes", 12, "pommes"),
    ("cinq poissons rouges", 5, "poissons rouges"), ("Drei Goldfische", 3, "Goldfische"),
])
def test_a_number_before_the_thing_is_its_count(name, count, rest):
    assert name_count(name) == (count, rest)
    assert resolve(name).notes == (), name                  # the number is never a detail "not made"


@pytest.mark.parametrize("name", ["un pesce con tre code", "goldfish", "ein paar Katzen", "un chat tres mignon",
                                  "a cat", "zorblax tre"])
def test_no_count_where_the_name_says_none(name):
    found = name_count(name)
    assert found is None or found[0] == 1


def test_number_words_and_phrases():
    assert number_at("una dozzina di mele".split(), 0) == (12, 3)
    assert number_at(["mezza", "dozzina", "di", "uova"], 0) == (6, 3)
    assert number_at(["ventotto"], 0) == (28, 1) and number_at(["vingt-neuf"], 0) == (29, 1)
    assert number_at(["dreissig"], 0) == (30, 1) and number_at(["0"], 0) is None
    assert counted("tre pesci".split(), 1) == (3, [0]) and counted("pesce con tre code".split(), 0) is None
    assert is_number_word("dozzina") and is_number_word("17") and not is_number_word("pesce")


def _spec(objects: list[dict]):
    return parse_spec({"setting": "room", "objects": objects})[0]


def test_the_count_rule_of_tidy():
    spec, notes = tidy(_spec([{"what": "bowl"}, {"what": "tre pesci rossi", "where": "in", "of": "bowl"},
                              {"what": "plant", "where": "next_to", "of": "tre pesci rossi"}]))
    fish = spec.objects[1]
    assert (fish.name, fish.count) == ("pesci rossi", 3) and spec.objects[2].of == "pesci rossi"
    assert notes == ["'tre pesci rossi': 3 of them, as the name says"]
    assert tidy(spec) == (spec, [])                          # idempotent
    kept, _ = tidy(_spec([{"what": "tre gatti", "count": 2}]))
    assert (kept.objects[0].name, kept.objects[0].count) == ("gatti", 2)      # the model's own count stays
    capped, notes = tidy(_spec([{"what": "30 sedie"}]))
    assert capped.objects[0].count == MAX_COUNT and "at most" in notes[0]
    held, _ = tidy(_spec([{"what": "bowl containing three goldfish"}]))
    assert [(o.name, o.count) for o in held.objects] == [("bowl", 1), ("goldfish", 3)]


# ---- the variants table

@pytest.mark.parametrize("name, key, params", [
    ("pesce rosso con la coda doppia", "goldfish", {"tail": "double"}),
    ("fantail goldfish", "goldfish", {"tail": "double"}),
    ("poisson rouge a double queue", "goldfish", {"tail": "double"}),
    ("Goldfisch mit Schleierschwanz", "goldfish", {"tail": "veil"}),
    ("pez dorado con ojos saltones", "goldfish", {"eyes": "bulging"}),
    ("uccello con la cresta", "bird", {"crest": True}),
    ("macchina bicolore", "car", {"two_tone": True}),
    ("tavolo a tre gambe", "table", {"legs": 3}),
    ("vaso a pois", "vase", {"pattern": "spots"}),
    ("gatto tigrato", "cat", {"pattern": "stripes"}),
    ("chien avec des taches noires", "dog", {"pattern": "spots", "pattern_color": "black"}),
    ("ciotola con il bordo dorato", "bowl", {"colors": {"rim": "gold"}}),
    ("pesce rosso con la pancia dorata", "goldfish", {"colors": {"belly": "gold"}}),
    ("macchina rossa con le ruote nere", "car", {"colors": {"wheels": "black"}}),
    ("blue fins white tail goldfish", "goldfish", {"colors": {"fins": "blue", "tail": "white"}}),
])
def test_what_a_name_asks_becomes_the_builders_parameters(name, key, params):
    found = resolve(name)
    assert found.key == key and found.notes == (), (name, found.notes)
    expected = {k: color_rgb(v) if k == "pattern_color" else v for k, v in params.items()}
    if "colors" in params:
        expected["colors"] = {part: list(color_rgb(c)) for part, c in params["colors"].items()}
    got = dict(found.variant)
    if "pattern_color" in got:
        got["pattern_color"] = tuple(got["pattern_color"])
    assert got == expected


def test_the_whole_keeps_its_colour_and_what_the_builder_lacks_is_noted():
    assert resolve("pesce rosso con le pinne blu").color == resolve("goldfish").color
    assert resolve("anatra con le ali blu").notes == ("part colours are not supported yet: 'ali blu'",)
    assert resolve("tavolo con il sedile blu").notes == ("part colours are not supported yet: 'sedile blu'",)
    assert "not made" in resolve("gatto con tre code").notes[0]


def test_size_factors_make_room_for_a_veil_and_twin_tails():
    assert resolve("goldfish with a veil tail").size[0] > ITEMS["goldfish"].size[0] * 1.1
    assert resolve("fantail goldfish").size[1] > ITEMS["goldfish"].size[1] * 1.4
    assert variants.size_factor({}) == (1.0, 1.0, 1.0)


# ---- the builders

SAMPLE = (0.5, 0.3, 0.2)


def _parts(key: str, variant=None, size=None):
    return build_parts(key, size or ITEMS[key].size, SAMPLE, ITEMS[key].material, 3, variant=variant)


@pytest.mark.parametrize("key", sorted(BUILDERS))
def test_no_variant_leaves_every_builder_as_it_was(key):
    plain = BUILDERS[key](ITEMS.get(key, ITEMS["primitive"]).size, SAMPLE, "plastic", random.Random(1))
    again = BUILDERS[key](ITEMS.get(key, ITEMS["primitive"]).size, SAMPLE, "plastic", random.Random(1))
    assert lib_variants.apply(key, again, None, (1, 1, 1), SAMPLE) is again
    assert [(p.name, p.mesh, p.color, p.shade) for p in again] == [(p.name, p.mesh, p.color, p.shade) for p in plain]


def test_the_engine_table_and_the_builders_agree():
    marks = {"belly", "rim", "spots", "stripes", "crest"}
    for key, family in variants.FAMILY_OF.items():
        if key not in BUILDERS:
            continue                                         # gull: drawn as the bird
        assert lib_variants.family(key) == family, key
        parts = BUILDERS[key](ITEMS[key].size, SAMPLE, ITEMS[key].material, random.Random(1))
        for part, (_words, families) in variants.PARTS.items():
            if family not in families or part in variants.LACKS.get(key, ()) or part in marks or \
                    (family == "vehicle" and part == "roof"):
                continue
            prefixes = lib_variants.PART_NAMES[family][part]
            assert any(lib_variants._named(p, prefixes) for p in parts), (key, part)


def _extent(parts):
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    return x1 - x0, y1 - y0, z1 - z0


@pytest.mark.parametrize("params", [{"tail": "double"}, {"tail": "veil"}, {"crest": True}])
def test_the_size_factor_is_the_builders_measure(params):
    key = "bird" if "crest" in params else "goldfish"
    rng = random.Random(1)
    plain = _extent(BUILDERS[key](ITEMS[key].size, SAMPLE, "fur", rng))
    made = _extent(lib_variants.apply(key, BUILDERS[key](ITEMS[key].size, SAMPLE, "fur", rng), params,
                                      ITEMS[key].size, SAMPLE))
    for axis, factor in enumerate(variants.size_factor(params)):
        assert made[axis] / plain[axis] == pytest.approx(factor, rel=0.04), (params, axis)


def test_a_fantail_with_blue_fins_and_spots():
    blue = list(color_rgb("blue"))
    parts = _parts("goldfish", {"tail": "double", "colors": {"fins": blue}, "pattern": "spots"},
                   resolve("fantail goldfish").size)
    names = {p.name: p for p in parts}
    assert "tail" not in names and {"tail-1", "tail1"} <= set(names)
    for name in ("tail-1", "tail1", "dorsal", "anal", "pectoral1", "pelvic-1"):
        assert list(names[name].color) == blue, name
    assert names["body"].color == SAMPLE and list(names["eye1"].color) != blue
    assert len(names["tail1"].keys["wave_sin"]) == len(names["tail1"].mesh[0])     # the twin tails swim too
    kind, rgb, density, axis, cut, dims = names["body"].shade["marks"][0]
    assert kind == "spots" and density > 0 and len(dims) == 3 and rgb == list(lib_variants.contrast(SAMPLE))
    (x0, y0, z0), (x1, y1, z1) = parts_bounds(parts)
    size = resolve("fantail goldfish").size
    assert (x1 - x0, y1 - y0, z1 - z0) == pytest.approx(size, abs=1e-6)


def test_bulging_eyes_and_a_veil_tail():
    plain = {p.name: p for p in _parts("goldfish")}
    made = {p.name: p for p in _parts("goldfish", {"eyes": "bulging", "tail": "veil"}, resolve("veiltail goldfish").size)}
    assert _extent([made["eye1"]])[1] > 1.4 * _extent([plain["eye1"]])[1]
    assert _extent([made["tail"]])[0] > _extent([plain["tail"]])[0]


@pytest.mark.parametrize("legs", [1, 2, 3, 4, 6])
def test_a_table_with_this_many_legs(legs):
    for key in ("table", "table_round"):
        parts = _parts(key, {"legs": legs, "colors": {"legs": [0.01, 0.01, 0.01]}})
        frame = next(p for p in parts if p.name in ("frame", "stem"))
        assert frame.color == (0.01, 0.01, 0.01)
        assert _extent(parts) == pytest.approx(ITEMS[key].size, abs=1e-6)
        feet = {(round(v[0], 3), round(v[1], 3)) for v in frame.mesh[0] if v[2] < 1e-6}
        assert feet, (key, legs)


def test_marks_and_part_colours_of_the_other_families():
    car = {p.name: p for p in _parts("car", {"two_tone": True})}
    assert car["roof"].color != car["body"].color
    bus = {p.name: p for p in _parts("bus", {"two_tone": True})}
    assert bus["body"].shade["marks"][0][0] == "above"
    vase = _parts("vase", {"pattern": "stripes", "pattern_color": [0.04, 0.14, 0.62], "colors": {"rim": [1, 1, 0]}})
    body = next(p for p in vase if p.name == "body")
    assert [m[0] for m in body.shade["marks"]] == ["above", "stripes"] and body.shade["marks"][1][3] == 2
    bowl = next(p for p in _parts("bowl", {"pattern": "spots"}) if p.name == "body")
    assert bowl.shade["marks"][0][0] == "dots"
    bird = {p.name: p for p in _parts("bird", {"crest": True, "colors": {"crest": [0.6, 0.0, 0.0]}})}
    assert bird["crest"].color == (0.6, 0.0, 0.0)
    cat = {p.name: p for p in _parts("cat", {"pattern": "stripes", "colors": {"tail": [0.8, 0.8, 0.8]}})}
    assert cat["tail"].color == (0.8, 0.8, 0.8) and cat["body"].shade["marks"][0][0] == "stripes"
    assert all(normalise(w) == w for w in ("pinne", "blu"))
