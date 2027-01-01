"""
The object library of the 3D scene composer: what a free name like "pesce rosso", "round table" or "vaso di vetro
blu" is, how big it is in the real world, what it is made of, where things rest on it or inside it, and how it moves.

    resolve(name, color="", material="", size=0) -> Resolved     never fails: an unknown name is a clean primitive
    ITEMS[key] -> Item                                            one entry per procedural builder in Blender
    color_rgb(text) -> (r, g, b) | None                           "red", "rosso", "#ff8800"

Every key has a procedural builder on the Blender side (blender_side/kits/lib_*.py, BUILDERS; a test checks the two
lists match) that builds the object to exactly its size, origin at the bottom centre, forward +X. An installed CC0
asset may stand in for the builder (engine/formats/scene3d/assets.py): the lookup layer is "procedural builder |
installed asset", and every key also names the English search terms an asset index is matched on.

Sizes are metres: (length along X, depth along Y, height along Z). Plain data: no Blender, no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from engine.formats.scene3d import variants
from engine.formats.scene3d.counts import is_number_word
from engine.formats.scene3d.library_words import (BINDERS, COLOR_WORDS, FULL_WORDS, ITEM_WORDS, MATERIAL_WORDS,
                                                  NEUTRAL_WORDS, PART_WORDS, ROUND_WORDS, SHAPE_WORDS, SIZE_WORDS,
                                                  STOP_WORDS, WATER_WORDS)

MATERIALS = ("glass", "water", "wood", "metal", "plastic", "fabric", "ceramic", "stone", "emissive", "rubber",
             "paper", "fur", "scales", "paint", "wax", "leaf", "bark", "sand", "grass", "plaster", "skin")
MIN_SIZE, MAX_SIZE = 0.01, 60.0


@dataclass(frozen=True)
class Item:
    """One kind of object the composer can build."""

    key: str
    size: tuple[float, float, float]           # metres: length (X, forward), depth (Y), height (Z)
    group: str                                 # furniture | container | animal | person | plant | vehicle | ...
    material: str                              # the main material (MATERIALS)
    color: str                                 # the main colour (COLOR_WORDS key)
    top: float = 1.0                           # height of the surface things rest "on", as a fraction of the height
    under: float = 0.0                         # free height under it (a table's top), fraction; 0 = nothing fits
    inner: tuple = ()                          # container: ("sphere", centre_z, radius) or ("box", inset, bottom,
    #                                            top) or ("cylinder", inset, bottom, top), fractions of the size
    water: float = 0.0                         # filled with water to this fraction of its height (0 = empty)
    speed: float = 1.0                         # metres per second of its natural motion
    idle: str = ""                             # the motion it has when none is asked ("" = still)
    wall: bool = False                         # stands against a wall (in a room)
    hang: float = 0.0                          # hangs on a wall at this height (metres), 0 = stands
    light: float = 0.0                         # gives light (watts)
    kit: str = ""                              # drawn by another kit (gulls, actors) instead of a builder
    asset_ok: bool = True                      # an installed asset may replace the builder (not for moving parts)
    terms: tuple[str, ...] = ()                # English search terms of an asset index (the key itself first)
    floats: bool = False                       # rests on the water surface (boats, ducks) or flies free in space


def _i(key, size, group, material, color, **more) -> Item:
    return Item(key, tuple(float(v) for v in size), group, material, color, **more)


ITEMS: dict[str, Item] = {item.key: item for item in (
    # ---- glass and containers
    _i("fishbowl", (0.30, 0.30, 0.26), "container", "glass", "white", inner=("sphere", 0.52, 0.48), water=0.80,
       asset_ok=False, top=1.0),
    _i("aquarium", (0.60, 0.30, 0.40), "container", "glass", "white", inner=("box", 0.03, 0.06, 0.97), water=0.88,
       asset_ok=False),
    _i("vase", (0.15, 0.15, 0.30), "container", "ceramic", "white", inner=("cylinder", 0.18, 0.08, 0.95),
       terms=("vase",)),
    _i("glass", (0.08, 0.08, 0.12), "container", "glass", "white", inner=("cylinder", 0.08, 0.08, 0.95),
       asset_ok=False),
    _i("bottle", (0.08, 0.08, 0.30), "thing", "glass", "green", terms=("bottle",)),
    _i("jar", (0.10, 0.10, 0.14), "container", "glass", "white", inner=("cylinder", 0.08, 0.06, 0.85),
       asset_ok=False),
    _i("cup", (0.12, 0.09, 0.095), "thing", "ceramic", "white", terms=("mug", "cup")),
    _i("bowl", (0.16, 0.16, 0.07), "container", "ceramic", "white", inner=("cylinder", 0.10, 0.15, 0.98),
       terms=("bowl",)),
    _i("plate", (0.26, 0.26, 0.025), "thing", "ceramic", "white", top=0.6, terms=("plate",)),
    _i("candle", (0.06, 0.06, 0.15), "thing", "wax", "beige", light=4.0, asset_ok=False),
    # ---- furniture
    _i("table_round", (1.0, 1.0, 0.75), "furniture", "wood", "brown", under=0.92,
       terms=("round table", "round coffee table", "circular table")),
    _i("table", (1.6, 0.9, 0.75), "furniture", "wood", "brown", under=0.92, terms=("table", "desk")),
    _i("chair", (0.46, 0.50, 0.90), "furniture", "wood", "brown", top=0.50, terms=("chair", "stool")),
    _i("armchair", (0.85, 0.85, 0.90), "furniture", "fabric", "green", top=0.52, wall=True,
       terms=("armchair",)),
    _i("sofa", (2.0, 0.90, 0.85), "furniture", "fabric", "grey", top=0.52, wall=True, terms=("sofa", "couch")),
    _i("bed", (2.05, 1.60, 0.55), "furniture", "fabric", "white", wall=True, terms=("bed",)),
    _i("shelf", (0.90, 0.35, 1.80), "furniture", "wood", "brown", wall=True, terms=("shelf", "bookcase")),
    _i("cabinet", (1.0, 0.45, 0.90), "furniture", "wood", "white", wall=True, terms=("cabinet", "dresser")),
    _i("rug", (2.0, 1.40, 0.012), "furniture", "fabric", "red", terms=("rug", "carpet")),
    _i("lamp_floor", (0.42, 0.42, 1.60), "furniture", "metal", "black", light=150.0, asset_ok=False),
    _i("lamp", (0.26, 0.26, 0.46), "furniture", "ceramic", "white", light=60.0, asset_ok=False),
    _i("tv", (1.20, 0.08, 0.72), "furniture", "plastic", "black", wall=True, terms=("television", "tv")),
    _i("piano", (1.50, 0.60, 1.20), "furniture", "wood", "black", wall=True, terms=("piano",)),
    _i("painting", (0.80, 0.04, 0.60), "furniture", "wood", "gold", wall=True, hang=1.55, asset_ok=False),
    _i("clock", (0.32, 0.05, 0.32), "furniture", "plastic", "white", wall=True, hang=2.0, asset_ok=False),
    # ---- animals (procedural: their parts move)
    _i("goldfish", (0.085, 0.022, 0.045), "animal", "scales", "orange", speed=0.06, idle="swim", asset_ok=False),
    _i("fish", (0.26, 0.06, 0.10), "animal", "scales", "silver", speed=0.35, idle="swim", asset_ok=False),
    _i("shark", (2.6, 0.70, 0.90), "animal", "skin", "grey", speed=1.4, idle="swim", asset_ok=False),
    _i("dolphin", (2.2, 0.50, 0.60), "animal", "skin", "grey", speed=2.5, idle="swim", asset_ok=False),
    _i("whale", (14.0, 5.0, 4.0), "animal", "skin", "grey", speed=2.0, idle="swim", asset_ok=False),
    _i("manta_ray", (4.0, 3.0, 0.5), "animal", "skin", "grey", speed=1.2, idle="swim", asset_ok=False),
    _i("turtle", (0.60, 0.45, 0.20), "animal", "skin", "green", speed=0.25, asset_ok=False),
    _i("gull", (0.55, 1.30, 0.20), "animal", "fur", "white", speed=7.0, idle="fly", kit="gulls", asset_ok=False),
    _i("bird", (0.17, 0.26, 0.10), "animal", "fur", "brown", speed=4.0, asset_ok=False),
    _i("duck", (0.40, 0.20, 0.30), "animal", "fur", "brown", speed=0.4, floats=True, asset_ok=False),
    _i("butterfly", (0.05, 0.09, 0.03), "animal", "fur", "blue", speed=0.6, idle="fly", asset_ok=False),
    _i("cat", (0.72, 0.20, 0.32), "animal", "fur", "grey", speed=0.7, asset_ok=False),
    _i("dog", (0.95, 0.28, 0.62), "animal", "fur", "brown", speed=1.3, asset_ok=False),
    _i("horse", (2.3, 0.60, 1.70), "animal", "fur", "brown", speed=2.0, asset_ok=False),
    _i("cow", (2.2, 0.75, 1.45), "animal", "fur", "white", speed=1.0, asset_ok=False),
    _i("sheep", (1.1, 0.45, 0.85), "animal", "fur", "white", speed=1.0, asset_ok=False),
    _i("pig", (1.5, 0.55, 0.75), "animal", "skin", "pink", speed=0.9, asset_ok=False),
    _i("llama", (1.6, 0.5, 1.9), "animal", "fur", "beige", speed=1.1, asset_ok=False),
    _i("zebra", (2.3, 0.6, 1.6), "animal", "fur", "white", speed=1.8, asset_ok=False),
    _i("rabbit", (0.36, 0.16, 0.26), "animal", "fur", "grey", speed=1.5, asset_ok=False),
    # ---- people: the actors kit's anonymous MakeHuman people outdoors, a faceless mannequin elsewhere
    _i("runner", (0.5, 0.4, 1.75), "person", "fabric", "blue", speed=3.2, kit="actors", asset_ok=False),
    _i("cyclist", (1.75, 0.5, 1.7), "person", "fabric", "red", speed=6.5, kit="actors", asset_ok=False),
    _i("walker", (0.5, 0.4, 1.72), "person", "fabric", "grey", speed=1.3, kit="actors", asset_ok=False),
    _i("mannequin", (0.56, 0.28, 1.75), "person", "wood", "beige", speed=1.3, asset_ok=False),
    # ---- nature
    _i("tree", (5.0, 5.0, 7.0), "plant", "leaf", "green", idle="sway", terms=("tree",)),
    _i("pine", (3.2, 3.2, 8.0), "plant", "leaf", "green", idle="sway", terms=("pine", "fir")),
    _i("palm", (3.5, 3.5, 7.0), "plant", "leaf", "green", idle="sway", terms=("palm",)),
    _i("bush", (1.3, 1.3, 0.9), "plant", "leaf", "green", terms=("bush", "shrub")),
    _i("plant", (0.45, 0.45, 0.85), "plant", "leaf", "green", terms=("potted plant", "plant")),
    _i("flower", (0.10, 0.10, 0.38), "plant", "leaf", "red", idle="sway", asset_ok=False),
    _i("rock", (0.70, 0.55, 0.45), "nature", "stone", "grey", terms=("rock", "boulder", "stone")),
    _i("grass", (0.35, 0.35, 0.40), "plant", "grass", "green", idle="sway", asset_ok=False),
    _i("mushroom", (0.10, 0.10, 0.12), "plant", "plastic", "red", asset_ok=False),
    _i("cloud", (9.0, 5.0, 3.0), "sky", "fur", "white", idle="drift", asset_ok=False),
    # ---- buildings, street things, vehicles
    _i("house", (9.0, 8.0, 7.0), "building", "plaster", "beige", terms=("house", "cottage")),
    _i("tower", (12.0, 12.0, 40.0), "building", "plaster", "grey", terms=("building", "tower")),
    _i("fence", (3.0, 0.08, 1.1), "thing", "wood", "brown", terms=("fence",)),
    _i("streetlight", (0.40, 0.40, 5.0), "thing", "metal", "black", light=150.0, asset_ok=False),
    _i("bench", (1.60, 0.55, 0.85), "furniture", "wood", "brown", top=0.52, terms=("bench",)),
    _i("car", (4.3, 1.8, 1.45), "vehicle", "paint", "red", speed=13.0, asset_ok=False),
    _i("truck", (7.0, 2.4, 3.2), "vehicle", "paint", "white", speed=11.0, asset_ok=False),
    _i("bus", (11.0, 2.5, 3.1), "vehicle", "paint", "yellow", speed=9.0, asset_ok=False),
    _i("bicycle", (1.75, 0.50, 1.05), "vehicle", "metal", "red", speed=5.0, asset_ok=False),
    _i("boat", (5.0, 2.0, 2.0), "vehicle", "paint", "white", speed=3.0, floats=True, asset_ok=False),
    _i("plane", (14.0, 14.0, 4.0), "vehicle", "paint", "white", speed=40.0, idle="fly", asset_ok=False),
    _i("hot_air_balloon", (14.0, 14.0, 20.0), "vehicle", "fabric", "red", speed=2.0, idle="drift",
       asset_ok=False),
    _i("balloon", (0.30, 0.30, 0.40), "thing", "rubber", "red", speed=0.3, idle="bob", asset_ok=False),
    _i("rocket", (4.0, 4.0, 18.0), "vehicle", "paint", "white", speed=20.0, asset_ok=False),
    # ---- space
    _i("planet", (12.0, 12.0, 12.0), "space", "stone", "orange", idle="rotate", floats=True, asset_ok=False),
    _i("moon", (3.2, 3.2, 3.2), "space", "stone", "grey", idle="rotate", floats=True, asset_ok=False),
    _i("star", (20.0, 20.0, 20.0), "space", "emissive", "yellow", floats=True, light=0.0, asset_ok=False),
    # ---- things
    _i("ball", (0.22, 0.22, 0.22), "thing", "rubber", "red", speed=1.5, asset_ok=False),
    _i("box", (0.50, 0.50, 0.50), "thing", "paper", "brown", terms=("cardboard box", "crate", "box")),
    _i("book", (0.23, 0.16, 0.035), "thing", "paper", "blue", asset_ok=False),
    _i("apple", (0.08, 0.08, 0.08), "thing", "plastic", "red", terms=("apple",)),
    _i("fruit", (0.08, 0.08, 0.08), "thing", "plastic", "orange", asset_ok=False),
    _i("sphere", (1.0, 1.0, 1.0), "thing", "plastic", "white", asset_ok=False),
    _i("cylinder", (0.5, 0.5, 1.0), "thing", "plastic", "white", asset_ok=False),
    _i("cone", (0.6, 0.6, 1.0), "thing", "plastic", "white", asset_ok=False),
    _i("pyramid", (1.0, 1.0, 0.8), "thing", "stone", "beige", asset_ok=False),
    _i("torus", (0.6, 0.6, 0.15), "thing", "plastic", "white", asset_ok=False),
    # an unknown name: a clean rounded block in its colour (never a failure)
    _i("primitive", (0.5, 0.5, 0.5), "thing", "plastic", "white", asset_ok=False),
)}

COAT_COLOURS = ("brown", "grey", "white", "black", "beige", "orange", "gold", "pink")


def _rig_items() -> dict[str, Item]:
    """The four-legged animals of the procedural rig (blender_side/kits/quadruped_species.py, plain data) that have
    no item above: their real size and walking speed, the colour word nearest their coat. They walk on an armature
    (quadruped_rig.py) like the cat and the rabbit."""
    from engine.formats.scene3d.blender_side.kits.quadruped_species import SPECIES_KEYS, species

    out = {}
    for key in SPECIES_KEYS:
        if key in ITEMS:
            continue
        sp = species(key)
        base = sp["coat"]["base"]
        colour = min(COAT_COLOURS, key=lambda name: sum((a - b) ** 2 for a, b in zip(COLOR_WORDS[name][1], base)))
        out[key] = _i(key, sp["size"], "animal", "fur", colour, speed=float(sp["speed"]), asset_ok=False)
    return out


ITEMS.update(_rig_items())

for _key in ITEM_WORDS:
    assert _key in ITEMS, f"library_words names {_key!r}, which is not an item"

# items that stand for one another when a name or a request is matched against a scene: the model's "fish" is the
# request's goldfish, an aquarium the request's round bowl, a table the round table
FAMILIES = {"goldfish": "fish", "fish": "fish", "fishbowl": "tank", "aquarium": "tank", "table": "table",
            "table_round": "table", "lamp": "lamp", "lamp_floor": "lamp"}


def family(key: str) -> str:
    """The kind an item stands for (itself when it has no family)."""
    return FAMILIES.get(key, key)


# the plain English name of an item when its key is not one ("round table" resolves back to table_round)
CANON = {"table_round": "round table", "lamp_floor": "floor lamp", "manta_ray": "manta ray",
         "hot_air_balloon": "hot-air balloon", "grass": "grass tuft"}


def canonical(key: str) -> str:
    """The plain English name of a library item, which resolves back to it."""
    return CANON.get(key, key.replace("_", " "))


@dataclass(frozen=True)
class Resolved:
    """A free name resolved: the item, its size and look, and what the resolver could not use."""

    key: str
    size: tuple[float, float, float]
    color: tuple[float, float, float]
    material: str
    matched: str = ""                          # the words that chose the item ("" = unknown name)
    notes: tuple[str, ...] = field(default_factory=tuple)
    color_asked: bool = False                  # the colour came from the request, not from the item
    water: float = 0.0                         # filled with water to this fraction (the item's own, or asked for)
    shape: str = ""                            # a shape the name asks for (SHAPES): an asset must have it too
    material_asked: bool = False               # the material came from the spec or the name: an asset must have it too
    variant: dict = field(default_factory=dict, hash=False)   # what the builder makes of the name (variants.py)

    @property
    def item(self) -> Item:
        return ITEMS[self.key]


def normalise(text: str) -> str:
    """Lower case, no accents, ß as ss, punctuation as spaces, single spaces."""
    text = unicodedata.normalize("NFKD", str(text).lower().replace("ß", "ss"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9#' -]+", " ", text).replace("'", " ")
    return " ".join(text.split())


@lru_cache(maxsize=1)
def _compiled():
    items = [(key, re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")) for key, words in ITEM_WORDS.items()]
    colors = [(name, re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])"), rgb)
              for name, (words, rgb) in COLOR_WORDS.items()]
    sizes = [(re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])"), factor) for words, factor in SIZE_WORDS.items()]
    materials = [(name, re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")) for name, words in
                 MATERIAL_WORDS.items()]
    return items, colors, sizes, materials


def _strip_stop_words(text: str) -> str:
    return " ".join(word for word in text.split() if word not in STOP_WORDS)


def match_item(name: str) -> tuple[str, str]:
    """(key, matched words) of the longest item phrase in the name; ("", "") when none matches."""
    text = _strip_stop_words(normalise(name))
    best = ("", "", 0, 0, 0)                                          # key, words, a noun, length, -position
    materials = _compiled()[3]
    for key, pattern in _compiled()[0]:
        for found in pattern.finditer(text):
            words = found.group(0)
            # "glass vase": glass says what the vase is made of, the thing is the vase
            noun = 0 if any(p.fullmatch(words) for _n, p in materials) else 1
            rank = (noun, len(words), -found.start())
            if rank > best[2:]:
                best = (key, words, *rank)
    return best[0], best[1]


def color_rgb(text: str) -> tuple[float, float, float] | None:
    """The linear RGB of a colour word or a #rrggbb code, None when it is not a colour."""
    text = normalise(text)
    hexed = re.fullmatch(r"#?([0-9a-f]{6})", text.replace(" ", ""))
    if hexed:
        value = hexed.group(1)
        srgb = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        return tuple(round(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4, 4) for c in srgb)
    for _name, pattern, rgb in _compiled()[1]:
        if pattern.search(text):
            return rgb
    return None


def _named_color(name: str) -> tuple[float, float, float]:
    return COLOR_WORDS.get(name, COLOR_WORDS["white"])[1]


def item_color(key: str) -> tuple[float, float, float]:
    """The linear RGB an item has when the name asks for no colour."""
    return _named_color(ITEMS[key].color)


def material_of(text: str) -> str:
    """The material a word names ("vetro" -> glass), "" when none."""
    text = normalise(text)
    if text in MATERIALS:
        return text
    for name, pattern in _compiled()[3]:
        if pattern.search(text):
            return name
    return ""


# a round or spherical aquarium is the fishbowl, a round table the round one; a square or long one the straight kind
ROUND_OF = {"aquarium": "fishbowl", "table": "table_round"}
STRAIGHT_OF = {value: key for key, value in ROUND_OF.items()}
# the shapes a name may ask for besides round, and the items the library makes in them (a square table is a table
# with equal sides, a long one is half as long again, an oval one is the round table stretched)
SHAPES = {"square": frozenset({"table", "rug", "box", "painting", "aquarium", "cabinet"}),
          "long": frozenset({"table", "rug", "bench", "sofa", "aquarium", "shelf", "cabinet", "box", "painting"}),
          "oval": frozenset({"table_round"})}
FILL = 0.75                                     # a container asked "with water" that has none of its own


def shape_of(name: str) -> str:
    """The shape a name asks for: "round", "square", "long", "oval" or ""."""
    words = normalise(name).split()
    patterns = _detail_patterns()
    for shape in ("square", "long", "oval"):
        if any(patterns[shape].fullmatch(word) for word in words):
            return shape
    return "round" if any(patterns["round"].fullmatch(word) for word in words) else ""


def _shaped(key: str, shape: str, dims: tuple) -> tuple[str, tuple]:
    """The item and its size for a shape the name asks for (unchanged when the library does not make it)."""
    if shape in ("square", "long") and key in STRAIGHT_OF:
        key, dims = STRAIGHT_OF[key], ITEMS[STRAIGHT_OF[key]].size
    elif shape == "oval" and key in ROUND_OF:
        key, dims = ROUND_OF[key], ITEMS[ROUND_OF[key]].size
    if key not in SHAPES.get(shape, ()):
        return key, dims
    x, y, z = dims
    if shape == "square":
        side = (x * y) ** 0.5
        return key, (side, side, z)
    return key, (max(x, y) * 1.5, min(x, y), z)


@lru_cache(maxsize=1)
def _detail_patterns():
    def whole(words: str) -> re.Pattern:
        return re.compile(rf"(?:{words})")

    return {"color": whole("|".join(w for w, _rgb in COLOR_WORDS.values())),
            "material": whole("|".join(MATERIAL_WORDS.values())), "size": whole("|".join(SIZE_WORDS)),
            "part": whole(PART_WORDS), "neutral": whole(NEUTRAL_WORDS), "round": whole(ROUND_WORDS),
            "water": whole(WATER_WORDS), "full": whole(FULL_WORDS),
            **{shape: whole(words) for shape, words in SHAPE_WORDS.items()}}


def _kind(word: str, item_words: set[str], key: str = "") -> str:
    if word in item_words:
        return "item"
    found = _detail_patterns()
    for kind in ("part", "color", "material", "size"):
        if found[kind].fullmatch(word):
            return kind
    if word in STOP_WORDS or found["neutral"].fullmatch(word) or \
            found["round"].fullmatch(word) or is_number_word(word):
        return "neutral"                        # "tre pesci": the count (tidy.py), never a detail
    item = ITEMS.get(key)
    if item is not None and item.inner and (found["water"].fullmatch(word) or found["full"].fullmatch(word)):
        return "neutral"                        # a bowl "with water", "pieno d'acqua": it holds water, made so
    if any(found[shape].fullmatch(word) and key in SHAPES[shape] for shape in SHAPES):
        return "neutral"                        # a square or long table: made so
    return "other"


def word_kind(word: str, key: str = "") -> str:
    """What one normalised word of a name is: "item", "part", "color", "material", "size", "neutral" or "other"."""
    return _kind(word, set(), key)


def _own_words(text: str, key: str) -> set[int]:
    """
    The positions of the words of a normalised name that name the item itself in any of the library's languages, or
    an item of its family: "fish red goldfish (pesce rosso)" repeats the goldfish three times and asks nothing more.
    """
    starts = [m.start() for m in re.finditer(r"\S+", text)]
    own: set[int] = set()
    for other, pattern in _compiled()[0]:
        if key == "primitive" or family(other) != family(key):
            continue
        for found in pattern.finditer(text):
            own |= {i for i, at in enumerate(starts) if found.start() <= at < found.end()}
    return own


def details(name: str, matched: str, key: str) -> tuple[str, list[str], dict]:
    """
    The words of a name that ask for the WHOLE object's colour, material and size (what resolve may use), the
    notes of what the name asks that the library does not make, and the variant the builder makes (variants.py: a
    part's colour, "pinne blu"; a double tail, "con la coda doppia"; spots, "a pois"). A colour or material of a part
    the variant does not cover ("tetto rosso" of a house) is noted and never recolours the whole; any other detail
    ("con un cassetto") is named. Never silent; but the item's own names, repeated, reordered or translated in
    brackets ("fish red goldfish (pesce rosso)"), and a number before the thing ("tre pesci") ask nothing.
    """
    text = normalise(name)
    words = text.split()
    own = _own_words(text, key)
    variant = variants.read(words, key, skip=own)
    kinds = ["item" if at in own else "done" if at in variant.used else _kind(word, set(matched.split()), key)
             for at, word in enumerate(words)]
    for at in variant.parts:                    # a part the thing has, named bare: "con la coda", "with fins"
        before, after = _beside(words, at, -1), _beside(words, at, 1)
        asks = ("other", "color", "material", "size")   # "tre code", "gambe di metallo": not bare
        if kinds[at] == "part" and not (before >= 0 and (is_number_word(words[before]) or kinds[before] in asks)) \
                and not (after >= 0 and kinds[after] in asks):
            kinds[at] = "done"
    notes: list[str] = []
    for at, kind in enumerate(kinds):
        if kind not in ("color", "material"):
            continue
        part = next((j for j in (_beside(words, at, -1), _beside(words, at, 1)) if j >= 0 and kinds[j] == "part"),
                    None)               # "pinne blu", "le pinne blu", "gambe di metallo", "blue fins"
        if part is not None:
            lo, hi = min(at, part), max(at, part)
            noun = "colours" if kind == "color" else "materials"
            notes.append(f"part {noun} are not supported yet: {' '.join(words[lo:hi + 1])!r}")
            kinds[lo:hi + 1] = ["done"] * (hi + 1 - lo)
    if key != "primitive":
        runs: list[list[int]] = []
        for at, kind in enumerate(kinds):
            if kind in ("other", "part"):
                if runs and all(kinds[k] in ("neutral", "other", "part") for k in range(runs[-1][-1] + 1, at)):
                    runs[-1].append(at)
                else:
                    runs.append([at])
        for run in runs:
            start = run[0]
            while start > 0 and kinds[start - 1] == "neutral":
                start -= 1
            phrase = " ".join(words[start:run[-1] + 1])
            notes.append(f"not made: {phrase!r} (the library's {canonical(key)} is drawn in its usual form)")
    whole = " ".join(w for w, kind in zip(words, kinds) if kind in ("color", "material", "size"))
    return whole, notes, variant.params


def _beside(words: list[str], at: int, step: int) -> int:
    """The word next to `at` in direction `step` past the binders ("le", "di", "colore"); -1 when none."""
    j = at + step
    while 0 <= j < len(words) and words[j] in BINDERS:
        j += step
    return j if 0 <= j < len(words) else -1


def resolve(name: str, color: str = "", material: str = "", size: float = 0.0) -> Resolved:
    """
    The item a free name means, with its size (the largest dimension set to `size` when given, else the real-world
    size times a size word), colour (given, else a colour word in the name, else the item's) and material. An unknown
    name becomes a "primitive" (a rounded block) and says so in the notes; nothing here fails. What the name asks
    and the builder makes is its variant (variants.py: "pinne blu" colours the fins, "con la coda doppia" makes a
    fantail); what the library cannot make is noted, never dropped in silence (details), and a part's colour never
    recolours the whole.
    """
    notes: list[str] = []
    key, matched = match_item(name)
    if not key:
        key = "primitive"
        notes.append(f"{name!r} is not in the object library: drawn as a simple shape")
    if key in ROUND_OF and any(_detail_patterns()["round"].fullmatch(w) for w in normalise(name).split()):
        key = ROUND_OF[key]                     # "acquario a forma sferica", "mesa circular"
    shape = shape_of(name) if key != "primitive" else ""
    key, shaped = _shaped(key, shape, ITEMS[key].size)
    item = ITEMS[key]
    rest, unmade, variant = details(name, matched, key)   # the whole's words; what is not made; the variant
    notes += unmade
    rgb = color_rgb(color) if color else None
    if color and rgb is None:
        notes.append(f"colour {color!r} not known: {item.color} used")
    asked = rgb is not None
    if rgb is None:
        found = next((value for _n, pattern, value in _compiled()[1] if pattern.search(rest)), None)
        asked = found is not None
        rgb = found or _named_color(item.color)
    chosen = material_of(material) if material else ""
    if material and not chosen:
        notes.append(f"material {material!r} not known: {item.material} used")
    chosen = chosen or material_of(rest)
    material_asked = bool(chosen)
    chosen = chosen or item.material
    scale = 1.0
    for pattern, factor in _compiled()[2]:
        if pattern.search(rest):
            scale = factor
            break
    shaped = tuple(v * f for v, f in zip(shaped, variants.size_factor(variant)))    # a veil tail is longer
    dims = tuple(v * scale for v in shaped)
    if size and size > 0:
        wanted = min(MAX_SIZE, max(MIN_SIZE, float(size)))
        if wanted != size:
            notes.append(f"size {size:g} m -> {wanted:g} m")
        factor = wanted / max(shaped)
        dims = tuple(v * factor for v in shaped)
    water = item.water
    if item.inner and not water and any(_detail_patterns()["water"].fullmatch(w) for w in normalise(name).split()):
        water = FILL                            # "un vaso con acqua": the vase is filled
    return Resolved(key=key, size=tuple(round(v, 4) for v in dims), color=tuple(rgb), material=chosen,
                    matched=matched, notes=tuple(notes), color_asked=asked, water=water,
                    shape=shape if key in SHAPES.get(shape, ()) or shape == "round" else "",
                    material_asked=material_asked, variant=variant)
