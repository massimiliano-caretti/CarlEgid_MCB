"""
The "actors" kit: runners, walkers and cyclists that move along the track (MakeHuman bodies, CC0 motion).

params (fixed contract, the plan writes it):
    {"groups": [{"kind": "runner" | "walker" | "cyclist", "count": 1..30, "pace": "easy" | "race",
                 "variety": 0..1}],
     "direction": 1 | -1,          # along the track (1) or against it (-1)
     "spread_m": 12.0}             # how long the pack is along the track (metres)

Track: ctx.paths["track"]; when no kit made one, the track is laid a few metres on the land side (+Y) of
ctx.path("shoreline") and registered as ctx.paths["track"] for the kits after this one (the camera).

Result: {"objects": [names], "focus": Empty following the group's centre, "bounds": [minx, miny, minz, maxx, maxy,
maxz] over the whole shot, "notes": [...], "timings": {...}, "gait": {...}, "people": n, "polygons": n}.

How (each step in its own module): people_catalog (who, seeded) -> motion_crowd (where, every frame, no overlap)
-> people (a few MPFB bodies, reused as linked copies) -> motion_cycles (a CC0 or procedural gait fitted to each
body and pace: no foot sliding) -> motion_blender (shared actions, per-person NLA time, path keys) -> bicycle.
"""

from __future__ import annotations

import os
import time

from .motion_crowd import GroupPlan, Path, plan_crowd
from .motion_gait import pace as pace_of
from .people_catalog import body_specs, person_specs

KIT = "actors"
ORDER = 40

KINDS = ("runner", "walker", "cyclist")
MAX_PER_GROUP = 30
MAX_PEOPLE = 60
TRACK_FROM_SHORE = 4.0                         # metres inland of the shoreline when the kit lays the track itself
FOCUS_HEIGHT = 1.1


def normalise(params: dict) -> tuple[dict, list[str]]:
    """The params made safe (types, ranges, defaults) and notes on what was changed."""
    notes = []
    groups = []
    total = 0
    for raw in (params.get("groups") or [{"kind": "runner", "count": 3}])[:6]:
        kind = str(raw.get("kind", "runner")).lower()
        if kind not in KINDS:
            notes.append(f"unknown actor kind {kind!r}: runner used")
            kind = "runner"
        count = max(1, min(MAX_PER_GROUP, int(raw.get("count", 3))))
        if total + count > MAX_PEOPLE:
            count = MAX_PEOPLE - total
            notes.append(f"at most {MAX_PEOPLE} actors in a scene: a {kind} group was cut to {count}")
        if count <= 0:
            continue
        total += count
        pace = str(raw.get("pace", "easy")).lower()
        groups.append({"kind": kind, "count": count, "pace": pace if pace in ("easy", "race") else "easy",
                       "variety": max(0.0, min(1.0, float(raw.get("variety", 0.5))))})
    direction = -1 if int(params.get("direction", 1)) < 0 else 1
    spread = max(2.0, min(80.0, float(params.get("spread_m", 12.0))))
    return {"groups": groups, "direction": direction, "spread_m": spread}, notes


def track_path(ctx) -> tuple[list, list[str]]:
    """The track to move along (and a note), laying it beside the shoreline when nobody made one."""
    if ctx.paths.get("track") and len(ctx.paths["track"]) >= 2:
        return ctx.paths["track"], []
    shore = Path(ctx.path("shoreline"))
    middle = shore.length / 2.0
    side = 1.0 if shore.at(middle, 1.0)[1] >= shore.at(middle, 0.0)[1] else -1.0
    track = shore.offset(side * TRACK_FROM_SHORE)
    ctx.paths["track"] = track
    made = "the shoreline" if ctx.paths.get("shoreline") else "a straight default line (no shoreline either)"
    return track, [f"track laid {TRACK_FROM_SHORE:.0f} m inland of {made}"]


def land_side(path: Path) -> int:
    middle = path.length / 2.0
    return 1 if path.at(middle, 1.0)[1] >= path.at(middle, 0.0)[1] else -1


def _bounds(tracks) -> list[float]:
    xs = [p[0] for t in tracks for p in t.positions]
    ys = [p[1] for t in tracks for p in t.positions]
    zs = [p[2] for t in tracks for p in t.positions]
    return [round(min(xs) - 0.6, 3), round(min(ys) - 0.6, 3), round(min(zs), 3),
            round(max(xs) + 0.6, 3), round(max(ys) + 0.6, 3), round(max(zs) + 2.0, 3)]


def build(ctx, params: dict) -> dict:
    started = time.perf_counter()
    spec, notes = normalise(params)
    timings: dict[str, float] = {}
    track, more = track_path(ctx)
    notes += more
    path = Path(track)
    rng = ctx.rng("actors")
    people, plans, bodies = [], [], []
    bibs: set[str] = set()
    for g, group in enumerate(spec["groups"]):
        group_rng = ctx.rng(f"actors:group{g}")
        templates = body_specs(group_rng, group["kind"], group["count"], group["variety"], ctx.quality,
                               prefix=f"g{g}")
        members = person_specs(group_rng, group["kind"], group["count"], group["variety"], group["pace"],
                               len(templates), first_index=sum(len(m) for m in people), bibs=bibs,
                               older={i for i, t in enumerate(templates) if t.macro["age"] > 0.8})
        speed = pace_of(group["kind"], group["pace"])[0]
        plans.append(GroupPlan(group["kind"], group["count"], [speed * m.speed_factor for m in members]))
        bodies.append(templates)
        people.append(members)
    flat = [m for members in people for m in members]
    tracks = plan_crowd(path, plans, ctx.frames, ctx.fps, spec["direction"], spec["spread_m"], rng, land_side(path))
    timings["plan"] = time.perf_counter() - started
    result = {"objects": [], "focus": "", "bounds": _bounds(tracks), "notes": notes, "timings": timings,
              "people": len(flat), "gait": {}, "polygons": 0}
    import bpy
    collection = bpy.data.collections.new("Actors")
    bpy.context.scene.collection.children.link(collection)
    result["focus"] = _focus(ctx, tracks, collection, result)
    try:
        from .people import mpfb
        mpfb()
    except RuntimeError as error:
        notes.append(f"no people drawn: {error}")
        return _finish(result, started)
    _populate(ctx, spec, bodies, people, tracks, collection, result)
    return _finish(result, started)


def _finish(result: dict, started: float) -> dict:
    result["timings"]["total"] = time.perf_counter() - started
    result["timings"] = {k: round(v, 3) for k, v in result["timings"].items()}
    return result


def _focus(ctx, tracks, collection, result) -> str:
    import bpy

    from .motion_blender import key_motion
    focus = bpy.data.objects.new("actors_focus", None)
    focus.empty_display_size = 0.5
    collection.objects.link(focus)
    centre = []
    for f in range(ctx.frames):
        points = [t.positions[f] for t in tracks]
        centre.append(tuple(sum(p[i] for p in points) / len(points) + (FOCUS_HEIGHT if i == 2 else 0.0)
                            for i in range(3)))
    key_motion(focus, ctx.frame_start, centre, [0.0] * len(centre), name="actors_focus.path")
    result["objects"].append(focus.name)
    return focus.name


def _populate(ctx, spec, bodies, people, tracks, collection, result) -> None:
    """Bodies, people, gaits, bikes: everything that needs MPFB."""
    import bpy

    from . import bicycle
    from . import bicycle_geometry as geo
    from .motion_blender import cycle_action, gait_times, key_motion, play, side_lean
    from .motion_cycles import find_library, gait_for
    from .motion_retarget import TargetRest
    from .people import add_bib, build_template, make_person
    timings, notes = result["timings"], result["notes"]
    cache_dir = os.path.join(ctx.job_dir, "cache", "textures")
    fps = float(ctx.fps)
    index = 0
    bike_cache: dict = {}
    poles: dict = {}
    _path, library_note = find_library(ctx.assets_dir)
    if any(g["kind"] != "cyclist" for g in spec["groups"]):
        notes.append(library_note)
        if _path is None:
            from ..missing import record

            record("motion", "quaternius_ual1", ctx.assets_dir, "a procedural gait", library_note)
    for group, templates, members in zip(spec["groups"], bodies, people):
        t0 = time.perf_counter()
        ctx.progress(f"actors: {len(templates)} bodies for {group['count']} {group['kind']}s")
        built = [build_template(body, ctx.quality, cache_dir, collection) for body in templates]
        timings[f"bodies_{group['kind']}"] = timings.get(f"bodies_{group['kind']}", 0.0) + time.perf_counter() - t0
        t0 = time.perf_counter()
        actions = {}
        used = set()
        for member in members:
            template = built[member.template]
            rig, meshes = make_person(template, member, collection, reuse=member.template not in used)
            used.add(member.template)
            track = tracks[index]
            index += 1
            result["polygons"] += sum(len(o.data.polygons) for o in meshes.values())
            result["objects"] += [rig.name] + [o.name for o in meshes.values()]
            if group["kind"] == "cyclist":
                _ride(ctx, template, rig, member, track, collection, bike_cache, poles, result, bicycle, geo)
                continue
            if member.template not in actions:
                target = TargetRest.from_rows(template.rest_rows)
                cycle, report, _note = gait_for(target, template.spec.key, group["kind"], group["pace"], fps,
                                                ctx.assets_dir)
                action, slot, length = cycle_action(f"gait_{template.spec.key}_{group['pace']}", target, cycle, fps)
                actions[member.template] = (action, slot, length, target.hip_height())
                result["gait"][f"{template.spec.key}_{group['pace']}"] = report.as_dict()
            action, slot, length, hip = actions[member.template]
            loop_speed = pace_of(group["kind"], group["pace"])[0] * member.scale
            times = gait_times(track.speeds, loop_speed, length, member.phase, fps)
            play(rig, action, slot, length, ctx.frame_start, times)
            lift = -template.sole_z * member.scale          # shoe soles (below the skeleton's ground) on the sand
            positions = [(x, y, z + lift) for x, y, z in track.positions]
            key_motion(rig, ctx.frame_start, positions, track.yaws,
                       side_lean(times, length, member.sway, hip * member.scale), name=f"{rig.name}.path")
            if member.bib and template.chest:
                result["objects"] += [o.name for o in add_bib(rig, template.chest, member.bib, collection,
                                                               bike_cache)]
        timings[f"people_{group['kind']}"] = timings.get(f"people_{group['kind']}", 0.0) + time.perf_counter() - t0
    bpy.context.view_layer.update()


def _ride(ctx, template, rig, member, track, collection, bike_cache, poles, result, bicycle, geo) -> None:
    """One cyclist: a bike sized for the body, the rider seated with IK, everything keyed along the track."""
    from .motion_retarget import TargetRest
    import bpy
    target = TargetRest.from_rows(template.rest_rows)
    fit = bike_cache.setdefault(("fit", template.spec.key), bicycle.fit_rider(target, template.spec.height_m))
    rng = ctx.rng(f"actors:bike{member.index}")
    paint = bicycle.PAINTS[rng.randrange(len(bicycle.PAINTS))]
    bike = bicycle.build_bike(f"bike_{member.index:02d}", fit["points"], paint, bike_cache, collection)
    rig.scale = (1.0, 1.0, 1.0)                     # the bike is sized for the body: no extra scale on riders
    bicycle.seat_rider(rig, target, fit, bike, collection, poles)
    if not poles:
        poles.update(bicycle.calibrate_poles(rig, bpy.context.view_layer))
        result["notes"].append(f"bike IK poles: legs {poles['leg']:.2f} rad, arms {poles['arm']:.2f} rad")
    ratio = geo.gear_ratio(sum(track.speeds) / len(track.speeds))
    bicycle.animate(bike, rig, track, ctx.frame_start, ratio)
    result["objects"] += [o.name for o in bike.values()]
