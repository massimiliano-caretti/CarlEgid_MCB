"""
The spec of a 3D scene: what the model fills (create_3d_scene) and nothing more. Plain data, strict validation:
a wrong type or an unknown choice is refused with the valid choices named; numbers outside their range are clamped
(each clamp noted, so the result can say what changed); the length over the settings' limit is refused with the limit.

    SceneSpec(seconds, fps, quality, resolution, seed, environment, actors, birds, camera, outputs)
    parse_spec(data, max_seconds=60, default_quality="standard") -> (SceneSpec, notes)     SpecError when refused

Environments are kinds of a registry (ENVIRONMENTS: name -> its own spec class): a new place ("park", "city street",
"studio") is a new spec class registered here and its kits (engine/formats/scene3d/plan.py STEPS), nothing else.
People are synthetic only: the spec has no field that could name anyone, and identity keys are refused (IDENTITY_KEYS).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

QUALITIES = ("preview", "standard", "high")
RESOLUTIONS = {"preview": (960, 540), "standard": (1280, 720), "high": (1920, 1080)}
TIMES_OF_DAY = ("morning", "noon", "afternoon", "sunset")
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


SPEC_KEYS = frozenset({"seconds", "fps", "quality", "resolution", "seed", "environment", "actors", "birds", "camera",
                       "outputs"})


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


ENVIRONMENTS: dict[str, type] = {"beach": Beach}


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

    @property
    def size(self) -> tuple[int, int]:
        return RESOLUTIONS[self.resolution]

    @property
    def frames(self) -> int:
        return max(1, int(round(self.seconds * self.fps)))

    def to_dict(self) -> dict:
        data = asdict(self)
        data["actors"]["groups"] = [dict(group) for group in data["actors"]["groups"]]
        return data


# --------------------------------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------------------------------

def _object(value: Any, where: str) -> dict:
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)            # a small model sometimes sends an object as its JSON text
        except ValueError:
            raise SpecError(f"{where} must be an object") from None
    if not isinstance(value, dict):
        raise SpecError(f"{where} must be an object")
    found = sorted(IDENTITY_KEYS & {str(key).lower() for key in value})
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


def _environment(data: dict, notes: list[str]):
    kind = _choice(data.get("kind"), tuple(ENVIRONMENTS), "beach", "environment.kind")
    sea = _object(data.get("sea"), "environment.sea")
    sky = _object(data.get("sky"), "environment.sky")
    if kind == "beach":
        return Beach(sea=Sea(waves=_number(sea.get("waves"), Sea.waves, 0.0, 1.0, "environment.sea.waves", notes)),
                     sky=Sky(time_of_day=_choice(sky.get("time_of_day"), TIMES_OF_DAY, Sky.time_of_day,
                                                 "environment.sky.time_of_day"),
                             clouds=_number(sky.get("clouds"), Sky.clouds, 0.0, 1.0, "environment.sky.clouds", notes),
                             sun=_flag(sky.get("sun"), True, "environment.sky.sun")))
    return ENVIRONMENTS[kind]()                                    # a registered kind with its own defaults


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
    spec = SceneSpec(
        seconds=round(seconds, 3), fps=fps, quality=quality, resolution=resolution, seed=0,
        environment=_environment(_object(data.get("environment"), "environment"), notes),
        actors=_actors(_object(data.get("actors"), "actors"), notes),
        birds=Birds(kind=_choice(birds.get("kind"), BIRD_KINDS, "gull", "birds.kind"),
                    count=int(round(_number(birds.get("count"), 0, 0, MAX_BIRDS, "birds.count", notes)))),
        camera=Camera(shot=_choice(camera.get("shot"), SHOTS, "tracking", "camera.shot"),
                      follow=_choice(camera.get("follow"), FOLLOWS, "actors", "camera.follow")),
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
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 2_147_483_647
