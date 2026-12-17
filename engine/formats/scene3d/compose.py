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

The plan keeps room for a later step that lets the model add its own Blender code, checked on a preview: an object
may carry {"source": "snippet", "snippet": id} and the plan a "snippets" table; the objects kit refuses them today
(a primitive stands in, with a note), so the contract is fixed before the feature exists.
"""

from __future__ import annotations

import dataclasses
import math

from engine.formats.scene3d.assets import Index, load_index
from engine.formats.scene3d.capabilities import capability
from engine.formats.scene3d.assets_quaternius import WANTS, Shelf, clip_for, load_shelf
from engine.formats.scene3d.layout import Entry, Layout, Placed, Stage, place, stage_for
from engine.formats.scene3d.library import (FILL, ITEMS, STRAIGHT_OF, Resolved, canonical, family, item_color, match_item,
                                            normalise, resolve)
from engine.formats.scene3d.motions import ROAMING, motion_for, travels
from engine.formats.scene3d.spec import MAX_OBJECTS, OUTDOOR, SETTING_WORDS, SceneObject, SceneSpec
from engine.formats.scene3d.subject import face_camera, rim_view, toward_camera
from engine.formats.scene3d.tidy import tidy
from engine.formats.scene3d.validator import InvalidScene, frame_violation, subject_box, validate

# a light -> the time of day of the sky seen through a window (rooms) or overhead
WINDOW_TIME = {"window": "afternoon", "lamp": "night", "studio": "afternoon"}
# the sun's azimuth through a room's left window (from -X, a little from the back)
ROOM_SUN_AZIMUTH = 300.0
SMALL_HERO = 0.5                             # metres: a hero this small is framed with what holds it, whatever the shot
SMALL_VIEW = 8.0                             # a small roamer's view: at most this many body lengths (2 m at most)
UNDERWATER_CEILING = 7.5                     # under the setting kit's water surface (8 m)
WATER_SETTINGS = ("beach", "underwater")       # settings with water of their own (layout.Stage.water)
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


def _the_setting(name: str, kind: str) -> bool:
    """Whether an `of` names the setting itself ("in the room" in a room): no relation, and nothing to note."""
    text = "_".join(w for w in normalise(name).split() if w not in ("the", "a", "il", "la", "lo", "l"))
    return SETTING_WORDS.get(text, text) == kind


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
    if spec.environment.kind in WATER_SETTINGS or not spec.objects:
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


def _asset_for(index: Index | None, found: Resolved, name: str, seed: int,
               holds: frozenset = frozenset(), shelf: Shelf | None = None) -> tuple[dict | None, tuple, str]:
    """
    (asset for the plan or None, the size to use, a note): an installed model stands in for the builder. A library
    item takes only a model named like it (a cup is never a tea set tagged "cup") and of a size close to its own; a
    name the library does not know takes the best name or tag match. A material asked for must be in the model's
    name or tags (a "round wooden table" is never the marble coffee table: assets.MATERIAL_TAGS), else the builder
    draws it of that material. The procedural builder stays where the person asked for a colour or a material other
    than the item's own (the model has its own; a Quaternius car's paint or fish takes a colour), and where
    the layout needs its exact surfaces (holds: the relations other objects have with it): a seat's top, a
    container's inside, the room under a table. Poly Haven first, then the Quaternius packs (the only ones with
    animals: animated, they swim, walk and run).
    """
    if index is None and shelf is None:
        return None, found.size, ""
    item = ITEMS[found.key]
    made_of = found.material if found.material_asked else ""     # a model must be of the material asked
    if found.key == "primitive":
        pick = index.model([normalise(name)], seed, material=made_of) if index is not None else None
        if pick is None and shelf is not None:
            got = shelf.named(name, seed, made_of)
            if got is not None:
                return got[0].as_plan(), got[1], f"{name}: Quaternius model {got[0].id} (CC0)"
        if pick is None:
            return None, found.size, ""
        size = tuple(round(v, 4) for v in pick.dims) if pick.dims and all(v > 0 for v in pick.dims) else found.size
        return pick.as_plan(), size, f"{name}: Poly Haven model {pick.id} (CC0)"
    if "in" in holds or "under" in holds or ("on" in holds and item.top < 0.95) or item.inner or found.variant:
        return None, found.size, ""             # (a variant: blue fins, a double tail are the builder's)
    if found.material != item.material:
        return None, found.size, ""         # a material was asked for: the builder draws it so
    recoloured = found.color != item_color(found.key)
    # a round table is never a rectangular model: the shape asked (or the item's own) must be in its name or tags
    shape = found.shape or ("round" if found.key in STRAIGHT_OF else "")
    if index is not None and item.asset_ok and item.terms and not recoloured:
        pick = index.model(list(item.terms), seed, named_only=True, near=item.size, shape=shape, material=made_of)
        if pick is not None:
            size = found.size
            if pick.dims and all(v > 0 for v in pick.dims):
                scale = max(found.size) / max(item.size)
                size = tuple(round(v * scale, 4) for v in pick.dims)
            return pick.as_plan(), size, ""
    if shelf is None or shape:
        return None, found.size, ""
    asked = recoloured or found.color_asked
    takes = asked and bool(getattr(WANTS.get(found.key), "recolour", ""))
    if asked and not takes:
        return None, found.size, ""
    got = shelf.for_item(found.key, found.size, seed, name, found.color if takes else None, made_of)
    if got is None:
        return None, found.size, ""
    return got[0].as_plan(), got[1], ""


def _stage(spec: SceneSpec, resolved: list[Resolved], counts: list[int]) -> Stage:
    footprint = sum(found.size[0] * found.size[1] * count for found, count in zip(resolved, counts)
                    if ITEMS[found.key].group in FLOOR_GROUPS and not ITEMS[found.key].hang)
    return stage_for(spec.environment.kind, footprint)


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


def _said(obj, found: Resolved, entry: Entry, asset: dict | None) -> str:
    """One object of the summary: "1 goldfish (swim) in the fishbowl", "1 'zorblax' (a simple shape)"."""
    name = canonical(found.key)
    if found.key == "primitive":
        source = "Quaternius" if asset and asset.get("pack") == "quaternius" else "Poly Haven"
        name = f"{obj.name!r} (" + (f"{source} {asset['id']}" if asset else "a simple shape") + ")"
    text = f"{obj.count} {name}"
    if obj.motion != "none":
        text += f" ({obj.motion})"
    if entry.where and entry.of is not None:
        text += f" {entry.where.replace('_', ' ')} the {obj.of}"
    elif entry.where == "scattered":
        text += " scattered"
    return text


def compose_steps(spec: SceneSpec, assets_dir: str = "", room: str = "") -> tuple[list[dict], list[str], dict]:
    """
    The environment, object and camera steps of a composed scene, the notes, and a summary (setting, light, objects,
    hero) for the tool's answer. Actors, gulls and look are added by plan.build_plan as for the beach. room: the kind
    of room the request names (dressing.room_kind), "" for a living room.
    """
    spec, notes = tidy(spec)
    spec, more = water_for_swimmers(spec)
    notes += more
    env = spec.environment
    kind = env.kind
    index = load_index(assets_dir)
    shelf = load_shelf(assets_dir)
    resolved: list[Resolved] = []
    assets: list[dict | None] = []
    for number, obj in enumerate(spec.objects):
        found = resolve(obj.name, obj.color, obj.material, obj.size)
        found, swapped = _substitute(found, kind)
        holds = frozenset(other.where for other in spec.objects if other.of and other is not obj
                          and match_item(other.of)[0] == found.key)
        asset, size, note = _asset_for(index, found, obj.name, spec.seed + number, holds, shelf)
        said = [n for n in found.notes if not (asset and "not in the object library" in n)]
        notes += said + ([swapped] if swapped else []) + ([note] if note else [])
        if size != found.size:
            found = dataclasses.replace(found, size=size)
        resolved.append(found)
        assets.append(asset)
    entries = []
    for number, (obj, found) in enumerate(zip(spec.objects, resolved)):
        target = _entry_of(obj.of, resolved, spec.objects, number)
        if obj.of and target is None and not _the_setting(obj.of, kind):
            notes.append(f"{obj.name}: {obj.of!r} is not in the scene, placed freely")
        entries.append(Entry(index=number, key=found.key, size=found.size, count=obj.count,
                             where=obj.where if (target is not None or obj.where == "scattered") else "",
                             of=target, motion=obj.motion, water=_filled(number, found, spec, resolved)))
    stage = _stage(spec, resolved, [obj.count for obj in spec.objects])
    layout = place(stage, entries, spec.seed)
    notes += layout.notes
    motions = {p.id: motion_for(p, spec.objects[p.entry].motion, stage, layout, spec.seconds, spec.seed)
               for p in layout.placed}
    caps = {p.id: capability(p.key, _asset_info(index, assets[p.entry])) for p in layout.placed}
    notes += validate(stage, layout, motions, caps)
    instances = [_instance(p, resolved[p.entry], assets[p.entry], motions[p.id]) for p in layout.placed]
    face_camera(instances, toward_camera(spec.camera.shot, stage.view))     # the fish in front, the weed behind
    textures = _textures(index, kind, resolved, spec.seed)
    hdri = _hdri(index, spec, kind)
    lamps = sum(1 for item in instances if item.get("light"))
    steps = _environment_steps(spec, stage, textures, hdri, lamps)
    if instances:
        steps.append({"kit": "objects", "params": {
            "stage": stage.as_plan(), "objects": instances, "seconds": spec.seconds,
            "textures": {k: v for k, v in textures.items() if k in ("wood", "stone", "fabric")},
            "snippets": {}}})
    if kind == "room":                    # furniture and decor so the room reads as the room it is (dressing.py)
        from engine.formats.scene3d.dressing import apply as dress_room

        notes += dress_room(steps, stage, _windows(stage), layout.placed, spec.seed, spec.seconds, index, room,
                            motions)
    hero = _hero(spec, layout, motions)
    summary = {"setting": kind, "light": env.light or "", "objects": [
        _said(obj, found, entry, asset) for obj, found, entry, asset in zip(spec.objects, resolved, entries, assets)],
        "hero": hero.id if hero else "",
        "assets": sorted({a["id"] for a in assets if a} | {t["id"] for t in textures.values()}
                         | ({hdri["id"]} if hdri else set()))}
    if instances or kind not in OUTDOOR:
        shot = {**_shot(spec, stage, layout, hero, motions), **rim_view(instances, hero.id if hero else "")}
        steps.append({"kit": "shot", "params": _framed(shot, hero, motions)})
    return steps, notes, summary


def _asset_info(index: Index | None, asset: dict | None) -> dict | None:
    """The model standing in for an object, with its Poly Haven categories (capabilities.ASSET_CLASS reads them)."""
    if not asset:
        return None
    if index is not None and asset.get("pack") == "polyhaven":
        return {**asset, "categories": list((index.assets.get(asset["id"]) or {}).get("categories") or ())}
    return asset


def _framed(params: dict, hero: Placed | None, motions: dict) -> dict:
    """The shot whose frame holds its subject (validator.frame_violation): grown to it if not, else refused."""
    follow = bool(params.get("subject"))
    motion = motions.get(hero.id) if hero is not None else None
    if hero is None or not frame_violation(params["frame"], hero, motion, follow):
        return params
    body = subject_box(hero, motion, follow)
    frame = [round(v, 4) for v in _union([tuple(params["frame"]), tuple(body)])]
    params = {**params, "frame": frame, "size_m": round(max(0.05, _largest(frame)), 4)}
    problem = frame_violation(frame, hero, motion, follow)
    if problem:
        raise InvalidScene(problem)
    return params


def _instance(p: Placed, found: Resolved, asset: dict | None, motion: dict | None) -> dict:
    item = p.item
    data = {"id": p.id, "key": p.key, "size": list(p.size), "location": list(p.location), "yaw": p.yaw,
            "color": [round(c, 4) for c in found.color], "material": found.material, "relation": p.relation,
            "support": p.support, "snap": p.snap, "forward_deg": p.forward_deg,
            "source": "asset" if asset else "procedural"}
    if asset:
        data["asset"] = asset
        clip = clip_for(asset, motion, p.size) if asset.get("clips") else None
        if clip:
            data["asset"] = {**asset, "clip": clip}
    if found.variant and not asset:
        data["variant"] = found.variant         # a double tail, blue fins, spots (variants.py, lib_variants.py)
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


def _hero(spec: SceneSpec, layout: Layout, motions: dict) -> Placed | None:
    """The object the camera is about: the first one that moves somewhere, else the first that moves, else first."""
    firsts = [layout.of_entry(i)[0] for i in range(len(spec.objects)) if layout.of_entry(i)]
    for test in (lambda p: travels(motions[p.id]),
                 lambda p: motions[p.id] and motions[p.id]["kind"] in ROAMING + ("orbit", "fall"),
                 lambda p: p.item.group == "animal",
                 lambda p: p.item.group not in ("building", "sky", "plant")):
        found = next((p for p in firsts if test(p)), None)
        if found is not None:
            return found
    return firsts[0] if firsts else None


def _union(boxes) -> list[float]:
    boxes = list(boxes)
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), min(b[2] for b in boxes),
            max(b[3] for b in boxes), max(b[4] for b in boxes), max(b[5] for b in boxes)]


def _frame_box(hero: Placed, layout: Layout, join: bool = True) -> list[float]:
    """
    What a shot of the hero keeps in view. A small thing in a container: the container and a slab of the top it
    stands on (the goldfish's bowl and the table round it). A thing resting on something of comparable size (a cat on
    a sofa): all of it. Then what is placed relative to anything in view (the lamp by the sofa, the cup on the box
    next to the ball) and the free-standing objects of the scene join, while the view stays at most three times its
    first size (not when the camera follows the hero: it frames the hero alone); scattered things, the sky and the
    hero's own supports stay out.
    """
    boxes = [hero.box]
    inside = set()
    holder = layout.by_id(hero.support) if hero.support else None
    chain = set()
    if holder is not None and hero.relation == "in":
        boxes = [holder.box]
        inside.add(holder.id)
        chain.add(holder.id)
        holder = layout.by_id(holder.support) if holder.support else None
        slab = 0.15
    else:
        slab = 0.5 if holder is not None and _largest(hero.box) >= 0.25 * _largest(holder.box) else 0.15
    if holder is not None:
        chain.add(holder.id)
        x0, y0, z0, x1, y1, z1 = holder.box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if slab >= 0.5:
            boxes.append(holder.box)
            inside.add(holder.id)
        else:
            # the slab is at most a little wider than what stands on it: a long table does not shrink the bowl
            # and it lies round that thing, on the top
            reach = 0.6 * _largest(boxes[0])
            hx, hy = min((x1 - x0) * slab, reach), min((y1 - y0) * slab, reach)
            bx, by = (boxes[0][0] + boxes[0][3]) / 2, (boxes[0][1] + boxes[0][4]) / 2
            cx, cy = min(x1 - hx, max(x0 + hx, bx)), min(y1 - hy, max(y0 + hy, by))
            boxes.append((cx - hx, cy - hy, z1 - 0.02, cx + hx, cy + hy, z1))
    same = [p for p in layout.of_entry(hero.entry)] if hero.relation != "in" else [hero]
    boxes += [p.box for p in same]
    inside |= {p.id for p in same}
    frame = _union(boxes)
    limit = max(3.0 * _largest(frame), _largest(frame) + 1.2)
    for _ in range(3 if join else 0):
        grew = False
        for other in layout.placed:
            if other.id in inside or other.id in chain or other.relation == "scattered" or \
                    other.item.group in ("sky", "building"):
                continue
            related = other.ref in inside or other.support in inside or other.relation == ""
            if not related or (other.relation == "" and other.support in chain):
                continue
            grown = _union([frame, other.box])
            if _largest(grown) <= limit:
                frame, grew = grown, True
                inside.add(other.id)
        if not grew:
            break
    return [round(v, 4) for v in frame]


def _roam_box(motion: dict | None, hero: Placed) -> tuple | None:
    """
    The box a swimmer or flier wanders in (its region plus half its size, at most three times its own size about the
    region's middle: a shark in the open sea stays big enough to see), None when it does not roam.
    """
    if not motion or motion.get("kind") not in ROAMING or not motion.get("region"):
        return None
    region = motion["region"]
    w, d, h = hero.size
    reach = max(w, d) / 2
    if region.get("shape") == "box":
        (x0, y0, z0), (x1, y1, z1) = region["min"], region["max"]
    else:
        cx, cy = region["centre"][0], region["centre"][1]
        r = region["radius"]
        x0, y0, z0, x1, y1, z1 = cx - r, cy - r, region["zmin"], cx + r, cy + r, region["zmax"]
    low, high = (x0 - reach, y0 - reach, z0 - h / 2), (x1 + reach, y1 + reach, z1 + h / 2)
    size = max(w, d, h)
    half = max(3.0 * size, min(2.0, SMALL_VIEW * size)) / 2     # a goldfish is not lost in two metres of air
    mids = [(a + b) / 2 for a, b in zip(low, high)]
    return (*[max(a, m - half) for a, m in zip(low, mids)], *[min(b, m + half) for b, m in zip(high, mids)])


def _holders(hero: Placed, layout: Layout) -> list:
    """The boxes of what holds the hero, down to the floor (the bowl, the table under it)."""
    boxes, seen = [], set()
    holder = layout.by_id(hero.support) if hero.support else None
    while holder is not None and holder.id not in seen:
        seen.add(holder.id)
        boxes.append(holder.box)
        holder = layout.by_id(holder.support) if holder.support else None
    return boxes


def _within(box, around, size: float) -> list[float]:
    """The box cut to at most `size` on every side, about the middle of `around` (which it keeps whole)."""
    out = list(box)
    for axis in range(3):
        mid = (around[axis] + around[axis + 3]) / 2
        half = max(size / 2, (around[axis + 3] - around[axis]) / 2)
        out[axis], out[axis + 3] = max(box[axis], mid - half), min(box[axis + 3], mid + half)
    return out


def _largest(box) -> float:
    return max(box[3] - box[0], box[4] - box[1], box[5] - box[2])


def _focus_box(hero: Placed, layout: Layout, motions: dict) -> list[float] | None:
    """What a small hero's shot is about: the container it is in (the goldfish's bowl), or the hero itself when it
    stays where it is; None for a small thing that roams the room."""
    holder = layout.by_id(hero.support) if hero.support else None
    if hero.relation == "in" and holder is not None:
        return [round(v, 4) for v in holder.box]
    motion = motions.get(hero.id) or {}
    return None if motion.get("kind") in ROAMING else [round(v, 4) for v in hero.box]


def _shot(spec: SceneSpec, stage: Stage, layout: Layout, hero: Placed | None, motions: dict) -> dict:
    shot, move = spec.camera.shot, spec.camera.move
    follow = bool(hero is not None and travels(motions.get(hero.id)))
    if move == "auto":
        move = "orbit" if shot == "orbit" else ("follow" if follow else "push_in")
    scene_boxes = [p.box for p in layout.placed if p.item.group not in ("sky",)
                   and not (p.item.group == "building" and stage.outdoor)]
    if not scene_boxes:
        x0, y0, x1, y1 = stage.area
        scene_boxes = [(x0, y0, 0.0, x1, y1, 1.5)]
    frame = _frame_box(hero, layout, join=not follow) if hero is not None else _union(scene_boxes)
    roam = _roam_box(motions.get(hero.id), hero) if hero is not None and hero.relation != "in" else None
    if roam is not None:                    # a shark wandering the sea stays in view, not only where it starts
        frame = [round(v, 4) for v in _union([tuple(frame), roam])]
    if shot in ("wide", "aerial") and scene_boxes:
        if hero is not None and max(hero.size) < SMALL_HERO:  # a goldfish: its bowl and the table, not the room
            wide = _union([tuple(frame)] + _holders(hero, layout))
            frame = [round(v, 4) for v in _within(wide, frame, 1.5 * _largest(frame))]
        else:
            frame = [round(v, 4) for v in _union(scene_boxes + [tuple(frame)])]
    params = {"shot": shot, "move": move, "subject": hero.id if (hero is not None and follow) else "",
              "frame": frame, "outdoor": stage.outdoor, "kind": stage.kind,
              "speed_mps": round(float((motions.get(hero.id) or {}).get("speed", 0.0)) if hero else 0.0, 3)}
    if stage.view != 1:
        params["view"] = stage.view
    if stage.walls and stage.kind == "room":
        params["walls"] = list(stage.walls)
        params["ceiling"] = stage.ceiling
    elif stage.kind == "underwater" and stage.water:    # the camera stays in the water, under the surface (z 8)
        x0, y0, _z0, x1, y1, _z1 = stage.water
        params["walls"], params["ceiling"] = [x0 - 8.0, y0 - 8.0, x1 + 8.0, y1 + 8.0], UNDERWATER_CEILING
    size = max(frame[3] - frame[0], frame[4] - frame[1], frame[5] - frame[2])
    params["size_m"] = round(max(0.05, size), 4)
    small = hero is not None and max(hero.size) < SMALL_HERO
    params["lens_mm"] = 50.0 if size < 0.6 or small else (40.0 if size < 4 else 32.0)
    focus = _focus_box(hero, layout, motions) if small and not follow else None
    if focus:                       # the director's framing: the camera comes close on it (blender_side framing.py)
        params["focus"] = focus
    if math.isnan(params["size_m"]):
        params["size_m"] = 1.0
    return params
