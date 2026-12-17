"""
The physical guarantees of a composed 3D scene (engine/formats/scene3d/capabilities.py and validator.py), checked
here frame by frame with the Blender side's own motion maths (blender_side/kits/compose_motion.track), independently
of the validator's envelopes:
  - the capabilities table covers every library item, and every rule reads it;
  - the library x motion sweep: every item that cannot fly, placed with every motion of the spec, ends grounded and
    still unless the motion is one it can do, in a room and on a table;
  - a seeded fuzz of a few thousand random specs (random items, relations, motions, counts, nonsense names,
    compound names "X containing Y", containment written backwards "X around Y", names repeated or translated in
    brackets): after the repairs every plan keeps every invariant on every frame, or the scene is refused
    (InvalidScene) and never rendered;
  - a seeded fuzz of counted names with variants in the five languages ("tre pesci rossi con la coda doppia",
    "three spotted dogs", "zwei Katzen mit weissem Schwanz"): every invariant holds, the count is the name's, the
    variant reaches the plan and no supported variant is noted as not made;
  - a seeded fuzz of specs in the five languages naming a thing, its support and the thing again as "X on / under /
    next to / in Y", materials on both (the qwen3.5:4b slip of 2026-12-17): one of each, the thing in its place, each
    made of its own material, no false note; relation phrases inside random names in the 2500-spec fuzz too;
  - a seeded fuzz of request sentences in Italian and English stating "A in B on C" while the spec leaves the three
    unrelated, half related, related to nothing or backwards: the request's relations are applied, every invariant
    holds, and an object's own names are never noted as not made;
  - the qwen3.5:4b spec of 2026-12-17 (the glass bowl flew round the room): the bowl rests on its table, still;
  - the validator stays fast (well under 50 ms for a normal scene).
"""

from __future__ import annotations

import math
import random
import time

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.completion import complete
from engine.formats.scene3d.blender_side.kits import compose_motion
from engine.formats.scene3d.capabilities import CLASSES, ITEM_CLASS, can_do, capability
from engine.formats.scene3d.layout_geometry import box_of, overlaps
from engine.formats.scene3d.library import ITEMS, canonical, family, match_item, resolve
from engine.formats.scene3d.spec import ACTIONS, MOTIONS, RELATIONS, parse_spec
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.validator import InvalidScene
from engine.tools.media.scene3d_schemas import to_spec

EPS = 0.012
LEAVES = ("swim", "fly", "bob", "fall", "drift")
QWEN = {"setting": "room", "light": "morning", "objects": [
    {"count": 1, "motion": "swim", "of": "round table", "where": "in",
     "what": "spherical glass aquarium with water, containing one goldfish"}],
    "move": "pan", "shot": "wide", "quality": "standard"}


def _plan(raw: dict) -> dict:
    spec, _ = parse_spec(to_spec(raw))
    spec, _ = tidy(spec)
    return plans.build_plan(spec, engine="eevee", device="GPU")[0]


def _step(plan: dict, kit: str) -> dict | None:
    return next((step["params"] for step in plan["steps"] if step["kit"] == kit), None)


def _top(item: dict) -> float:
    return item["location"][2] + ITEMS[item["key"]].top * item["size"][2]


def _inside(region: dict, point, half: float = 0.0) -> bool:
    x, y, z = point
    if region["shape"] == "box":
        return all(region["min"][i] - EPS <= v <= region["max"][i] + EPS for i, v in enumerate((x, y, z)))
    cx, cy = region["centre"][0], region["centre"][1]
    if region["shape"] == "sphere":
        inside = math.dist((x, y, z), region["centre"]) + half <= region["radius"] + EPS
    else:
        inside = math.hypot(x - cx, y - cy) + half <= region["radius"] + EPS
    return inside and region["zmin"] - EPS <= z <= region["zmax"] + EPS


def broken(plan: dict) -> list[str]:
    """Every invariant the plan breaks on some frame (empty: the scene is sound)."""
    objects = _step(plan, "objects")
    if objects is None:
        return []
    stage = objects["stage"]
    frames = plan["frame_end"]
    items = {o["id"]: o for o in objects["objects"]}
    out = []
    for item in items.values():
        key, (w, d, h) = item["key"], item["size"]
        cap = capability(key)
        motion = item.get("motion")
        kind = motion["kind"] if motion else ""
        if kind and kind != "idle" and not cap.can(kind):
            out.append(f"{item['id']}: {kind} not in its class")
        if cap.container and kind not in ("", "idle"):
            out.append(f"{item['id']}: a container moves")
        positions = compose_motion.track(motion, frames, plan["fps"]).positions if motion else \
            [(item["location"][0], item["location"][1], item["location"][2] + h / 2)]
        support = items.get(item["support"])
        if kind == "swim":
            if item["relation"] == "in" and support is not None and support.get("inner"):
                region = dict(support["inner"])
                water = region.get("water")
                if water is None or any(z + h / 2 > water + EPS for _x, _y, z in positions):
                    out.append(f"{item['id']}: swims out of the water")
                if not all(_inside(region, p) for p in positions):
                    out.append(f"{item['id']}: swims out of its container")
            elif stage.get("water"):
                x0, y0, z0, x1, y1, z1 = stage["water"]
                if not all(x0 - 0.6 <= x <= x1 + 0.6 and z0 - 0.6 <= z <= z1 + 0.6 for x, _y, z in positions):
                    out.append(f"{item['id']}: swims out of the sea")
            else:
                out.append(f"{item['id']}: swims with no water")
        if kind == "fly" and any(z - h / 2 < -EPS for _x, _y, z in positions):
            out.append(f"{item['id']}: flies through the floor")
        if item["relation"] == "in" and kind != "swim" and support is not None and support.get("inner"):
            if not all(_inside(support["inner"], (x, y, z - h / 2)) for x, y, z in positions):
                out.append(f"{item['id']}: leaves its container")
        grounded = cap.lives == "ground" or (cap.lives == "surface" and "water" not in stage)
        if not grounded or kind in LEAVES or not stage.get("ground", True) or item.get("snap") or \
                item["relation"] == "in" or (support is not None and support["relation"] == "in"):
            continue
        rest = _top(support) if support is not None else 0.0
        if any(abs(z - h / 2 - rest) > EPS for _x, _y, z in positions):
            out.append(f"{item['id']}: not resting on {item['support'] or 'the floor'}")
        if support is not None and item["relation"] in ("on", "scattered") and kind:
            sx, sy = support["location"][0], support["location"][1]
            reach = max(support["size"][0], support["size"][1]) / 2 + EPS
            if any(abs(x - sx) > reach or abs(y - sy) > reach for x, y, _z in positions):
                out.append(f"{item['id']}: walks off its support")
    return out + _passing_through(plan, items)


def _flat_covering(item: dict) -> bool:
    """A rug or a mat lying on the floor (the room's dressing puts one under the person's objects on purpose)."""
    return item.get("key") == "rug" or (item.get("decor") and item["size"][2] <= 0.03 and item["location"][2] <= 0.03)


def _rests_on(a: dict, b: dict, items: dict) -> bool:
    """`a` on or in `b`, directly or through what it stands in (the apple in the jar on the chair)."""
    seen, at = set(), a
    while at is not None and at["support"] and at["support"] not in seen:
        if at["support"] == b["id"]:
            return True
        seen.add(at["support"])
        at = items.get(at["support"])
    return False


def _related(a: dict, b: dict, items: dict) -> bool:
    return _rests_on(a, b, items) or _rests_on(b, a, items) or {"under", "above"} & {a["relation"], b["relation"]} \
        or (a["relation"] == b["relation"] == "in" and a["support"] == b["support"]) \
        or _flat_covering(a) or _flat_covering(b)


def _passing_through(plan: dict, items: dict) -> list[str]:
    """Two still things sharing space, or a walker, a driver or an orbit passing through a still thing."""
    out = []
    still = [o for o in items.values() if not o.get("motion") or o["motion"]["kind"] in ("idle", "rotate", "sway")]
    for i, a in enumerate(still):
        for b in still[i + 1:]:
            if not _related(a, b, items) and overlaps(box_of(a["location"], a["size"], a["yaw"]),
                                               box_of(b["location"], b["size"], b["yaw"])):
                out.append(f"{a['id']} and {b['id']} share space")
    for a in items.values():
        motion = a.get("motion") or {}
        if motion.get("kind") not in ("walk", "run", "drive", "ride", "path", "orbit"):
            continue
        reach = max(a["size"][0], a["size"][1])
        track = compose_motion.track(motion, plan["frame_end"], plan["fps"]).positions
        for b in still:
            if b["id"] != a["id"] and not _related(a, b, items) and any(
                    overlaps(box_of((x, y, z - a["size"][2] / 2), (reach * 0.7, reach * 0.7, a["size"][2])),
                             box_of(b["location"], b["size"], b["yaw"])) for x, y, z in track[::4]):
                out.append(f"{a['id']} passes through {b['id']}")
    return out


# ---- the table

def test_the_table_covers_the_library_and_only_names_real_motions():
    assert set(ITEM_CLASS) == set(ITEMS)
    for name, cap in CLASSES.items():
        assert cap.motions <= set(MOTIONS) | set(ACTIONS), name           # motions, and the acts of a sequence
        assert cap.lives in ("ground", "water", "air", "wall", "surface"), name
        assert "none" in cap.motions
    for key, item in ITEMS.items():                       # the table agrees with the library's own data
        cap = capability(key)
        assert cap.container == bool(item.inner), key
        if cap.water:
            assert item.water > 0, key


def test_containers_and_furniture_never_roam_and_unknown_names_stay_still():
    for key in ITEMS:
        cap = capability(key)
        if cap.container:
            assert cap.motions == {"none"}, key
    for motion in MOTIONS:
        assert can_do("primitive", motion) == (motion == "none")
        assert not can_do("fishbowl", motion) or motion == "none"
    assert can_do("goldfish", "swim") and can_do("car", "drive") and can_do("ball", "bob")
    assert not can_do("table", "walk") and not can_do("vase", "fly") and not can_do("car", "swim")


# ---- the sweep: every item that cannot fly, with every motion

SWEEP = [key for key in ITEMS if capability(key).lives != "air" and not ITEMS[key].kit and key != "primitive"]


@pytest.mark.parametrize("key", SWEEP)
def test_every_item_with_every_motion_is_grounded_and_still_unless_capable(key):
    for motion in MOTIONS:
        for raw in ({"setting": "room", "seconds": 1, "objects": [{"what": canonical(key), "motion": motion}]},
                    {"setting": "room", "seconds": 1, "objects": [
                        {"what": "table"}, {"what": canonical(key), "motion": motion, "where": "on", "of": "table"}]}):
            plan = _plan(raw)
            assert broken(plan) == [], (key, motion, raw)
            mine = [o for o in _step(plan, "objects")["objects"] if o["key"] == key]
            for item in mine:
                kind = (item.get("motion") or {}).get("kind", "")
                if kind and kind != "idle":
                    assert can_do(key, kind), (key, motion, kind)
                if not kind or kind == "idle" or kind in ("rotate", "sway"):   # still: it stays where it stands
                    first = compose_motion.track(item["motion"], 24, 24.0).positions if item.get("motion") else []
                    assert all(math.dist(p, first[0]) < 1e-6 for p in first)


# ---- the fuzz

NAMES = [canonical(key) for key in ITEMS if key != "primitive"] + ["zorblax", "glowing thing", "a strange shape"]
# the Italian name of some items: a gloss in brackets ("goldfish (pesce rosso)"), a request sentence in Italian
ITALIAN = {"goldfish": "pesce rosso", "fishbowl": "boccia", "aquarium": "acquario", "bowl": "ciotola",
           "jar": "barattolo", "apple": "mela", "table": "tavolo", "table_round": "tavolino", "chair": "sedia",
           "cabinet": "credenza", "bench": "panchina", "cat": "gatto", "dog": "cane", "vase": "vaso"}


def _own_name(rng: random.Random, key: str) -> str:
    """An item's name as a weak model writes it: plain, repeated, or with its translation in brackets."""
    plain, other = canonical(key), ITALIAN.get(key, canonical(key))
    return rng.choice([plain, other, f"{plain} {plain}", f"{plain} ({other})", f"{other} {plain}"])


def _random_spec(rng: random.Random) -> dict:
    count = rng.randint(1, 5)
    names = []
    objects = []
    for _ in range(count):
        roll = rng.random()
        if roll < 0.15:
            holder = rng.choice(["fishbowl", "aquarium", "vase", "glass", "bowl", "jar", "table", "box"])
            held = rng.choice(NAMES)
            name = f"{canonical(holder)} {rng.choice(['containing', 'with', 'con dentro', 'holding'])} " \
                   f"{rng.choice(['one', 'two', 'a', 'un'])} {held}" + (" inside" if rng.random() < 0.3 else "")
        elif roll < 0.25:
            name = _own_name(rng, rng.choice(sorted(ITALIAN)))
        elif roll < 0.35:
            name = _counted_name(rng)[0]
        elif roll < 0.45:                                     # a relation phrase inside a name, any two things
            lang = rng.choice(sorted(LANGS))
            name = f"{rng.choice(NAMES)} {rng.choice(SAID[rng.choice(sorted(SAID))][lang])} {rng.choice(NAMES)}"
        else:
            name = rng.choice(NAMES)
        names.append(name)
    for name in names:
        entry = {"what": name[:60], "count": rng.choice([1, 1, 1, 2, 3]), "motion": rng.choice(MOTIONS)}
        if rng.random() < 0.6:
            entry["where"] = rng.choice(RELATIONS)
            entry["of"] = rng.choice(names + [rng.choice(NAMES)])[:60]
        objects.append(entry)
    if rng.random() < 0.2:                                    # containment written backwards: "X around Y"
        holder, held = rng.choice([("fishbowl", "goldfish"), ("aquarium", "goldfish"), ("jar", "apple"),
                                   ("bowl", "apple"), ("glass", "goldfish"), ("vase", "ball")])
        objects += [{"what": _own_name(rng, held), "motion": rng.choice(MOTIONS)},
                    {"what": canonical(holder), "where": rng.choice(["around", "in"]), "of": canonical(held),
                     "motion": rng.choice(MOTIONS)}]
    return {"setting": rng.choice(["room", "room", "studio", "meadow", "road", "street", "underwater", "space",
                                   "beach"]), "seconds": 1, "seed": rng.randint(0, 10_000), "objects": objects}


# counted names with variants: (number, value) per language; plural names; variant phrases per family and language
COUNTS = {"it": [("due", 2), ("tre", 3), ("quattro", 4), ("una coppia di", 2)],
          "en": [("two", 2), ("three", 3), ("a pair of", 2), ("4", 4)], "fr": [("deux", 2), ("trois", 3)],
          "es": [("dos", 2), ("tres", 3), ("cuatro", 4)], "de": [("zwei", 2), ("drei", 3), ("vier", 4)]}
PLURALS = {"goldfish": {"it": "pesci rossi", "en": "goldfish", "fr": "poissons rouges", "es": "peces dorados",
                        "de": "Goldfische"},
           "cat": {"it": "gatti", "en": "cats", "fr": "chats", "es": "gatos", "de": "Katzen"},
           "dog": {"it": "cani", "en": "dogs", "fr": "chiens", "es": "perros", "de": "Hunde"},
           "bird": {"it": "uccelli", "en": "birds", "fr": "oiseaux", "es": "pajaros", "de": "Vogel"},
           "vase": {"it": "vasi", "en": "vases", "fr": "vases", "es": "jarrones", "de": "Vasen"},
           "bowl": {"it": "ciotole", "en": "bowls", "fr": "bols", "es": "cuencos", "de": "Schalen"}}
PHRASES = {
    "goldfish": {"it": ["con la coda doppia", "con le pinne blu", "con la coda a velo", "con gli occhi sporgenti",
                        "a pois", "con la pancia dorata", "con la coda doppia e le pinne blu"],
                 "en": ["with double tails", "with blue fins", "with spots", "with bulging eyes"],
                 "fr": ["aux nageoires bleues", "a double queue"], "es": ["con aletas azules", "con cola doble"],
                 "de": ["mit blauen Flossen", "mit Doppelschwanz", "mit Glotzaugen"]},
    "cat": {"it": ["con la coda bianca", "tigrati", "a macchie"], "en": ["with white tails", "striped"],
            "fr": ["tachetes", "a la queue blanche"], "es": ["con manchas negras", "rayados"],
            "de": ["mit weissem Schwanz", "gestreift"]},
    "bird": {"it": ["con la cresta rossa", "con le ali blu"], "en": ["with a red crest", "with blue wings"],
             "fr": ["aux ailes bleues"], "es": ["con alas azules"], "de": ["mit blauen Flugeln"]},
    "vase": {"it": ["a righe blu", "a pois", "con il bordo dorato"], "en": ["with blue stripes", "with a gold rim"],
             "fr": ["a rayures", "au bord dore"], "es": ["a rayas", "con borde dorado"],
             "de": ["gestreift", "mit goldenem Rand"]},
}
PHRASES["dog"], PHRASES["bowl"] = PHRASES["cat"], PHRASES["vase"]


def _counted_name(rng: random.Random) -> tuple[str, str, int, str]:
    """(a counted name with a variant, its item, its count, its language): "tre gatti tigrati", "two fantail ..."."""
    key = rng.choice(sorted(PLURALS))
    lang = rng.choice(sorted(COUNTS))
    number, value = rng.choice(COUNTS[lang])
    phrase = rng.choice(PHRASES[key][lang])
    return f"{number} {PLURALS[key][lang]} {phrase}", key, value, lang


def test_counted_names_with_variants_keep_every_invariant_and_their_count():
    rng = random.Random(20261219)
    refused, cases = 0, 300
    for case in range(cases):
        named = [_counted_name(rng) for _ in range(rng.randint(1, 3))]
        objects = [{"what": name, **({"motion": rng.choice(MOTIONS)} if rng.random() < 0.5 else {})}
                   for name, _key, _value, _lang in named]
        raw = {"setting": "room", "seconds": 1, "seed": rng.randint(0, 10_000), "objects": objects}
        spec, notes = parse_spec(to_spec(raw))
        spec, tidied = tidy(spec)
        try:
            plan, more = plans.build_plan(spec, engine="eevee", device="GPU")
        except InvalidScene:
            refused += 1
            continue
        assert broken(plan) == [], (case, raw)
        said = notes + tidied + more
        assert not any("not made" in n or "not supported" in n for n in said), (case, raw, said)
        placed = [o for o in _step(plan, "objects")["objects"] if not o.get("decor")]
        for name, key, value, _lang in named:
            mine = [o for o in placed if o["key"] == key]
            assert len(mine) >= value, (case, name, len(mine))
            assert all(o.get("variant") for o in mine), (case, name)
    assert refused <= cases // 50


def test_random_specs_keep_every_invariant_after_the_repairs():
    rng = random.Random(20261217)
    refused, cases = 0, 2500
    for case in range(cases):
        raw = _random_spec(rng)
        try:
            plan = _plan(raw)
        except InvalidScene:
            refused += 1                                      # never rendered: the tool answers with the error
            continue
        problems = broken(plan)
        assert problems == [], (case, raw, problems)
    assert refused <= cases // 100


# ---- relation phrases inside names, and things said twice, in the five languages

LANGS = {"it": 0, "en": 1, "fr": 2, "es": 3, "de": 4}
# library item -> its name in it, en, fr, es, de
SPOKEN = {"vase": ("vaso", "vase", "vase", "jarron", "Vase"), "bowl": ("ciotola", "bowl", "bol", "cuenco", "Schale"),
          "box": ("scatola", "box", "boite", "caja", "Kiste"), "cat": ("gatto", "cat", "chat", "gato", "Katze"),
          "dog": ("cane", "dog", "chien", "perro", "Hund"), "lamp": ("lampada", "lamp", "lampe", "lampara", "Lampe"),
          "goldfish": ("pesce rosso", "goldfish", "poisson rouge", "pez dorado", "Goldfisch"),
          "apple": ("mela", "apple", "pomme", "manzana", "Apfel"),
          "fishbowl": ("boccia", "fishbowl", "bocal", "pecera redonda", "Goldfischglas"),
          "table": ("tavolo", "table", "table", "mesa", "Tisch"),
          "bench": ("panchina", "bench", "banc", "banco", "Bank"),
          "cabinet": ("credenza", "cabinet", "commode", "armario", "Schrank"),
          "sofa": ("divano", "sofa", "canape", "sofa", "Sofa")}
# material -> how it is said after (it, fr, es, de) or before (en) the thing
MADE = {"glass": ("di vetro", "glass", "en verre", "de vidrio", "aus Glas"),
        "wood": ("di legno", "wooden", "en bois", "de madera", "aus Holz"),
        "metal": ("di metallo", "metal", "en metal", "de metal", "aus Metall")}
SAID = {"on": {"it": ["sul", "sopra il", "su un"], "en": ["on", "on top of the", "upon a"], "fr": ["sur la", "sur le"],
               "es": ["sobre la", "encima de la"], "de": ["auf dem", "auf einem"]},
        "under": {"it": ["sotto il", "sotto un"], "en": ["under the", "beneath a"], "fr": ["sous la"],
                  "es": ["debajo de la", "bajo la"], "de": ["unter dem"]},
        "next_to": {"it": ["accanto al", "vicino al"], "en": ["next to the", "beside a"], "fr": ["a cote de la"],
                    "es": ["junto a la", "al lado de la"], "de": ["neben dem"]},
        "in": {"it": ["dentro la", "nella"], "en": ["inside the", "in a"], "fr": ["dans le"], "es": ["dentro de la"],
               "de": ["in dem"]}}
# (thing, material, relation, the other thing, its material): the thing said alone and again in a relation phrase
SCENES = [(thing, made, "on", support, "wood") for thing in ("vase", "bowl", "box", "lamp")
          for made in ("glass", "metal") for support in ("table", "bench", "cabinet")] + \
    [(thing, "", "under", "table", "wood") for thing in ("cat", "dog", "box")] + \
    [(thing, "", "next_to", other, made) for thing in ("cat", "dog") for other, made in (("sofa", ""),
                                                                                      ("table", "metal"))] + \
    [(thing, "", "in", "fishbowl", "glass") for thing in ("goldfish",)] + [("apple", "", "in", "bowl", "glass")]


def _made(rng: random.Random, key: str, made: str, lang: str) -> str:
    name = SPOKEN[key][LANGS[lang]]
    if not made:
        return name
    words = MADE[made][LANGS[lang]]
    return f"{words} {name}" if lang == "en" else f"{name} {words}"


def _said_twice_case(rng: random.Random) -> tuple[dict, tuple]:
    """A spec naming a thing and its support, then the thing again as "X on Y" (the live qwen3.5:4b slip)."""
    thing, made, relation, other, other_made = rng.choice(SCENES)      # "glass bowl" is the fishbowl
    lang = rng.choice(sorted(LANGS))
    first, second = _made(rng, thing, made, lang), _made(rng, other, other_made, lang)
    phrase = f"{first} {rng.choice(SAID[relation][lang])} {second}"
    own = rng.choice([{}, {"where": "in"}, {"where": "on"}, {"where": relation, "of": second}])
    objects = [{"what": first, "motion": "swim" if thing == "goldfish" else "none"}, {"what": second},
               {"what": phrase, **own}]
    if rng.random() < 0.3:
        objects.append({"what": second})                      # the support said twice as well
    if rng.random() < 0.5:
        objects[0].update(where=relation, of=second)          # the thing placed the first time too
    rng.shuffle(objects)
    return {"setting": "room", "seconds": 1, "seed": rng.randint(0, 10_000), "objects": objects}, \
        (resolve(first).key, made, relation, resolve(second).key, other_made)


def test_a_thing_said_again_in_a_relation_phrase_is_one_thing_in_its_place_made_of_its_own_material():
    rng = random.Random(20261220)
    for number in range(300):
        raw, (thing, made, relation, other, other_made) = _said_twice_case(rng)
        spec, notes = parse_spec(to_spec(raw))
        spec, tidied = tidy(spec)
        assert tidy(spec) == (spec, []), (number, raw)        # idempotent
        plan, more = plans.build_plan(spec, engine="eevee", device="GPU")
        assert broken(plan) == [], (number, raw)
        placed = [o for o in _step(plan, "objects")["objects"] if not o.get("decor")]
        mine = [o for o in placed if o["key"] == thing]
        theirs = [o for o in placed if family(o["key"]) == family(other)]
        assert len(mine) == 1 and len(theirs) == 1, (number, raw, [o["key"] for o in placed])
        assert mine[0]["material"] == (made or ITEMS[thing].material), (number, raw)       # never the other's
        assert theirs[0]["material"] == (other_made or ITEMS[theirs[0]["key"]].material), (number, raw)
        expected = "on" if relation == "in" and not capability(other).container else relation
        assert mine[0]["relation"] == expected, (number, raw, mine[0]["relation"])
        if expected in ("on", "in"):
            assert mine[0]["support"] == theirs[0]["id"], (number, raw)
        assert not any("not made" in n for n in notes + tidied + more), (number, raw, tidied)
        assert any(n.startswith("said twice") for n in tidied), (number, raw, tidied)


# ---- the request fuzz: "A in B on C" said in the request, left out of the spec

CHAINS = [("goldfish", "fishbowl"), ("goldfish", "aquarium"), ("apple", "bowl"), ("apple", "jar")]
SUPPORTS = ["table", "table_round", "chair", "cabinet", "bench"]
IN_WORDS = {"it": ["dentro un", "dentro la", "nel", "nella", "in una"], "en": ["inside a", "in a", "within the"]}
ON_WORDS = {"it": ["su un", "sul", "sulla", "sopra il", "sopra un"], "en": ["on a", "on top of the", "upon a"]}
VERBS = {"it": ["", "che sta ", "che nuota "], "en": ["", "swimming ", "that sits "]}
LEAD = {"it": ["creami un animazione 3d di un", "fammi un video di un", "un"], "en": ["a 3D video of a", "a"]}
TAIL = {"it": ["", " in una sala", " in salotto"], "en": ["", " in a room", " in the living room"]}


def _spoken(key: str, lang: str) -> str:
    return ITALIAN[key] if lang == "it" else canonical(key)


def _request_case(rng: random.Random) -> tuple[dict, str, tuple[str, str, str]]:
    """(a spec leaving the three things unrelated in some way, the request sentence stating the chain, the keys)."""
    held, holder = rng.choice(CHAINS)
    support = rng.choice([s for s in SUPPORTS if max(ITEMS[s].size) > max(ITEMS[holder].size)])
    lang = rng.choice(["it", "en"])
    request = (f"{rng.choice(LEAD[lang])} {_spoken(held, lang)} {rng.choice(VERBS[lang])}"
               f"{rng.choice(IN_WORDS[lang])} {_spoken(holder, lang)} {rng.choice(ON_WORDS[lang])} "
               f"{_spoken(support, lang)}{rng.choice(TAIL[lang])}")
    objects = []
    for at, key in enumerate((held, holder, support)):
        if at and rng.random() < 0.4:
            continue                                          # left out: the request completion adds it
        entry = {"what": _own_name(rng, key), "motion": rng.choice(MOTIONS)}
        roll = rng.random()
        if roll < 0.3:
            entry["where"] = rng.choice(RELATIONS)            # a relation with nothing to relate to
        elif roll < 0.5:
            entry.update(where=rng.choice(("in", "on")), of="zorblax")
        objects.append(entry)
    if rng.random() < 0.3 and len(objects) > 1 and objects[1]["what"] and match_item(objects[1]["what"])[0] == holder:
        objects[1].update(where="around", of=objects[0]["what"])          # the holder written around the thing
    rng.shuffle(objects)
    return {"setting": "room", "seconds": 1, "seed": rng.randint(0, 10_000), "objects": objects}, request, \
        (held, holder, support)


def test_relations_the_request_states_are_applied_and_keep_every_invariant():
    rng = random.Random(20261218)
    for case in range(400):
        raw, request, (held, holder, support) = _request_case(rng)
        spec, notes = parse_spec(to_spec(raw))
        spec, tidied = tidy(spec)
        spec, completed = complete(spec, request)
        plan, more = plans.build_plan(spec, engine="eevee", device="GPU")
        problems = broken(plan)
        assert problems == [], (case, raw, request, problems)
        objects = {family(o["key"]): o for o in _step(plan, "objects")["objects"] if not o.get("decor")}
        thing, box, top = objects[family(held)], objects[family(holder)], objects[family(support)]
        assert (thing["relation"], thing["support"]) == ("in", box["id"]), (case, raw, request)
        assert (box["relation"], box["support"]) == ("on", top["id"]), (case, raw, request)
        assert "motion" not in box
        assert not any("not made" in n for n in notes + tidied + completed + more), (case, raw, request)


# ---- the qwen3.5:4b spec of 2026-12-17

def test_the_qwen_spec_bowl_rests_on_its_table_and_never_moves():
    plan = _plan(QWEN)
    assert broken(plan) == []
    objects = {o["key"]: o for o in _step(plan, "objects")["objects"]}
    bowl, table, fish = objects["fishbowl"], objects["table_round"], objects["goldfish"]
    assert "motion" not in bowl and bowl["support"] == table["id"] and bowl["relation"] == "on"
    assert bowl["location"][2] == pytest.approx(_top(table), abs=1e-3)
    assert fish["motion"]["kind"] == "swim" and fish["support"] == bowl["id"]


def test_a_floating_container_spec_is_put_down():
    plan = _plan({"setting": "room", "objects": [{"what": "vase", "where": "above", "of": "table", "motion": "fly"},
                                                 {"what": "table"}]})
    assert broken(plan) == []
    objects = {o["key"]: o for o in _step(plan, "objects")["objects"]}
    assert objects["vase"]["relation"] == "on" and "motion" not in objects["vase"]


# ---- speed

def test_the_validator_is_fast():
    import engine.formats.scene3d.compose as compose

    spent = []
    real = compose.validate

    def timed(*args):
        start = time.perf_counter()
        try:
            return real(*args)
        finally:
            spent.append(time.perf_counter() - start)

    compose.validate = timed
    try:
        raw = {"setting": "room", "objects": [
            {"what": "cane", "motion": "walk"}, {"what": "divano"}, {"what": "tavolo"},
            {"what": "sedie", "count": 4, "where": "next_to", "of": "tavolo"},
            {"what": "libri", "count": 6, "where": "on", "of": "tavolo"}, {"what": "pesce rosso", "motion": "swim"},
            {"what": "gatto", "where": "on", "of": "divano", "motion": "walk"}, {"what": "pianta", "count": 3}]}
        for _ in range(10):
            _plan(raw)
    finally:
        compose.validate = real
    assert sorted(spent)[len(spent) // 2] < 0.05
