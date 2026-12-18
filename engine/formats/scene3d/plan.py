"""
Spec -> plan: the JSON that Blender runs (engine/formats/scene3d/blender_side/main.py). Deterministic: the same spec
and render choice give the same plan byte for byte, and the same plan hash.

    build_plan(spec, engine="eevee", device="GPU", threads=0, assets_dir="", kits=None) -> (plan, notes)
                           engine "auto": engine_choice.choose decides (Cycles on the GPU for glass and water)
                           room: the kind of room the request names (dressing.room_kind; "" a living room)
    plan_hash(plan)        sha256 of everything that changes the frames (not the extra outputs, not the threads)
    available_kits()       the kits installed in blender_side/kits, read from their files (no import, no Blender)

The plan:
    {"version": 1, "seed", "fps", "frame_start": 1, "frame_end", "resolution": [w, h], "quality",
     "render": {"engine": "eevee|cycles", "device": "GPU|CPU", "threads", "motion_blur", "png_compression"},
     "assets_dir", "steps": [{"kit", "params"}], "outputs": {"glb", "blend", "poster"}, "extensions": [], "hash"}

STEPS maps an environment kind to its kits: a new environment adds its spec class (spec.ENVIRONMENTS), its kits and
one entry here. Actors, birds, camera and look are shared by every environment.

A composed scene (a composer setting, or any object: spec.composed) takes its environment, objects and camera steps
from engine/formats/scene3d/compose.py; the beach asked as before keeps exactly its old plan (and plan hash).
plan["summary"] says what the composer made (setting, light, objects, assets); it is not part of the hash.
snippets: objects built by code the model wrote (compose.py); when one is used, plan["route"] is "code" (the mark of
the outputs says so, ai_mark_3d.ROUTES) and plan["snippets_dir"] the folder Blender reads them from (runner.py).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Callable

from engine.formats.scene3d.engine_choice import choose, transmissive
from engine.formats.scene3d.spec import SceneSpec

PLAN_VERSION = 1
KITS_DIR = Path(__file__).resolve().parent / "blender_side" / "kits"
# metres per second of each kind of person at each pace (the camera and the gulls keep up with them)
SPEEDS = {("runner", "easy"): 3.2, ("runner", "race"): 5.5, ("walker", "easy"): 1.3, ("walker", "race"): 1.9,
          ("cyclist", "easy"): 6.5, ("cyclist", "race"): 10.0}
DOLLY_SPEED = 2.5            # the camera's own slow move along the beach when nobody is there
FRAME_KEYS = ("version", "seed", "fps", "frame_start", "frame_end", "resolution", "quality", "steps", "extensions",
              "guard")


def _beach(spec: SceneSpec) -> list[dict]:
    env = spec.environment
    return [{"kit": "beach", "params": {"dunes": 0.6, "wet_band_m": round(2.0 + 3.0 * env.sea.waves, 2)}},
            {"kit": "ocean", "params": {"waves": env.sea.waves, "direction_deg": 90.0}},
            {"kit": "sky", "params": {"time_of_day": env.sky.time_of_day, "clouds": env.sky.clouds,
                                      "sun": env.sky.sun}}]


STEPS: dict[str, Callable[[SceneSpec], list[dict]]] = {"beach": _beach}


def subject_speed(spec: SceneSpec) -> float:
    """The speed the action moves at: the people's average (weighted by count), else the camera's slow dolly."""
    groups = spec.actors.groups
    people = sum(group.count for group in groups)
    if not people:
        return DOLLY_SPEED
    return round(sum(SPEEDS[(group.kind, group.pace)] * group.count for group in groups) / people, 3)


def spread(spec: SceneSpec) -> float:
    """How wide the group of people is (metres): grows with the square root of the number of people."""
    people = sum(group.count for group in spec.actors.groups)
    return round(min(24.0, max(3.0, 1.6 * math.sqrt(max(1, people)) * 1.5)), 2)


def available_kits(folder: Path = KITS_DIR) -> set[str]:
    """The KIT names declared in the kit files (a regex over the source: the Blender side is never imported here)."""
    found = set()
    for path in folder.glob("*.py"):
        match = re.search(r'^KIT\s*=\s*["\']([\w\-]+)["\']', path.read_text(encoding="utf-8"), re.MULTILINE)
        if match:
            found.add(match.group(1))
    return found


def build_plan(spec: SceneSpec, engine: str = "eevee", device: str = "GPU", threads: int = 0, assets_dir: str = "",
               kits: set[str] | None = None, room: str = "", library_dir: str = "",
               snippets: dict | None = None) -> tuple[dict, list[str]]:
    """The plan of a spec and the notes of what could not be included (a kit that is not installed). library_dir:
    the person's downloaded assets (assets_user.py), read-only for Blender too when a scene uses one."""
    notes: list[str] = []
    summary: dict = {}
    assets_dir, library_dir = absolute(assets_dir), absolute(library_dir)
    if spec.composed:
        from engine.formats.scene3d.compose import compose_steps

        steps, more, summary = compose_steps(spec, assets_dir, room, library_dir=library_dir, engine=engine,
                                             snippets=snippets)
        notes += more
    else:
        steps = list(STEPS[spec.environment.kind](spec))
    speed = subject_speed(spec)
    direction = spec.actors.direction
    if spec.actors.groups:
        groups = [{"kind": g.kind, "count": g.count, "pace": g.pace, "variety": g.variety} for g in spec.actors.groups]
        steps.append({"kit": "actors", "params": {"groups": groups, "direction": direction, "spread_m": spread(spec)}})
    if spec.birds.count:
        steps.append({"kit": "gulls", "params": {"count": spec.birds.count, "speed_mps": round(max(speed, 5.0), 3),
                                                 "direction": direction}})
    shot = next((step for step in steps if step["kit"] == "shot"), None)
    if shot is None:
        follow = spec.camera.follow if spec.actors.groups else "none"
        steps.append({"kit": "camera", "params": {"shot": spec.camera.shot, "follow": follow,
                                                  "direction": direction, "speed_mps": speed}})
    else:                                                  # the composer's camera goes after the actors and the gulls
        steps.remove(shot)
        shot["params"]["actors"] = bool(spec.actors.groups)
        steps.append(shot)
    look: dict = {}
    if transmissive(steps):
        look["transmission"] = True                       # light through glass and water: more bounces in Cycles
    if any(step["kit"] == "landscape" for step in steps):
        look["outdoor"] = True                            # open sky light: few bounces are enough, see look.OUTDOOR
    steps.append({"kit": "look", "params": look})
    if engine == "auto":                                  # the scene decides: Cycles on the GPU for glass and water
        choice = choose(steps, spec.quality, "auto", gpu=device == "GPU")
        engine, device = choice.engine, choice.device
        notes += [choice.reason] if choice.reason else []
    if kits is not None:
        missing = [step["kit"] for step in steps if step["kit"] not in kits]
        if missing:
            notes.append(f"not installed, left out: {', '.join(missing)}")
            steps = [step for step in steps if step["kit"] in kits]
    width, height = spec.size
    plan = {
        "version": PLAN_VERSION, "seed": spec.seed, "fps": spec.fps, "frame_start": 1, "frame_end": spec.frames,
        "resolution": [width, height], "quality": spec.quality,
        "render": {"engine": engine, "device": device, "threads": int(threads), "png_compression": 15,
                   "motion_blur": spec.quality != "preview"},
        "assets_dir": assets_dir, "steps": steps,
        "outputs": {"glb": spec.outputs.glb, "blend": spec.outputs.blend, "poster": spec.outputs.poster},
        "extensions": [],
    }
    guard = summary.pop("guard", None) if summary else None
    if guard is None:                                     # the beach's own camera: the people, else the horizon
        from engine.formats.scene3d.subject_guard import guard_for

        guard = guard_for(spec.camera.shot, spec.environment.kind, ["actors"] if spec.actors.groups else [],
                          "the people")
    plan["guard"] = guard                                 # Blender keeps the subject seen (blender_side/guard.py)
    if summary:
        plan["summary"] = summary
    if library_dir and any((source.get("asset") or {}).get("pack") == "user" for source in summary.get("sources") or ()):
        plan["library_dir"] = library_dir                 # runner.run_blender lets Blender read it
    used = [table for step in steps if step["kit"] == "objects" for table in step["params"]["snippets"].values()]
    if used:                                              # how the geometry was made (the outputs' mark)
        plan["route"] = "code"                            # (absent: "library", the plans of before unchanged)
        plan["snippets_dir"] = str(Path(used[0]["path"]).parent.parent)    # read-only for Blender
    plan["hash"] = plan_hash(plan)
    return plan, notes


def absolute(folder: str) -> str:
    """The folder as Blender must read it: "~" and relative parts resolved on the engine's side. Blender joins file
    names to it with os.path.join, which never expands "~": live 2026-12-17 the setting's "~/.local/share/..." reached
    the plan as it was, and every sky, ground and material texture was silently left out of the render."""
    if not folder:
        return ""
    import os

    return os.path.abspath(os.path.expanduser(str(folder)))


def plan_hash(plan: dict) -> str:
    """sha256 (hex, 16 chars) of what changes the frames: a rerun with the same hash may reuse the frames on disk."""
    frames = {key: plan.get(key) for key in FRAME_KEYS}
    render = dict(plan.get("render") or {})
    frames["render"] = {key: render.get(key) for key in ("engine", "samples", "motion_blur", "raytracing", "fast_gi")}
    if render.get("engine") == "cycles" and render.get("device") == "GPU":
        frames["render"]["device"] = "GPU"                # its own sample budget (the CPU's plans keep their hash)
    for key, usual in (("scale", 100), ("step", 1), ("denoise", "")):    # the pace's choices (render_budget)
        if render.get(key) not in (None, usual):
            frames["render"][key] = render[key]
    text = json.dumps(frames, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def dumps(plan: dict) -> str:
    """The plan file's text (sorted keys: the same plan is the same file)."""
    return json.dumps(plan, sort_keys=True, indent=1)
