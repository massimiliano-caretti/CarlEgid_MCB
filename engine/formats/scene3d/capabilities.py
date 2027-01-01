"""
What every thing of a 3D scene can do and where it must be: ONE data table (pure Python, plain data). Every physical
rule of the composer reads it, never an item's name: the spec tidy (tidy.py: a motion to what can do it, `in` a
table means on it, nothing that cannot fly is put `above`), and the validator (validator.py: grounded unless
capable, swimmers inside water, fliers in the air, containers still, contents inside their container).

    capability(key, asset=None) -> Capability     the class of a library item (or of the installed model standing in
                                                   for a name the library does not know); unknown: UNKNOWN
    can_do(key, motion, asset=None) -> bool

A Capability:
    motions     the motions (spec.MOTIONS) it can do, and the still acts of a sequence (graze, drink, look, sit: an
                animal's head down to the grass or the water, a look round, sitting); "none" and "stop" always
    lives       "ground" (rests on the floor, the ground or the top of what it stands on), "water" (a swimmer: only
                inside water), "air" (flies or floats: birds, planes, clouds, planets), "wall" (hangs on a wall),
                "surface" (floats on water when there is some, else stands on the ground: boats)
    container   it holds things inside (an inner volume: library.Item.inner)
    water       it holds water of its own (a fish bowl, a tank)
    support     things can rest on its top (a table, a box, a rock)

An unknown name (the library's "primitive") is the safe class: grounded and still. So is an installed model whose
category the table does not know.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.formats.scene3d.blender_side.kits.quadruped_species import SPECIES_KEYS
from engine.formats.scene3d.library import ITEMS


@dataclass(frozen=True)
class Capability:
    motions: frozenset
    lives: str = "ground"
    container: bool = False
    water: bool = False
    support: bool = False

    def can(self, motion: str) -> bool:
        return motion in ("", "none", "stop") or motion in self.motions


def _c(motions: str, lives: str = "ground", **flags) -> Capability:
    return Capability(frozenset(motions.split()) | {"none"}, lives, **flags)


# the classes: what a kind of thing can do (the only place motions are granted)
CLASSES: dict[str, Capability] = {
    "water_container": _c("", container=True, water=True),
    "container": _c("", container=True),
    "furniture": _c("rotate", support=True),
    "wall_thing": _c("", lives="wall"),
    "tableware": _c("rotate path orbit bob fall sway", support=True),
    "toy": _c("rotate path orbit bob fall sway", support=True),
    "fish": _c("swim rotate orbit drift bob", lives="water"),
    "amphibian": _c("swim walk run path orbit rotate sway fall bob drift graze drink look"),
    "land_animal": _c("swim walk run path orbit rotate sway fall graze drink look sit"),
    "flier": _c("fly walk path orbit drift bob fall sway rotate look", lives="air"),
    "person": _c("walk run drive ride path orbit rotate sway drink look"),
    "plant": _c("sway rotate"),
    "rock": _c("rotate fall path", support=True),
    "building": _c(""),
    "street_thing": _c(""),
    "land_vehicle": _c("drive ride path orbit rotate"),
    "boat": _c("drive drift bob sway rotate path orbit", lives="surface"),
    "aircraft": _c("fly drift orbit rotate bob", lives="air"),
    "balloon": _c("fly drift bob orbit rotate sway", lives="air"),
    "sky": _c("drift fly bob rotate", lives="air"),
    "space": _c("rotate orbit drift fly bob", lives="air"),
    "unknown": _c(""),                                   # the safe class: grounded and still
}

# every library item -> its class (a test checks the table covers ITEMS exactly)
ITEM_CLASS: dict[str, str] = {
    "fishbowl": "water_container", "aquarium": "water_container",
    "vase": "container", "glass": "container", "jar": "container", "bowl": "container",
    "bottle": "tableware", "cup": "tableware", "plate": "tableware", "candle": "tableware",
    "table_round": "furniture", "table": "furniture", "chair": "furniture", "armchair": "furniture",
    "sofa": "furniture", "bed": "furniture", "shelf": "furniture", "cabinet": "furniture", "rug": "furniture",
    "lamp_floor": "furniture", "lamp": "furniture", "tv": "furniture", "piano": "furniture", "bench": "furniture",
    "painting": "wall_thing", "clock": "wall_thing",
    "goldfish": "fish", "fish": "fish", "shark": "fish", "dolphin": "fish", "whale": "fish", "manta_ray": "fish",
    "turtle": "amphibian", "duck": "amphibian",
    "gull": "flier", "bird": "flier", "butterfly": "flier",
    "cat": "land_animal", "dog": "land_animal", "horse": "land_animal", "cow": "land_animal",
    "sheep": "land_animal", "pig": "land_animal", "llama": "land_animal", "zebra": "land_animal",
    "rabbit": "land_animal",
    "runner": "person", "cyclist": "person", "walker": "person", "mannequin": "person",
    "tree": "plant", "pine": "plant", "palm": "plant", "bush": "plant", "plant": "plant", "flower": "plant",
    "grass": "plant", "mushroom": "plant", "rock": "rock", "cloud": "sky",
    "house": "building", "tower": "building", "fence": "street_thing", "streetlight": "street_thing",
    "car": "land_vehicle", "truck": "land_vehicle", "bus": "land_vehicle", "bicycle": "land_vehicle",
    "boat": "boat", "plane": "aircraft", "rocket": "aircraft", "hot_air_balloon": "aircraft", "balloon": "balloon",
    "planet": "space", "moon": "space", "star": "space",
    "ball": "toy", "box": "toy", "book": "toy", "apple": "toy", "fruit": "toy", "sphere": "toy", "cylinder": "toy",
    "cone": "toy", "pyramid": "toy", "torus": "toy",
    "primitive": "unknown",
    # every four-legged animal of the procedural rig (library._rig_items: lions, foxes, deer, mice...)
    **{key: "land_animal" for key in SPECIES_KEYS},
}

# an installed model standing in for a name the library does not know: its Poly Haven category or Quaternius pack
ASSET_CLASS: dict[str, str] = {
    "furniture": "furniture", "seating": "furniture", "table": "furniture", "shelves": "furniture",
    "bed": "furniture", "plants": "plant", "trees": "plant", "flowers": "plant", "potted plants": "plant",
    "grass": "plant", "ground cover": "plant", "rocks": "rock", "buildings": "building", "structures": "building",
    "ships": "boat", "quaternius_cars": "land_vehicle", "farm_buildings": "building",
}


def capability(key: str, asset: dict | None = None) -> Capability:
    """The class of a library item; for an unknown name, the class of the model standing in for it, else UNKNOWN."""
    name = ITEM_CLASS.get(key, "unknown")
    if name == "unknown" and asset:
        for word in [str(asset.get("pack") or "")] + [str(c).lower() for c in asset.get("categories") or ()]:
            if word in ASSET_CLASS:
                name = ASSET_CLASS[word]
                break
    return CLASSES[name]


def can_do(key: str, motion: str, asset: dict | None = None) -> bool:
    """Whether the thing can move so ("none" always)."""
    return capability(key, asset).can(motion)


for _key in ITEMS:
    assert _key in ITEM_CLASS, f"capabilities: no class for the library item {_key!r}"
