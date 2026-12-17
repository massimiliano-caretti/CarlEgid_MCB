"""
The general composer's landscapes and sequences (pure Python): what compose.compose_steps adds for an open landscape
(forest, lake, mountains, hills, river: landscape.py) and for a thing that does several actions over time
(sequence.py).

    features_of(spec) -> tuple | None          the landscape's features, None when the scene is no landscape
    lake_for_water(spec, features) -> (spec, features, notes)   a lake when a swimmer or a boat needs water
    absorb(spec, features) -> (spec, notes)    trees asked with nothing else to do join the forest
    timelines(spec, resolved, assets, keys) -> {entry: [Step]}   each sequence timed, its travels at a pace its legs
                                                                 can keep (assets_quaternius.matched_speed)
    hero_of(timelines) -> entry | None         whose route the landscape is laid out round (the first that travels)
    land_for(features, timelines, seed) -> Land                   the landscape round the hero's route
    sequence_motion(placed, steps, land, hero, seed, base) -> dict    the motion parameters (kind "sequence")
    plan_motions(spec, stage, layout, lines, land, motion_for) -> {id: motion}    sequences and the others
    landscape_step(spec, land, layout, motions, index, shelf, engine) -> dict   the landscape kit's step (plants placed)
"""

from __future__ import annotations

import dataclasses
import math
import random

from engine.formats.scene3d import sequence as seq
from engine.formats.scene3d.library import ITEMS, match_item
from engine.formats.scene3d.motions import RUN_FACTOR
from engine.formats.scene3d.spec import FEATURES, SceneSpec

TREE_KEYS = ("tree", "pine", "palm")
# the installed models each kind of plant takes, best first: (pack, id prefix or exact id); several variants each
FLORA = {
    "trees": (("polyhaven", "fir_sapling_medium"),),            # young firs' crowns on bare trunks: mature firs
    "broadleaves": (("polyhaven", "tree_small_02"),),
    "saplings": (("polyhaven", "fir_sapling"), ("polyhaven", "pine_sapling_small")),
    "far_trees": (("polyhaven", "fir_sapling_medium"), ("quaternius", "quaternius_stylized_nature/Pine_")),  # the same
    "shrubs": (("polyhaven", "shrub_04"), ("polyhaven", "shrub_03"), ("polyhaven", "nettle_plant")),
    "ferns": (("polyhaven", "fern_02"), ("quaternius", "quaternius_stylized_nature/Fern_1")),
    "deadwood": (("polyhaven", "tree_stump_01"), ("polyhaven", "tree_stump_02"), ("polyhaven", "dead_tree_trunk"),
                 ("polyhaven", "dead_tree_trunk_02")),
    "grass": (("polyhaven", "grass_medium_01"), ("polyhaven", "grass_medium_02")),
    "rocks": (("polyhaven", "rock_moss_set_01"), ("polyhaven", "rock_moss_set_02"), ("polyhaven", "boulder_01")),
    "pebbles": (("polyhaven", "rock_07"), ("polyhaven", "rock_09"),
                ("quaternius", "quaternius_stylized_nature/Pebble_Round_")),
    "reeds": (("polyhaven", "grass_medium_02"), ("polyhaven", "grass_medium_01")),
}
# how the Blender side shapes each kind (blender_side/kits/landscape_flora.py): "crown" makes mature trees of young
# ones (the crown's share of the height, one variant each), "real" keeps a model's own size (the point's size is a
# factor), "slender" narrows a clump (tall grass at the water's edge reads as reeds)
# far trees keep the model's whole shape: a wood's edge is branched to the ground (cut crowns there read as a fence
# of poles across the water), and the uncut meshes cost nothing to build
FORMS = {"trees": {"crown": [0.42, 0.58]}, "shrubs": {"real": True},
         "deadwood": {"real": True}, "pebbles": {"real": True}, "reeds": {"slender": 0.4}}
# the ground's textures by zone: Poly Haven texture sets, best first (and the trunks' bark)
GROUND = {"grass": ("leafy_grass", "grass_ground", "sparse_grass"),
          "forest": ("forrest_ground_01", "leaves_forest_ground", "forest_leaves_02"),
          "rock": ("gray_rocks", "mossy_rock", "rocky_terrain", "cliff_side"),
          "shore": ("pebbles", "clean_pebbles", "gravel"),
          "bark": ("pine_bark", "bark_brown_02", "bark_brown_01")}
MAPS = ("diffuse", "normal", "rough", "ao", "displacement")


def features_of(spec: SceneSpec) -> tuple | None:
    """The landscape's features (the kind's own first), None for a scene that is no landscape (a bare meadow is the
    meadow as before)."""
    env = spec.environment
    features = tuple(getattr(env, "features", ()) or ())
    if env.kind in FEATURES:
        return tuple(dict.fromkeys((env.kind, *features)))
    if env.kind == "meadow" and features:
        return features
    return None


def lake_for_water(spec: SceneSpec, features: tuple) -> tuple[SceneSpec, tuple, list[str]]:
    """A landscape with no water gets a lake when something in it needs water (a swimmer, a boat) and is not in a
    container: the fish of a forest scene swims in a lake, not in a bowl on the grass."""
    if {"lake", "river"} & set(features):
        return spec, features, []
    needs = []
    for obj in spec.objects:
        key = match_item(obj.name)[0]
        item = ITEMS.get(key) if key else None
        if item is None or obj.where == "in":
            continue
        floats = item.floats and item.group != "space"
        if obj.motion == "swim" or floats or (obj.motion == "none" and item.idle == "swim"):
            needs.append(obj.name)
    if not needs:
        return spec, features, []
    features = (*features, "lake")
    env = dataclasses.replace(spec.environment, features=tuple(dict.fromkeys((*spec.environment.features, "lake"))))
    return dataclasses.replace(spec, environment=env), features, [f"a lake added for the water of: {', '.join(needs)}"]


def absorb(spec: SceneSpec, features: tuple) -> tuple[SceneSpec, list[str]]:
    """Trees asked with no relation, no sequence and only a sway are the forest's when the landscape has one."""
    if "forest" not in features:
        return spec, []
    kept, notes = [], []
    for obj in spec.objects:
        key = match_item(obj.name)[0]
        if key in TREE_KEYS and obj.where in ("", "scattered") and not obj.sequence and obj.motion in ("none", "sway"):
            notes.append(f"{obj.name}: part of the forest")
            continue
        kept.append(obj)
    return dataclasses.replace(spec, objects=tuple(kept)), notes


def timelines(spec: SceneSpec, resolved, assets, matched_speed) -> dict:
    """{entry index: [Step]} for every object with a sequence (module docstring)."""
    out = {}
    for index, (obj, found) in enumerate(zip(spec.objects, resolved)):
        if not obj.sequence:
            continue
        item = ITEMS[found.key]
        ratio = max(found.size) / max(item.size)
        base = item.speed * (ratio ** 0.5 if item.group in ("animal", "person") else 1.0)

        def speed_of(action, base=base, asset=assets[index], size=found.size):
            wanted = base * (RUN_FACTOR if action == "run" else 1.0)
            return matched_speed(asset, action, size, wanted)

        steps = seq.timeline(obj.sequence, spec.seconds, speed_of)
        if steps:
            out[index] = steps
    return out


def hero_of(lines: dict) -> int | None:
    """The first object whose sequence travels: the landscape's route is its path."""
    return next((index for index in sorted(lines) if seq.length(lines[index]) > 1.0), None)


def land_for(features: tuple, lines: dict, seed: int):
    """The landscape laid out round the hero's sequence (landscape.plan_land)."""
    from engine.formats.scene3d.landscape import plan_land

    hero = hero_of(lines)
    return plan_land(features, lines[hero] if hero is not None else None, seed)


def sequence_motion(placed, steps, land, hero: bool, seed: int, base: dict | None = None) -> dict:
    """
    The motion of a sequence: along the landscape's route for the hero (its places are the route's zones); else the
    path its first travel would take (motions.motion_for: a loop indoors or on a table, gone round as often as the
    distance needs), else a line along +X that ends where the thing was placed; the timed acts and the speed profile
    with it.
    """
    rng = random.Random(f"{seed}:{placed.id}:motion")
    w, d, h = placed.size
    x, y, z = placed.location
    total = seq.length(steps)
    loop = False
    if hero and land is not None and land.route:
        path = [[px, py, z + h / 2] for px, py in land.route]
    elif base and base.get("loop") and base.get("path"):
        path, loop = [list(point) for point in base["path"]], True
    elif total > 0.05:
        path = [[x - total, y, z + h / 2], [x, y, z + h / 2]]
    else:
        path = [[x, y, z + h / 2], [x + 0.001, y, z + h / 2]]
    from engine.formats.scene3d.layout import forward_deg

    return {"kind": "sequence", "forward_deg": forward_deg(placed.item), "phase": rng.uniform(0, 2 * math.pi),
            "speed": max(s.speed for s in steps), "start": list(path[0]), "snap": placed.snap, "path": path,
            "loop": loop, **seq.as_plan(steps)}


def plan_motions(spec: SceneSpec, stage, layout, lines: dict, land, motion_for) -> dict:
    """{placed id: motion}: a sequence for the objects that have one (the hero's along the route), else motion_for."""
    hero = hero_of(lines)
    first = layout.of_entry(hero)[0] if hero is not None and layout.of_entry(hero) else None
    if land is not None and first is not None:
        land.end_at(first.location[0], first.location[1])        # the route ends where the hero stands
    out = {}
    for p in layout.placed:
        steps = lines.get(p.entry)
        if not steps:
            out[p.id] = motion_for(p, spec.objects[p.entry].motion, stage, layout, spec.seconds, spec.seed)
            continue
        travel = next((s.action for s in steps if s.travel), "")
        base = motion_for(p, travel, stage, layout, spec.seconds, spec.seed) if travel else None
        out[p.id] = sequence_motion(p, steps, land, p is first, spec.seed, base)
    return out


def landscape_step(spec: SceneSpec, land, layout, motions: dict, index, shelf, engine: str = "cycles") -> dict:
    """The landscape kit's step for the placed scene: its plants and rocks kept off the objects and their paths (fewer
    trees for EEVEE, which draws every triangle of every instance)."""
    from engine.formats.scene3d.forest import flora

    boxes = [p.box for p in layout.placed]
    paths = [m["path"] for m in motions.values() if m and m.get("path")]
    plants = flora(land, boxes, paths, spec.seed, spec.quality, engine)
    sky = spec.environment.sky
    return step(land, plants, flora_assets(index, shelf), ground_textures(index), spec.environment.light,
                sky.time_of_day)


def flora_assets(index, shelf) -> dict:
    """{kind: [pick as plan]} of the installed models for each kind of plant (module FLORA): the first pack that has
    any (the Poly Haven firs, else the Quaternius pines); {} without assets."""
    out: dict = {}
    for kind, wanted in FLORA.items():
        picks = []
        for pack, ident in wanted:
            if picks and picks[-1]["pack"] != pack:
                break
            if pack == "polyhaven" and index is not None:
                asset = index.assets.get(ident)
                if isinstance(asset, dict) and (asset.get("files") or {}).get("gltf"):
                    picks.append({"pack": "polyhaven", "id": ident, "files": {"gltf": asset["files"]["gltf"]}})
            elif pack == "quaternius" and shelf is not None:
                for model in sorted(shelf.models, key=lambda m: str(m.get("id"))):
                    if str(model.get("id", "")).startswith(ident) and model.get("format") in ("gltf", "glb"):
                        picks.append({"pack": "quaternius", "id": model["id"], "files": {"gltf": model["file"]}})
        if picks:
            out[kind] = picks
    return out


def ground_textures(index) -> dict:
    """The ground's PBR textures by zone (Poly Haven, the first of GROUND installed), {} without the index."""
    if index is None:
        return {}
    out = {}
    for zone, names in GROUND.items():
        for name in names:
            files = {k: v for k, v in ((index.assets.get(name) or {}).get("files") or {}).items()
                     if k in MAPS and isinstance(v, str)}
            if "diffuse" in files:
                out[zone] = {"pack": "polyhaven", "id": name, "kind": "texture", "files": dict(sorted(files.items()))}
                break
    return out


def step(land, flora: dict, picks: dict, textures: dict, light: str, time_of_day: str) -> dict:
    """The landscape kit's step: the land's zones, its plants and rocks, their models and the ground's textures."""
    return {"kit": "landscape", "params": {**land.as_plan(), "flora": flora, "assets": picks, "textures": textures,
                                           "forms": {k: v for k, v in FORMS.items() if k in flora},
                                           "light": light, "time_of_day": time_of_day, "seed": land.seed}}
