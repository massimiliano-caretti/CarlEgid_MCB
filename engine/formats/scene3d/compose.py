"""
The general scene composer, engine side: a spec with a setting, a light, objects and a camera move becomes the plan's
steps (engine/formats/scene3d/plan.py calls compose_steps). Pure Python and deterministic for a seed.

    spec -> tidy.tidy (compound names split, motions to what can do them) -> water_for_swimmers
    names -> library.resolve (multilingual, never fails) -> installed asset or procedural builder (assets.py: Poly
          Haven; assets_quaternius.py: Quaternius animated animals, nature, cars, buildings)
          -> layout.place (relations, no floating, no intersections) -> motions.motion_for (parameters)
          -> validator.validate (the physical invariants on every frame, from capabilities.py: repaired, else the
             scene is refused with InvalidScene), then the camera: its subject inside its frame
          -> steps: setting | beach+ocean+sky, sky (outdoors, the view out of a window), lighting, objects,
                    actors, gulls, shot (the composer's camera) or camera (no objects), look

An object the library does not know and no installed asset stands in for may have been built by Blender code the
model wrote (object_build.py, scene3d.object_code): `snippets` maps its normalised name to that object
({"id", "size", "path", "sha256"}); it then keeps its own real size, carries {"source": "snippet", "snippet": id},
and the objects step's "snippets" table tells the objects kit which checked mesh to load.
"""

from __future__ import annotations

import dataclasses

from engine.formats.scene3d.animals import fur_colour, rig_entry, rigged, wants_statue
from engine.formats.scene3d.assets import Index, load_index
from engine.formats.scene3d.capabilities import capability
from engine.formats.scene3d.asset_pick import asset_for as _asset_for
from engine.formats.scene3d.assets_quaternius import acts_for, clip_for, load_shelf, matched_speed
from engine.formats.scene3d.assets_user import load_library
from engine.formats.scene3d.layout import Entry, Placed, Stage, place, stage_for
from engine.formats.scene3d.library import (FILL, ITEMS, Resolved, canonical, family, match_item,
                                            normalise, resolve)
from engine.formats.scene3d.motions import motion_for
from engine.formats.scene3d.spec import MAX_OBJECTS, OUTDOOR, SETTING_WORDS, SceneObject, SceneSpec
from engine.formats.scene3d.subject import face_camera, rim_view, toward_camera
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.compose_landscape import (absorb, features_of, lake_for_water, land_for, landscape_step,
                                                       plan_motions, timelines)
from engine.formats.scene3d.compose_shot import framed, hero as hero_of, shot as shot_of
from engine.formats.scene3d.validator import validate

# a light -> the time of day of the sky seen through a window (rooms) or overhead
WINDOW_TIME = {"window": "afternoon", "lamp": "night", "studio": "afternoon"}
# the sun's azimuth through a room's left window (from -X, a little from the back)
ROOM_SUN_AZIMUTH = 300.0
WATER_SETTINGS = ("beach", "underwater")       # settings with water of their own (layout.Stage.water)
MOUNTAIN_AIR_M = 28000.0                        # the haze's visibility round mountains (sky kit: 4200 m otherwise)
FLOOR_GROUPS = ("furniture", "vehicle", "building", "plant", "nature", "thing", "person", "container", "animal")


def _entry_of(name: str, resolved: list[Resolved], spec_objects, me: int) -> int | None:
    """The entry an `of` name points at: the same written name, else the same library item, else a word in common."""
    if not name:
        return None
    text = normalise(name)
    for index, obj in enumerate(spec_objects):
        if index != me and normalise(obj.name) == text:
            return index
    key, _ = match_item(name)
    for index, found in enumerate(resolved):
        if index != me and key and found.key == key:
            return index
    words = set(text.split())
    for index, obj in enumerate(spec_objects):
        if index != me and words & set(normalise(obj.name).split()):
            return index
    for index, found in enumerate(resolved):              # "in the aquarium" when the scene has a fishbowl
        if index != me and key and family(found.key) == family(key):
            return index
    return None


def _the_setting(name: str, kind: str, features: tuple = ()) -> bool:
    """Whether an `of` names the setting itself ("in the room" in a room, "by the lake" by a landscape's lake)."""
    text = "_".join(w for w in normalise(name).split() if w not in ("the", "a", "il", "la", "lo", "l"))
    return SETTING_WORDS.get(text, text) in (kind, *features)


def _swims(obj: SceneObject, key: str) -> bool:
    item = ITEMS[key] if key else None
    return obj.motion == "swim" or (obj.motion == "none" and item is not None and item.idle == "swim")


def _container(name: str) -> bool:
    key = match_item(name)[0] if name else ""
    return bool(key and ITEMS[key].inner)


def water_for_swimmers(spec: SceneSpec) -> tuple[SceneSpec, list[str]]:
    """
    A swimmer where there is no sea goes into the water of the scene: the bowl or tank asked for, else a fishbowl
    (an aquarium for a fish too big for it) that is added. The bowl stands where the swimmer was put (the goldfish "on
    the table": its bowl on the table), else on a table of the scene, else on a small round table added in a room or
    a studio, else on the ground. A swimmer already in a container (a glass, a vase) stays there.
    """
    wet = set(features_of(spec) or ()) & {"lake", "river"}          # a landscape's lake or river is their water
    if spec.environment.kind in WATER_SETTINGS or wet or not spec.objects:
        return spec, []
    objects = list(spec.objects)
    keys = [match_item(obj.name)[0] for obj in objects]
    holders = [i for i, key in enumerate(keys) if key and ITEMS[key].inner and ITEMS[key].water]
    dry = [i for i, (obj, key) in enumerate(zip(objects, keys)) if key and _swims(obj, key) and i not in holders
           and not (obj.where == "in" and _container(obj.of))]
    if not dry:
        return spec, []
    notes: list[str] = []
    if holders:
        tank = holders[0]
    else:
        if len(objects) >= MAX_OBJECTS:
            return spec, ["a swimmer with no water: no room for a bowl in the scene"]
        big = max(max(ITEMS[keys[i]].size) for i in dry) > 0.6 * max(ITEMS["fishbowl"].size)
        name = "aquarium" if big else "fishbowl"
        placed = next(((objects[i].where, objects[i].of) for i in dry if objects[i].where not in ("", "in")
                       and objects[i].of), None)
        tables = [i for i, key in enumerate(keys) if key and family(key) == "table"]
        added = [name]
        if placed is None and tables:
            placed = ("on", objects[tables[0]].name)
        elif placed is None and spec.environment.kind in ("room", "studio") and len(objects) + 2 <= MAX_OBJECTS:
            placed = ("on", "small round table")
            objects.append(SceneObject(name="small round table"))
            keys.append("table_round")
            added.append("small round table")
        where, of = placed or ("", "")
        objects.append(SceneObject(name=name, where=where, of=of))
        keys.append(name)
        tank = len(objects) - 1
        notes.append(f"added for the swimmer's water: {', '.join(added)}")
    for i in dry:
        objects[i] = dataclasses.replace(objects[i], where="in", of=objects[tank].name)
        notes.append(f"{keys[i]}: put in the {keys[tank]} (it needs water)")
    return dataclasses.replace(spec, objects=tuple(objects)), notes


def _filled(number: int, found: Resolved, spec: SceneSpec, resolved: list[Resolved]) -> float:
    """
    A container's water when its item has none of its own: what the name asks ("un vaso con acqua"), or enough for
    a swimmer put in it (a goldfish in a glass swims in water, never in air).
    """
    item = ITEMS[found.key]
    if not item.inner or item.water:
        return 0.0
    if found.water:
        return found.water
    for index, obj in enumerate(spec.objects):
        if index == number or obj.where != "in":
            continue
        key = match_item(obj.name)[0]
        if key and _swims(obj, key) and _entry_of(obj.of, resolved, spec.objects, index) == number:
            return FILL
    return 0.0


def _footprint(resolved: list[Resolved], counts: list[int]) -> float:
    """The ground (m^2) what stands on the floor or the ground takes."""
    return sum(found.size[0] * found.size[1] * count for found, count in zip(resolved, counts)
               if ITEMS[found.key].group in FLOOR_GROUPS and not ITEMS[found.key].hang)


def _stage(spec: SceneSpec, resolved: list[Resolved], counts: list[int]) -> Stage:
    return stage_for(spec.environment.kind, _footprint(resolved, counts))


def _substitute(found: Resolved, kind: str) -> tuple[Resolved, str]:
    """A kit item (gulls, MakeHuman people) where its kit cannot draw it: a small bird, a faceless mannequin."""
    item = ITEMS[found.key]
    if not item.kit:
        return found, ""
    other = "bird" if item.kit == "gulls" else "mannequin"
    swapped = resolve(other, material=found.material)
    note = f"{found.key} in a {kind} drawn as a {other}"
    return dataclasses.replace(swapped, color=found.color if found.key != "gull" else swapped.color,
                               matched=found.matched, notes=found.notes, color_asked=found.color_asked,
                               variant=found.variant), note


def _said(obj, found: Resolved, entry: Entry, asset: dict | None, coded: dict | None = None) -> str:
    """One object of the summary: "1 goldfish (swim) in the fishbowl", "1 'zorblax' (a simple shape)"."""
    name = canonical(found.key)
    if coded:
        name = f"{obj.name!r} (generated code)"
    elif found.key == "primitive":
        source = {"quaternius": "Quaternius", "user": "your library"}.get((asset or {}).get("pack"), "Poly Haven")
        name = f"{obj.name!r} (" + (f"{source} {asset['id']}" if asset else "a simple shape") + ")"
    text = f"{obj.count} {name}"
    if obj.sequence:                              # what it does over time: "(run, then walk, then graze)"
        acts = [action for action, _place in obj.sequence]
        text += f" ({', then '.join(dict.fromkeys(acts))})"
    elif obj.motion != "none":
        text += f" ({obj.motion})"
    if entry.where and entry.of is not None:
        text += f" {entry.where.replace('_', ' ')} the {obj.of}"
    elif entry.where == "scattered":
        text += " scattered"
    return text


def _coded_size(coded: dict, asked: float) -> tuple[float, float, float]:
    """A generated object's size: its own real size, or scaled so its largest side is the size asked."""
    size = tuple(float(v) for v in coded["size"])
    factor = float(asked) / max(size) if asked and asked > 0 else 1.0
    return tuple(round(v * factor, 4) for v in size)


def compose_steps(spec: SceneSpec, assets_dir: str = "", room: str = "", library_dir: str = "",
                  engine: str = "cycles", snippets: dict | None = None) -> tuple[list[dict], list[str], dict]:
    """
    The environment, object and camera steps of a composed scene, the notes, and a summary (setting, light, objects,
    hero, and each object's source for fidelity.gaps) for the tool's answer. Actors, gulls and look are added by
    plan.build_plan as for the beach. room: the kind of room the request names (dressing.room_kind), "" for a
    living room. library_dir: the person's own downloaded assets (assets_user.py), preferred for their items.
    snippets: the objects built by code the model wrote, by normalised name (module docstring).
    """
    spec, notes = tidy(spec)
    features = features_of(spec)                         # an open landscape (compose_landscape.py), None otherwise
    if features:
        spec, features, more = lake_for_water(spec, features)
        notes += more
        spec, more = absorb(spec, features)
        notes += more
    spec, more = water_for_swimmers(spec)
    notes += more
    env = spec.environment
    kind = env.kind
    index = load_index(assets_dir)
    shelf, library = load_shelf(assets_dir), load_library(library_dir)
    resolved: list[Resolved] = []
    assets: list[dict | None] = []
    codes: list[dict | None] = []
    for number, obj in enumerate(spec.objects):
        found = resolve(obj.name, obj.color, obj.material, obj.size)
        found, swapped = _substitute(found, kind)
        holds = frozenset(other.where for other in spec.objects if other.of and other is not obj
                          and match_item(other.of)[0] == found.key)
        asset, size, note = _asset_for(index, found, obj.name, spec.seed + number, holds, shelf, library,
                                       still=obj.motion == "none" and not obj.sequence)
        coded = (snippets or {}).get(normalise(obj.name)) if found.key == "primitive" and not asset else None
        if coded:
            size = _coded_size(coded, obj.size)
        said = [n for n in found.notes if not ((asset or coded) and "not in the object library" in n)]
        notes += said + ([swapped] if swapped else []) + ([note] if note else [])
        codes.append(coded)
        if size != found.size:
            found = dataclasses.replace(found, size=size)
        resolved.append(found)
        assets.append(asset)
    entries = []
    for number, (obj, found) in enumerate(zip(spec.objects, resolved)):
        target = _entry_of(obj.of, resolved, spec.objects, number)
        if obj.of and target is None and not _the_setting(obj.of, kind, features or ()):
            notes.append(f"{obj.name}: {obj.of!r} is not in the scene, placed freely")
        entries.append(Entry(index=number, key=found.key, size=found.size, count=obj.count,
                             where=obj.where if (target is not None or obj.where == "scattered") else "",
                             of=target, motion=obj.motion, water=_filled(number, found, spec, resolved)))
    lines = timelines(spec, resolved, assets, matched_speed)      # what does several things over time
    land = None
    if features:
        land = land_for(features, lines, spec.seed)
        stage = land.stage(kind, _footprint(resolved, [obj.count for obj in spec.objects]))
    else:
        stage = _stage(spec, resolved, [obj.count for obj in spec.objects])
    layout = place(stage, entries, spec.seed)
    notes += layout.notes
    motions = plan_motions(spec, stage, layout, lines, land, motion_for)
    caps = {p.id: capability(p.key, _asset_info(index, assets[p.entry])) for p in layout.placed}
    notes += validate(stage, layout, motions, caps)
    instances = [_instance(p, resolved[p.entry], assets[p.entry], motions[p.id], spec.objects[p.entry].name,
                           codes[p.entry]) for p in layout.placed]
    face_camera(instances, toward_camera(spec.camera.shot, stage.view))     # the fish in front, the weed behind
    textures = _textures(index, kind, resolved, spec.seed)
    hdri = _hdri(index, spec, kind)
    lamps = sum(1 for item in instances if item.get("light"))
    steps = _environment_steps(spec, stage, textures, hdri, lamps)
    if land is not None:                                  # the landscape stands for the setting kit's ground
        steps[0] = landscape_step(spec, land, layout, motions, index, shelf, engine)
        for step in steps:                                # mountain air is clear: kilometres of visibility
            if step["kit"] == "sky" and land.mountains:
                step["params"]["visibility_m"] = round(MOUNTAIN_AIR_M * (1.0 - 0.45 * env.sky.clouds))
    if instances:
        steps.append({"kit": "objects", "params": {
            "stage": stage.as_plan(), "objects": instances, "seconds": spec.seconds,
            "textures": {k: v for k, v in textures.items() if k in ("wood", "stone", "fabric")},
            "snippets": {c["id"]: {"path": c["path"], "sha256": c["sha256"]} for c in codes if c}}})
    if kind == "room":                    # furniture and decor so the room reads as the room it is (dressing.py)
        from engine.formats.scene3d.dressing import apply as dress_room

        notes += dress_room(steps, stage, _windows(stage), layout.placed, spec.seed, spec.seconds, index, room,
                            motions)
    hero = hero_of(spec, layout, motions)
    sources = [{"name": obj.name, "key": found.key, "motion": obj.motion,       # fidelity.gaps reads them
                "asset": {"pack": a["pack"], "id": a["id"]} if a else None, **({"code": True} if c else {})}
               for obj, found, a, c in zip(spec.objects, resolved, assets, codes)]
    shown = [f for f in features or () if f != kind]
    summary = {"setting": kind + (f" with {', '.join(shown)}" if shown else ""), "light": env.light or "", "objects": [
        _said(obj, found, entry, asset, coded)
        for obj, found, entry, asset, coded in zip(spec.objects, resolved, entries, assets, codes)],
        "hero": hero.id if hero else "", "sources": sources,
        "assets": sorted({a["id"] for a in assets if a} | {t["id"] for t in textures.values()}
                         | ({hdri["id"]} if hdri else set()))}
    if instances or kind not in OUTDOOR:
        shot = {**shot_of(spec, stage, layout, hero, motions), **rim_view(instances, hero.id if hero else "")}
        steps.append({"kit": "shot", "params": framed(shot, hero, motions)})
    summary["guard"] = _guard(spec, kind, layout, hero)
    return steps, notes, summary


def _guard(spec: SceneSpec, kind: str, layout, hero) -> dict:
    """What Blender's guard keeps seen: the hero (its container when it is inside one, the hero then seen through
    it), else the people, else nothing but the horizon and the light (subject_guard.py)."""
    from engine.formats.scene3d.subject_guard import guard_for

    if hero is None:
        return guard_for(spec.camera.shot, kind, ["actors"] if spec.actors.groups else [], "the people")
    label = spec.objects[hero.entry].name if hero.entry < len(spec.objects) else hero.key
    holder = layout.by_id(hero.support) if hero.support else None
    if hero.relation == "in" and holder is not None:
        return guard_for(spec.camera.shot, kind, [holder.id], label, inside=hero.id)
    return guard_for(spec.camera.shot, kind, [hero.id], label, lives=capability(hero.key).lives)


def _asset_info(index: Index | None, asset: dict | None) -> dict | None:
    """The model standing in for an object, with its Poly Haven categories (capabilities.ASSET_CLASS reads them)."""
    if not asset:
        return None
    if index is not None and asset.get("pack") == "polyhaven":
        return {**asset, "categories": list((index.assets.get(asset["id"]) or {}).get("categories") or ())}
    return asset


def _instance(p: Placed, found: Resolved, asset: dict | None, motion: dict | None, name: str = "",
              coded: dict | None = None) -> dict:
    item = p.item
    data = {"id": p.id, "key": p.key, "size": list(p.size), "location": list(p.location), "yaw": p.yaw,
            "color": [round(c, 4) for c in found.color], "material": found.material, "relation": p.relation,
            "support": p.support, "snap": p.snap, "forward_deg": p.forward_deg,
            "source": "asset" if asset else "snippet" if coded else "procedural"}
    if coded:                                   # its own parts and colours; the colour asked goes on its main part
        data.update(snippet=coded["id"], color_asked=found.color_asked, material_asked=found.material_asked)
    if asset:
        data["asset"] = asset
        clip = None
        if asset.get("clips") and motion and motion["kind"] == "sequence":
            clip = acts_for(asset, motion, p.size)       # one clip per act, cross-faded
        elif asset.get("clips"):
            clip = clip_for(asset, motion, p.size)
        if clip:
            data["asset"] = {**asset, "clip": clip}
    if found.variant and not asset:
        data["variant"] = found.variant         # a double tail, blue fins, spots (variants.py, lib_variants.py)
    if not asset and rigged(p.key) and not wants_statue(name):
        data["rig"] = rig_entry(found)          # alive on its armature: gait, eyes, jaw, ears, tail (animals.py)
        if found.color_asked:
            data["color"] = [round(c, 4) for c in fur_colour(found.color)]
    if item.inner:
        from engine.formats.scene3d.layout import inner_region

        data["inner"] = inner_region(p)
    if p.water or item.water:
        data["water"] = p.water or item.water
    if item.light:
        data["light"] = round(item.light * (p.size[2] / item.size[2]) ** 2, 3)
    if motion:
        data["motion"] = motion
    return data


def _textures(index: Index | None, kind: str, resolved: list[Resolved], seed: int) -> dict:
    if index is None:
        return {}
    surfaces = {"room": ("floor_wood", "wall"), "road": ("road",), "street": ("road", "pavement", "brick"),
                "studio": (), "meadow": (), "beach": (), "space": (), "underwater": ()}.get(kind, ())
    wanted = list(surfaces) + sorted({found.material for found in resolved
                                       if found.material in ("wood", "stone", "fabric", "metal")})
    out = {}
    for surface in wanted:
        pick = index.texture(surface, seed)
        if pick is not None:
            out[surface] = pick.as_plan()
    return out


def _hdri(index: Index | None, spec: SceneSpec, kind: str) -> dict | None:
    if index is None or kind in ("beach", "space", "underwater"):
        return None
    light, setting = spec.environment.light, kind
    if kind == "room":          # the world is the view out of the windows: the sky of the hour, never an interior
        time_of_day = spec.environment.sky.time_of_day
        light = {"lamp": "night"}.get(light) or {"morning": "morning", "sunset": "sunset", "night": "night"}.get(
            time_of_day, "sun")
        setting = "meadow"
    pick = index.hdri(light, setting, spec.seed)
    return pick.as_plan() if pick else None


def _environment_steps(spec: SceneSpec, stage: Stage, textures: dict, hdri: dict | None,
                       lamps: int = 0) -> list[dict]:
    env = spec.environment
    kind = env.kind
    if kind == "beach":
        from engine.formats.scene3d.plan import STEPS

        return list(STEPS["beach"](spec))
    sky = env.sky
    steps = [{"kit": "setting", "params": {
        "kind": kind, "stage": stage.as_plan(), "light": env.light, "time_of_day": sky.time_of_day,
        "textures": {k: v for k, v in textures.items() if k in ("floor_wood", "wall", "road", "pavement", "brick")},
        **({"windows": _windows(stage)} if kind == "room" else {})}}]
    if kind in OUTDOOR or kind == "room":
        params = {"time_of_day": sky.time_of_day, "clouds": sky.clouds, "sun": sky.sun}
        if kind == "room":
            params.update(azimuth_deg=ROOM_SUN_AZIMUTH, interior=True)
        if hdri:
            params["hdri"] = hdri
        steps.append({"kit": "sky", "params": params})
    if kind not in OUTDOOR or env.light in ("night",):
        steps.append({"kit": "lighting", "params": {"kind": kind, "light": env.light, "stage": stage.as_plan(),
                                                    "time_of_day": sky.time_of_day, "lamps": lamps,
                                                    **({"windows": _windows(stage)} if kind == "room" else {}),
                                                    **({"hdri": hdri} if hdri and kind == "studio" else {})}})
    return steps


def _windows(stage: Stage) -> list[dict]:
    """A room's windows: a big one on the left wall (the light), a smaller one on the back wall (the view)."""
    x0, y0, x1, y1 = stage.walls
    return [{"wall": "left", "centre": [x0, round((y0 + y1) / 2 + 0.25 * (y1 - y0) / 2, 3), 1.55],
             "size": [1.4, 1.35]},
            {"wall": "back", "centre": [round(x0 + 0.22 * (x1 - x0), 3), y1, 1.6], "size": [1.0, 1.2]}]
