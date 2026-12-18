"""
The spec of a 3D scene: what the model fills (create_3d_scene) and nothing more. Plain data, strict validation:
a wrong type or an unknown choice is refused with the valid choices named; numbers outside their range are clamped
(each clamp noted, so the result can say what changed); the length over the settings' limit is refused with the limit.

    SceneSpec(seconds, fps, quality, resolution, seed, environment, actors, birds, camera, outputs, objects)
    parse_spec(data, max_seconds=60, default_quality="standard") -> (SceneSpec, notes)     SpecError when refused

The scene in general terms (the composer, engine/formats/scene3d/compose.py):
  - a setting (environment.kind): beach, meadow, road, street, room, studio, space, underwater, and the landscapes
    forest, lake, mountains, hills, river; a landscape may hold more of them (environment.features, in the order the
    request names them: "a forest that opens onto a lake among mountains" is forest + lake + mountains);
  - a light (environment.light): sun, morning, sunset, overcast, night, window, lamp, studio;
  - objects: a free name ("goldfish", "tavolo rotondo"), count, colour, material, size, where it is relative to
    another object (on, in, under, next_to, in_front_of, behind, around, above, scattered) and its motion, or a
    sequence of actions over time ("runs through the forest, reaches the lake, stops and grazes": SceneObject.sequence);
  - the camera: a shot and a move (static, push_in, orbit, follow, pan).
The beach without objects is the same beach as before (its own kits, the old camera).

Environments are kinds of a registry (ENVIRONMENTS: name -> its own spec class). People are synthetic only: the spec
has no field that could name anyone, and identity keys are refused (IDENTITY_KEYS).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

QUALITIES = ("preview", "standard", "high")
RESOLUTIONS = {"preview": (960, 540), "standard": (1280, 720), "high": (1920, 1080)}
TIMES_OF_DAY = ("morning", "noon", "afternoon", "sunset", "night")
ACTOR_KINDS = ("runner", "walker", "cyclist")
PACES = ("easy", "race")
BIRD_KINDS = ("gull",)
SHOTS = ("wide", "tracking", "low", "orbit", "aerial")
FOLLOWS = ("actors", "none")
FPS_CHOICES = (24, 25, 30)
MIN_SECONDS = 1.0
MAX_GROUPS = 4
MAX_PEOPLE = 30                # in one group
MAX_BIRDS = 40
# Keys that would make a person a real one: refused wherever they appear (people are synthetic, never anyone real)
IDENTITY_KEYS = frozenset({"name", "names", "person", "people_names", "celebrity", "likeness", "face", "identity",
                           "who", "athlete", "famous", "real_person", "lookalike"})


SETTINGS = ("beach", "meadow", "road", "street", "room", "studio", "space", "underwater", "forest", "lake", "mountains",
            "hills", "river")
# the open landscapes (engine/formats/scene3d/landscape.py): one terrain whose features can be combined
FEATURES = ("forest", "lake", "river", "mountains", "hills")
LANDSCAPES = ("meadow",) + FEATURES
OUTDOOR = ("beach", "meadow", "road", "street") + FEATURES
# what an object can do over time (SceneObject.sequence): its motions that go somewhere, and the actions in place
TRAVEL_ACTIONS = ("walk", "run", "swim", "fly")
STILL_ACTIONS = ("stop", "graze", "drink", "look", "sit")
ACTIONS = TRAVEL_ACTIONS + STILL_ACTIONS
MAX_ACTS = 6
LIGHTS = ("sun", "morning", "sunset", "overcast", "night", "window", "lamp", "studio")
RELATIONS = ("on", "in", "under", "next_to", "in_front_of", "behind", "around", "above", "scattered")
MOTIONS = ("none", "swim", "fly", "walk", "run", "drive", "ride", "orbit", "path", "rotate", "bob", "sway", "fall",
           "drift")
MOVES = ("auto", "static", "push_in", "orbit", "follow", "pan")
MAX_OBJECTS = 12               # entries in the objects list
MAX_COUNT = 24                 # of one entry
MAX_INSTANCES = 80             # objects in a scene, all entries together
MAX_NAME = 60
# What a small model may write instead of the exact choice: spec_words.py (re-exported here)
from engine.formats.scene3d.spec_words import (  # noqa: E402,F401 - the word tables, re-exported
    ACTION_WORDS, LIGHT_WORDS, MOTION_WORDS, MOVE_WORDS, RELATION_WORDS, SETTING_JOINS, SETTING_WORDS)


SPEC_KEYS = frozenset({"seconds", "fps", "quality", "resolution", "seed", "environment", "actors", "birds", "camera",
                       "outputs", "objects"})


class SpecError(ValueError):
    """The spec cannot be used: the message says what to change (it reaches the model)."""


@dataclass(frozen=True)
class Sea:
    waves: float = 0.4             # 0 calm .. 1 rough


@dataclass(frozen=True)
class Sky:
    time_of_day: str = "afternoon"
    clouds: float = 0.3            # 0 clear .. 1 mostly overcast
    sun: bool = True


@dataclass(frozen=True)
class Beach:
    kind: str = "beach"
    sea: Sea = field(default_factory=Sea)
    sky: Sky = field(default_factory=Sky)
    light: str = ""                # "" = the sky's own time of day (the beach before the composer)


@dataclass(frozen=True)
class Place:
    """Every setting but the beach: the kind and its light (the sky's time of day and clouds follow the light); a
    landscape's features in the order they were named (the kind's own first: forest, lake, mountains)."""

    kind: str = "meadow"
    light: str = "sun"
    sky: Sky = field(default_factory=Sky)
    features: tuple[str, ...] = ()


ENVIRONMENTS: dict[str, type] = {"beach": Beach, **{kind: Place for kind in SETTINGS if kind != "beach"}}
# the light each setting has when none is asked
DEFAULT_LIGHT = {"beach": "sun", "meadow": "sun", "road": "sun", "street": "sun", "room": "window",
                 "studio": "studio", "space": "night", "underwater": "sun", **{kind: "sun" for kind in FEATURES}}
# a light outdoors -> the sky's (time of day, least clouds)
SKY_OF_LIGHT = {"sun": ("afternoon", 0.0), "morning": ("morning", 0.0), "sunset": ("sunset", 0.0),
                "overcast": ("noon", 0.92), "night": ("night", 0.0), "window": ("afternoon", 0.0),
                "lamp": ("night", 0.0), "studio": ("afternoon", 0.0)}


@dataclass(frozen=True)
class SceneObject:
    """One entry of the objects list, as the model wrote it (the composer resolves the name)."""

    name: str
    count: int = 1
    color: str = ""
    material: str = ""
    size: float = 0.0              # metres of its largest side, 0 = its real-world size
    where: str = ""                # a RELATIONS choice, "" = wherever it fits
    of: str = ""                   # the other object's name for the relation
    motion: str = "none"
    # what it does over time, in order: (action, place) with an ACTIONS action and a place ("" = where it is, a
    # landscape feature such as "lake", or another object's name); () = its motion all along
    sequence: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ActorGroup:
    kind: str = "runner"
    count: int = 5
    pace: str = "easy"
    variety: float = 0.6           # 0 alike .. 1 every person different


@dataclass(frozen=True)
class Actors:
    groups: tuple[ActorGroup, ...] = ()
    direction: int = 1             # +1 along +X, -1 the other way


@dataclass(frozen=True)
class Birds:
    kind: str = "gull"
    count: int = 0


@dataclass(frozen=True)
class Camera:
    shot: str = "tracking"
    follow: str = "actors"
    move: str = "auto"


@dataclass(frozen=True)
class Outputs:
    poster: bool = True            # the MP4 always; a PNG poster frame
    glb: bool = False              # the animated scene as GLB (3D viewer)
    blend: bool = False            # the Blender file


@dataclass(frozen=True)
class SceneSpec:
    seconds: float = 8.0
    fps: int = 24
    quality: str = "standard"
    resolution: str = "standard"
    seed: int = 0
    environment: Any = field(default_factory=Beach)
    actors: Actors = field(default_factory=Actors)
    birds: Birds = field(default_factory=Birds)
    camera: Camera = field(default_factory=Camera)
    outputs: Outputs = field(default_factory=Outputs)
    objects: tuple[SceneObject, ...] = ()

    @property
    def size(self) -> tuple[int, int]:
        return RESOLUTIONS[self.resolution]

    @property
    def frames(self) -> int:
        return max(1, int(round(self.seconds * self.fps)))

    def to_dict(self) -> dict:
        data = asdict(self)
        data["actors"]["groups"] = [dict(group) for group in data["actors"]["groups"]]
        data["objects"] = [dict(item) for item in data["objects"]]
        for item in data["objects"]:                   # a plain motion keeps the dict it had before sequences
            if not item.get("sequence"):
                item.pop("sequence", None)
            else:
                item["sequence"] = [list(act) for act in item["sequence"]]
        if "features" in data["environment"]:
            if data["environment"]["features"]:
                data["environment"]["features"] = list(data["environment"]["features"])
            else:
                data["environment"].pop("features")
        return data

    @property
    def composed(self) -> bool:
        """True when the general composer makes the scene (a composer setting, or any object)."""
        return isinstance(self.environment, Place) or bool(self.objects)


# --------------------------------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------------------------------

def _object(value: Any, where: str, allow: frozenset = frozenset()) -> dict:
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)            # a small model sometimes sends an object as its JSON text
        except ValueError:
            raise SpecError(f"{where} must be an object") from None
    if not isinstance(value, dict):
        raise SpecError(f"{where} must be an object")
    found = sorted((IDENTITY_KEYS - allow) & {str(key).lower() for key in value})
    if found:
        raise SpecError(f"{where}.{found[0]}: people in a 3D scene are synthetic, never a real or named person")
    return value


def _choice(value: Any, choices: tuple, default: str, where: str) -> str:
    if value is None or value == "":
        return default
    text = str(value).strip().lower().replace(" ", "_")
    if text not in choices:
        raise SpecError(f"{where}: {value!r} is not one of {', '.join(choices)}")
    return text


def _number(value: Any, default: float, low: float, high: float, where: str, notes: list[str]) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise SpecError(f"{where} must be a number")
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        raise SpecError(f"{where} must be a number") from None
    if number != number:                                      # NaN
        raise SpecError(f"{where} must be a number")
    clamped = min(high, max(low, number))
    if clamped != number:
        notes.append(f"{where} {number:g} -> {clamped:g} (range {low:g}-{high:g})")
    return clamped


def _flag(value: Any, default: bool, where: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if str(value).strip().lower() in ("true", "yes", "1", "on"):
        return True
    if str(value).strip().lower() in ("false", "no", "0", "off"):
        return False
    raise SpecError(f"{where} must be true or false")


def _word_choice(value: Any, choices: tuple, words: dict, default: str, where: str) -> str:
    """A choice, also from a known synonym ("inside" -> "in", "landscape" -> "meadow")."""
    if value is None or value == "":
        return default
    text = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    return _choice(words.get(text, text), choices, default, where)


def _place_word(word: str) -> str:
    """A setting's name from one word or phrase in the model's words ("" when it names none)."""
    import unicodedata

    text = unicodedata.normalize("NFKD", word.strip().lower()).encode("ascii", "ignore").decode("ascii")
    text = text.replace(" ", "_").replace("-", "_")
    found = SETTING_WORDS.get(text, text)
    if found in ENVIRONMENTS:
        return found
    if text.endswith("s") and SETTING_WORDS.get(text[:-1], text[:-1]) in ENVIRONMENTS:
        return SETTING_WORDS.get(text[:-1], text[:-1])                 # "forests", "lakes"
    return ""


def setting_of(value: Any) -> tuple[str, tuple[str, ...]]:
    """
    (kind, landscape features) of a setting as the model wrote it: one choice ("forest"), a synonym ("bosco",
    "lakeside"), or places joined ("forest with a lake", "bosco e lago tra le montagne": the first is the kind, the
    other landscapes its features, in order). ("", ()) when nothing in it is a setting.
    """
    if value is None or str(value).strip() == "":
        return "", ()
    text = str(value)
    whole = _place_word(text)
    if whole:
        return whole, ((whole,) if whole in FEATURES else ())
    import re

    places = [_place_word(word) for word in re.split(r"[^\w']+", text.lower()) if word and word not in SETTING_JOINS]
    places = [place for place in places if place]
    if not places:
        return "", ()
    kind = places[0]
    if kind not in LANDSCAPES:
        return kind, ()
    features = tuple(dict.fromkeys(place for place in places if place in FEATURES))
    return kind, features


def _environment(data: dict, notes: list[str]):
    kind, named = setting_of(data.get("kind"))
    if data.get("kind") not in (None, "") and not kind:
        raise SpecError(f"environment.kind: {data.get('kind')!r} is not one of {', '.join(SETTINGS)}")
    kind = kind or "beach"
    sea = _object(data.get("sea"), "environment.sea")
    sky = _object(data.get("sky"), "environment.sky")
    light = _word_choice(data.get("light"), LIGHTS, LIGHT_WORDS, "", "environment.light")
    cls = ENVIRONMENTS[kind]
    if cls is not Beach and cls is not Place:
        return cls()                                               # a registered kind with its own defaults
    outdoor = kind in OUTDOOR
    if light in ("window", "studio") and outdoor:
        notes.append(f"light {light} is for indoor settings: sun used outdoors")
        light = "sun"
    if light == "lamp" and outdoor:
        light = "night"                                            # street lights and lamps at night
    time_given = sky.get("time_of_day") not in (None, "")
    time_of_day = _choice(sky.get("time_of_day"), TIMES_OF_DAY, Sky.time_of_day, "environment.sky.time_of_day")
    clouds = _number(sky.get("clouds"), Sky.clouds, 0.0, 1.0, "environment.sky.clouds", notes)
    if light:
        light_time, least = SKY_OF_LIGHT[light]
        if not (time_given and light in ("sun", "overcast", "window", "studio")):
            time_of_day = light_time                               # an explicit time of day keeps a plain day light
        clouds = max(clouds, least)
    if light == "sun" and clouds >= 0.85:
        light = "overcast"
    built_sky = Sky(time_of_day=time_of_day, clouds=clouds, sun=_flag(sky.get("sun"), True, "environment.sky.sun"))
    if cls is Beach:
        return Beach(sea=Sea(waves=_number(sea.get("waves"), Sea.waves, 0.0, 1.0, "environment.sea.waves", notes)),
                     sky=built_sky, light=light)
    if sea:
        notes.append(f"environment.sea is only for the beach: ignored in {kind}")
    features: tuple[str, ...] = ()
    if kind in LANDSCAPES:
        extra = data.get("features") or ()
        if isinstance(extra, str):
            extra = [extra]
        if not isinstance(extra, (list, tuple)):
            raise SpecError("environment.features must be a list of landscapes")
        more = [setting_of(word)[0] for word in extra if isinstance(word, str)]
        features = tuple(dict.fromkeys([*named, *(f for f in more if f in FEATURES)]))
    return Place(kind=kind, light=light or DEFAULT_LIGHT[kind], sky=built_sky, features=features)


def _text(value: Any, where: str, notes: list[str], limit: int = MAX_NAME) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise SpecError(f"{where} must be a text")
    text = " ".join(str(value).split())
    if len(text) > limit:
        notes.append(f"{where} cut to {limit} characters")
        text = text[:limit].rstrip()
    return text


def _action(value: Any, where: str) -> tuple[str, str]:
    """(action, place) of one step: "graze", "run@lake", {"action": "run", "to": "lake"}."""
    place = ""
    if isinstance(value, dict):
        place = str(value.get("place") or value.get("to") or value.get("at") or "")
        value = value.get("action") or value.get("motion") or value.get("do") or ""
    text = str(value).strip().lower()
    if "@" in text:
        text, place = (part.strip() for part in text.split("@", 1))
    text = text.replace(" ", "_").replace("-", "_")
    action = ACTION_WORDS.get(text, MOTION_WORDS.get(text, text))
    action = {"none": "stop", "path": "walk", "drift": "stop"}.get(action, action)
    if action not in ACTIONS:
        raise SpecError(f"{where}: {value!r} is not one of {', '.join(ACTIONS)}")
    return action, " ".join(place.split())[:MAX_NAME]


def _steps(value: Any) -> list:
    """A sequence as written: a list, or a text of actions joined ("run, then graze", "run > stop > graze")."""
    if isinstance(value, (list, tuple)):
        return list(value)
    import re

    words = re.split(r"\s*(?:,|;|>|->|\bthen\b|\band\b|\bpoi\b|\be\b)\s*", str(value).strip().lower())
    return [word for word in words if word]


def motion_and_sequence(entry: dict, where: str, notes: list[str]) -> dict:
    """The object's motion and its sequence (SceneObject.sequence): `sequence` / `actions` the whole of it, `then`
    what follows the motion; a motion written as several actions ("run then graze") is a sequence too."""
    raw_motion = entry.get("motion")
    try:
        motion, acts = _word_choice(raw_motion, MOTIONS, MOTION_WORDS, "none", f"{where}.motion"), []
    except SpecError as error:                          # "run then graze", "graze": actions, checked one by one
        steps = _steps(raw_motion or "")
        try:
            acts, motion = [_action(step, f"{where}.motion") for step in steps], "none"
        except SpecError:
            if len(steps) > 1:
                raise
            raise error from None                       # one unknown word: the motions are the choices
    whole = entry.get("sequence") or entry.get("actions")
    after = entry.get("then")
    if whole:
        acts = [_action(step, f"{where}.sequence") for step in _steps(whole)]
    elif after:
        first = [(motion, "")] if motion in TRAVEL_ACTIONS else acts
        acts = first + [_action(step, f"{where}.then") for step in _steps(after)]
    if len(acts) > MAX_ACTS:
        notes.append(f"{where}: at most {MAX_ACTS} actions in a sequence, the rest left out")
        acts = acts[:MAX_ACTS]
    if acts and motion == "none":
        motion = next((action for action, _place in acts if action in TRAVEL_ACTIONS), "none")
    keep = len(acts) > 1 or (acts and acts[0][0] in STILL_ACTIONS[1:])      # "graze" alone: it grazes all along
    return {"motion": motion, "sequence": tuple(acts) if keep else ()}



def _objects(value: Any, notes: list[str]) -> tuple[SceneObject, ...]:
    if value in (None, ""):
        return ()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]                                        # "goldfish": one object by its name
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise SpecError("objects must be a list")
    if len(value) > MAX_OBJECTS:
        raise SpecError(f"objects: at most {MAX_OBJECTS} entries (use count for many of the same)")
    parsed: list[SceneObject] = []
    for index, raw in enumerate(value):
        where = f"objects[{index}]"
        entry = {"what": raw} if isinstance(raw, str) else _object(raw, where, allow=frozenset({"name"}))
        name = _text(entry.get("what") or entry.get("name") or entry.get("object"), f"{where}.what", notes)
        if not name:
            raise SpecError(f"{where}.what: say what the object is (\"goldfish\", \"round table\")")
        size = _number(entry.get("size"), 0.0, 0.0, 60.0, f"{where}.size", notes)
        parsed.append(SceneObject(
            name=name, count=int(round(_number(entry.get("count"), 1, 1, MAX_COUNT, f"{where}.count", notes))),
            color=_text(entry.get("color") or entry.get("colour"), f"{where}.color", notes, 30),
            material=_text(entry.get("material"), f"{where}.material", notes, 30),
            size=round(size, 4),
            where=_word_choice(entry.get("where") or entry.get("relation"), RELATIONS, RELATION_WORDS, "",
                               f"{where}.where"),
            of=_text(entry.get("of") or entry.get("target"), f"{where}.of", notes),
            **motion_and_sequence(entry, where, notes)))
    total = 0
    capped = []
    for item in parsed:
        count = min(item.count, MAX_INSTANCES - total)
        if count < item.count:
            notes.append(f"at most {MAX_INSTANCES} objects in a scene: {item.name} cut to {count}")
        total += count
        if count > 0:
            capped.append(SceneObject(**{**item.__dict__, "count": count}))
    return tuple(capped)


def _to_kits(objects: tuple, environment, actors: "Actors", birds_count: int,
             notes: list[str]) -> tuple[tuple, "Actors", int]:
    """
    Outdoors, objects that are gulls or anonymous runners, walkers and cyclists go to their own kits (the flock, the
    MakeHuman people); elsewhere the composer draws them (a small bird, a faceless mannequin).
    """
    from engine.formats.scene3d.library import ITEMS, match_item

    if environment.kind not in OUTDOOR:
        return objects, actors, birds_count
    kept, groups = [], list(actors.groups)
    for item in objects:
        key, _words = match_item(item.name)
        kit = ITEMS[key].kit if key else ""
        if kit == "gulls" and item.where in ("", "above", "scattered") and item.motion in ("none", "fly"):
            birds_count = min(MAX_BIRDS, birds_count + item.count)
            continue
        if kit == "actors" and item.where in ("", "next_to", "in_front_of", "behind", "scattered"):
            if len(groups) >= MAX_GROUPS:
                notes.append(f"at most {MAX_GROUPS} groups of people: {item.name} left out")
                continue
            pace = "race" if item.motion == "run" else "easy"
            groups.append(ActorGroup(kind=key, count=min(MAX_PEOPLE, item.count), pace=pace))
            continue
        kept.append(item)
    return tuple(kept), Actors(groups=tuple(groups), direction=actors.direction), birds_count


def _actors(data: dict, notes: list[str]) -> Actors:
    groups = data.get("groups") or []
    if isinstance(groups, dict):
        groups = [groups]
    if not isinstance(groups, list):
        raise SpecError("actors.groups must be a list")
    if len(groups) > MAX_GROUPS:
        raise SpecError(f"actors.groups: at most {MAX_GROUPS} groups")
    parsed = []
    for index, raw in enumerate(groups):
        group = _object(raw, f"actors.groups[{index}]")
        where = f"actors.groups[{index}]"
        parsed.append(ActorGroup(
            kind=_choice(group.get("kind"), ACTOR_KINDS, "runner", f"{where}.kind"),
            count=int(round(_number(group.get("count"), 5, 1, MAX_PEOPLE, f"{where}.count", notes))),
            pace=_choice(group.get("pace"), PACES, "easy", f"{where}.pace"),
            variety=_number(group.get("variety"), ActorGroup.variety, 0.0, 1.0, f"{where}.variety", notes)))
    direction = data.get("direction", 1)
    try:
        direction = -1 if float(direction) < 0 else 1
    except (TypeError, ValueError):
        raise SpecError("actors.direction must be 1 or -1") from None
    return Actors(groups=tuple(parsed), direction=direction)


def parse_spec(data: Any, max_seconds: float = 60.0, default_quality: str = "standard") -> tuple[SceneSpec, list[str]]:
    """
    The validated spec and the notes of what was clamped. SpecError: a wrong type, an unknown choice, an identity key,
    or a length over max_seconds (nothing is clamped there: the person asked for that length).
    """
    notes: list[str] = []
    data = _object(data, "spec")
    seconds = _number(data.get("seconds"), 8.0, MIN_SECONDS, 10_000.0, "seconds", notes)
    if seconds > max_seconds:
        raise SpecError(f"too long: {seconds:g} s asked, at most {max_seconds:g} s per video")
    fps_value = int(round(_number(data.get("fps"), 24, 12, 60, "fps", notes)))
    fps = min(FPS_CHOICES, key=lambda choice: abs(choice - fps_value))
    if fps != fps_value:
        notes.append(f"fps {fps_value} -> {fps}")
    quality = _choice(data.get("quality"), QUALITIES, default_quality if default_quality in QUALITIES else "standard",
                      "quality")
    resolution = _choice(data.get("resolution"), QUALITIES, quality, "resolution")
    seed = data.get("seed")
    try:
        seed = int(seed) if seed not in (None, "") else None
    except (TypeError, ValueError):
        raise SpecError("seed must be an integer") from None
    birds = _object(data.get("birds"), "birds")
    camera = _object(data.get("camera"), "camera")
    outputs = _object(data.get("outputs"), "outputs")
    environment = _environment(_object(data.get("environment"), "environment"), notes)
    objects, actors, birds_count = _to_kits(
        _objects(data.get("objects"), notes), environment, _actors(_object(data.get("actors"), "actors"), notes),
        int(round(_number(birds.get("count"), 0, 0, MAX_BIRDS, "birds.count", notes))), notes)
    if actors.groups and environment.kind not in OUTDOOR:
        notes.append(f"people (runners, walkers, cyclists) move only outdoors: left out of the {environment.kind}")
        actors = Actors(direction=actors.direction)
    spec = SceneSpec(
        seconds=round(seconds, 3), fps=fps, quality=quality, resolution=resolution, seed=0,
        environment=environment, actors=actors, objects=objects,
        birds=Birds(kind=_choice(birds.get("kind"), BIRD_KINDS, "gull", "birds.kind"), count=birds_count),
        camera=Camera(shot=_choice(camera.get("shot"), SHOTS, "tracking", "camera.shot"),
                      follow=_choice(camera.get("follow"), FOLLOWS, "actors", "camera.follow"),
                      move=_word_choice(camera.get("move"), MOVES, MOVE_WORDS, "auto", "camera.move")),
        outputs=Outputs(poster=_flag(outputs.get("poster"), True, "outputs.poster"),
                        glb=_flag(outputs.get("glb"), False, "outputs.glb"),
                        blend=_flag(outputs.get("blend"), False, "outputs.blend")))
    ignored = sorted(str(key) for key in data if key not in SPEC_KEYS)
    if ignored:
        notes.append(f"ignored: {', '.join(ignored)}")
    if seed is None:
        seed = stable_seed(spec)                     # same spec, same scene (and the same cached frames)
    return SceneSpec(**{**spec.__dict__, "seed": seed % 2_147_483_647}), notes


def stable_seed(spec: SceneSpec) -> int:
    """
    A seed derived from the spec itself (the seed and the extra outputs ignored): a repeated request renders the same
    scene, and asking again for the GLB or the .blend reuses the frames already rendered (same plan hash).
    """
    data = spec.to_dict()
    data.pop("seed", None)
    data.pop("outputs", None)
    # the fields the composer added are left out while unused: a beach asked as before keeps its seed (and frames)
    if not data.get("objects"):
        data.pop("objects", None)
    if data["camera"].get("move") == "auto":
        data["camera"].pop("move", None)
    if data["environment"].get("light", None) == "":
        data["environment"].pop("light", None)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 2_147_483_647
