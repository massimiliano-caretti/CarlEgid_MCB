"""
The Quaternius packs (CC0) for the 3D scene composer: low-poly animated animals, nature, cars, farm buildings and
city buildings that may stand in for the procedural builders (docs/SCENE3D.md, "The Quaternius packs"). Nothing here
downloads: scripts/install/fetch_3d_assets.py installs the packs and writes <assets_dir>/quaternius/index.json
(scripts/install/assets3d_index.py). Without that index every lookup returns None and nothing changes.

    shelf = load_shelf(assets_dir)                     cached by the file's mtime; None when absent or not CC0
    shelf.for_item(key, size, seed, name) -> (Pick, size) | None   the model a library item may take, its real size
    shelf.named(name, seed) -> (Pick, size) | None     a name the library does not know (barn, windmill, silo...)
    clip_for(asset, motion, size) -> dict | None       the clip an animated model plays, how fast, from where
    matched_speed(asset, action, size, speed) -> m/s  a travel's speed at a pace its clip plays (the feet keep step)
    acts_for(asset, motion, size) -> dict | None       a sequence's clips, act by act, and its poses (grazing)

A pick's files are relative to the quaternius folder. Its plan form adds "turn_deg" (the yaw that makes the model face
the item's forward: the animals and cars are modelled facing -Y, the composer's animals and vehicles go along +X),
"clips" (the model's animation names), "tint" (every colour pulled to the one asked for: "pesci gialli"), "paint"
(a car's body paint takes the colour asked for) and "wheels" (the wheels spin with the distance travelled).

Pure Python and deterministic for a seed: the same index, item and seed always give the same model.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scene3d.assets import Pick, _alike, _words, material_fit
from engine.formats.scene3d.library import ITEMS, normalise

QUATERNIUS = "quaternius"
INDEX = "index.json"
_CACHE: dict[str, tuple[float, "Shelf | None"]] = {}

SEASONS = ("snow", "dead", "autumn")


@dataclass(frozen=True)
class Want:
    """What a library item may take from the packs."""

    names: tuple[str, ...]                   # phrases a model's name must hold (one of them)
    avoid: tuple[str, ...] = ()              # words of the name that rule a model out
    length: float = 0.0                      # real length (m, forward) when it is not the item's own
    recolour: str = ""                       # a colour asked for: "tint" pulls all its colours to it, "paint"
    #                                          gives it to the body paint; "": the procedural builder draws it


WANTS = {
    # no goldfish: the packs' fish (a slender one, an angelfish, a clownfish) read less like one than the builder's
    "fish": Want(("fish 1", "fish 2", "fish 3"), recolour="tint"),
    "shark": Want(("shark",)), "dolphin": Want(("dolphin",)), "whale": Want(("whale",)),
    "manta_ray": Want(("manta ray",)),
    "horse": Want(("horse",)), "cow": Want(("cow",)), "sheep": Want(("sheep",)), "pig": Want(("pig",)),
    "llama": Want(("llama",)), "zebra": Want(("zebra",)), "dog": Want(("pug",), length=0.6),
    "tree": Want(("common tree", "birch tree"), SEASONS), "pine": Want(("pine tree", "pine"), SEASONS),
    "palm": Want(("palm tree",)), "bush": Want(("bush",), ("snow",)),
    "rock": Want(("rock",), ("snow", "path", "medium")), "grass": Want(("grass",)), "flower": Want(("flowers",)),
    "car": Want(("normal car", "sports car", "suv"), recolour="paint"),
    "tower": Want(("building",)),
}
# a word of the written name that asks for one model of the item ("un taxi", "auto della polizia")
HINTS = {"car": ((r"taxis?|tassi", ("taxi",)), (r"poli[cz]\w*|carabinier\w*|cops?|gendarm\w*", ("cop",)))}
# names the library does not know, in the languages of library_words, and the model name they mean
EXTRA_WORDS = {
    "barn": r"barns?|fienil[ei]|granai[oa]?|stall[ae]|granges?|graneros?|scheunen?",
    "windmill": r"windmills?|mulin[oi](?: a vento)?|moulins?(?: a vent)?|molinos?(?: de viento)?|windmuhlen?",
    "silo": r"silos?",
    "well": r"wells?|pozz[oi]|puits|pozos?|brunnen",
    "water tower": r"water towers?|torr[ei] dell ?acqua|chateaux? d ?eau|depositos? de agua|wasserturme?",
    "chicken coop": r"chicken coops?|hen ?houses?|pollai[oa]?|poulaillers?|gallineros?|huhnerstall",
}
# the size of the FBX models (the index has sizes for glTF only): [x, y, z] of the rest pose as imported by Blender
# 5.3 (bpy.ops.import_scene.fbx, default options), from the pinned files of scripts/install/assets3d_manifest.json
EXTENTS = {
    "quaternius_fish/Fish1": (0.461, 3.193, 1.066), "quaternius_fish/Fish2": (0.257, 1.975, 1.23),
    "quaternius_fish/Fish3": (0.192, 1.575, 0.813), "quaternius_fish/Shark": (5.829, 15.831, 5.185),
    "quaternius_fish/Dolphin": (3.294, 9.269, 2.994), "quaternius_fish/Whale": (12.188, 30.583, 9.556),
    "quaternius_fish/Manta_ray": (8.389, 11.726, 1.342),
    "quaternius_farm_animals/Cow": (2.25, 9.172, 5.148), "quaternius_farm_animals/Horse": (2.57, 9.235, 6.905),
    "quaternius_farm_animals/Llama": (1.576, 4.912, 5.853), "quaternius_farm_animals/Pig": (3.311, 9.784, 4.59),
    "quaternius_farm_animals/Pug": (1.454, 3.509, 2.659), "quaternius_farm_animals/Sheep": (2.221, 5.919, 4.36),
    "quaternius_farm_animals/Zebra": (2.57, 9.235, 7.072),
    "quaternius_cars/Cop": (1.778, 3.73, 1.239), "quaternius_cars/NormalCar1": (1.807, 4.221, 1.177),
    "quaternius_cars/NormalCar2": (1.638, 3.31, 1.146), "quaternius_cars/SUV": (2.111, 4.209, 1.528),
    "quaternius_cars/SportsCar": (1.805, 3.969, 1.155), "quaternius_cars/SportsCar2": (1.872, 3.927, 1.203),
    "quaternius_cars/Taxi": (1.807, 4.221, 1.31),
    "quaternius_farm_buildings/Barn": (7.727, 8.222, 6.009), "quaternius_farm_buildings/BigBarn": (7.727, 8.222, 7.887),
    "quaternius_farm_buildings/ChickenCoop": (2.407, 2.154, 1.851),
    "quaternius_farm_buildings/Fence": (5.89, 0.166, 1.097), "quaternius_farm_buildings/Fence2": (5.89, 0.166, 1.173),
    "quaternius_farm_buildings/OpenBarn": (5.744, 6.182, 4.743), "quaternius_farm_buildings/Silo": (3.668, 3.51, 9.069),
    "quaternius_farm_buildings/Silo_House": (5.338, 3.51, 9.067),
    "quaternius_farm_buildings/SmallBarn": (6.079, 6.274, 4.961),
    "quaternius_farm_buildings/TowerWindmill": (7.924, 4.991, 11.413),
    "quaternius_farm_buildings/WaterTower": (2.532, 2.489, 8.429), "quaternius_farm_buildings/Well": (1.277, 1.487, 2.146),
    "quaternius_farm_buildings/Windmill": (6.508, 1.898, 11.196),
}
METRIC = ("quaternius_cars", "quaternius_farm_buildings", "quaternius_downtown_city", "quaternius_stylized_nature")
FACING_MINUS_Y = ("quaternius_fish", "quaternius_farm_animals", "quaternius_cars")
# clips: metres of one cycle per metre of body length (measured on the farm animals' feet: a walk sweeps 0.28 of the
# body, a run 0.49; divided by the time a foot stays down) and the cycles a second they may play at
STRIDE = {"walkslow": 0.6, "walk": 0.62, "run": 1.4, "swim": 0.8, "gait": 0.7}
RATE = {"walkslow": (0.3, 1.6), "walk": (0.4, 2.2), "run": (0.8, 3.2), "swim": (0.5, 3.0), "gait": (0.5, 3.2)}
GAITS = ("walk", "run", "path", "drive", "ride", "orbit", "drift")


def _phrase(text: str) -> set[str]:
    return set(_words(text))


@dataclass
class Shelf:
    root: Path
    models: list
    _rows: list | None = field(default=None, repr=False, compare=False)

    def _table(self) -> list:
        """(id, model, words of its name) of every usable model, sorted by id; worked out once."""
        if self._rows is None:
            rows = []
            for model in sorted(self.models, key=lambda m: str(m.get("id", ""))):
                if not isinstance(model, dict) or model.get("note") or not isinstance(model.get("file"), str):
                    continue
                if model.get("format") not in ("fbx", "gltf", "glb"):
                    continue
                rows.append((str(model["id"]), model, _phrase(model.get("name", ""))))
            self._rows = rows
        return self._rows

    def _candidates(self, phrases, avoid=(), material: str = "") -> list[tuple[str, dict]]:
        """The models named like one phrase; with a material asked, only those whose name or tags say it."""
        wanted = [_phrase(p) for p in phrases]
        out = []
        for model_id, model, named in self._table():
            if any(words and words <= named for words in wanted) and not (set(avoid) & named):
                tags = set().union(*(_phrase(t) for t in model.get("tags") or () if isinstance(t, str)))
                if material_fit(material, named | tags) >= 0:
                    out.append((model_id, model))
        return out

    @staticmethod
    def _extent(model_id: str, model: dict) -> tuple | None:
        raw = EXTENTS.get(model_id) or model.get("approx_size_m")
        if not raw or len(raw) != 3 or not all(isinstance(v, (int, float)) and v > 0 for v in raw):
            return None
        return tuple(float(v) for v in raw)

    @staticmethod
    def _pick(model_id: str, model: dict, extra: dict) -> Pick:
        turn = 90.0 if model.get("pack") in FACING_MINUS_Y else 0.0
        data = {"turn_deg": turn, **extra}
        clips = [str(c) for c in model.get("animations") or () if isinstance(c, str)]
        if clips:
            data["clips"] = clips
        if model.get("pack") == "quaternius_cars":
            data["wheels"] = True
        return Pick(model_id, "model", {str(model["format"]): model["file"]}, (), QUATERNIUS, data)

    def for_item(self, key: str, size, seed: int = 0, name: str = "", color=None, material: str = ""):
        """
        (pick, size) of the model a library item takes, None when the packs have none that fits. size is the
        item's size as resolved (a size word scales it): an animal takes its real length and the model's own
        proportions, a model in metres (cars, buildings, the glTF nature) keeps its real size and must be alike the
        item's, the others are fitted into the item's box. color: the colour asked for (items with a recolour).
        material: a material asked for, that the model's name or tags must say (assets.MATERIAL_TAGS).
        """
        want = WANTS.get(key)
        if want is None or key not in ITEMS:
            return None
        item = ITEMS[key]
        names = want.names
        for pattern, hinted in HINTS.get(key, ()):
            if re.search(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", normalise(name)):
                names = hinted
                break
        factor = max(size) / max(item.size)
        scored = []
        for model_id, model in self._candidates(names, want.avoid, material):
            extent = self._extent(model_id, model)
            if extent is not None and model.get("pack") in FACING_MINUS_Y:
                extent = (extent[1], extent[0], extent[2])
            if extent is None:
                real = tuple(size)
            elif item.group == "animal" or want.length:
                length = (want.length or item.size[0]) * factor
                real = tuple(v * length / extent[0] for v in extent)
            elif model.get("pack") in METRIC:
                if not _alike(extent, item.size):
                    continue
                real = tuple(v * factor for v in extent)
            else:
                real = tuple(size)
            scored.append((10 if extent is not None else 0, model_id, model, real))
        if not scored:
            return None
        top = max(score for score, *_ in scored)
        best = [row for row in scored if row[0] == top]
        _score, model_id, model, real = best[seed % len(best)]
        extra = {}
        if want.recolour and color is not None:
            extra[want.recolour] = [round(float(c), 4) for c in color]
        return self._pick(model_id, model, extra), tuple(round(v, 4) for v in real)

    def named(self, name: str, seed: int = 0, material: str = ""):
        """(pick, real size) for a name the library does not know: a model in metres whose name holds its words
        (and whose name or tags say the material asked, if one is)."""
        text = normalise(name)
        phrases = [english for english, pattern in EXTRA_WORDS.items()
                   if re.search(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", text)] or [text]
        for phrase in phrases:
            found = [(model_id, model) for model_id, model in self._candidates((phrase,), SEASONS, material)
                     if model.get("pack") in METRIC and self._extent(model_id, model)]
            if found:
                model_id, model = found[seed % len(found)]
                extent = self._extent(model_id, model)
                if model.get("pack") in FACING_MINUS_Y:
                    extent = (extent[1], extent[0], extent[2])
                return self._pick(model_id, model, {}), tuple(round(v, 4) for v in extent)
        return None


def clip_for(asset: dict, motion: dict | None, size) -> dict | None:
    """
    Which clip an animated model plays: {"name", "hz" (cycles a second, 0 = the clip's own pace), "phase" (0-1)}, or
    {"gait": {"stride", "duty"}} for a rig without a walk clip (its feet step in time, its idle clip plays under).
    A swimmer swims, faster with its speed; a walker walks, slowly or not, and a runner runs, the legs in step with
    the speed (a cycle covers STRIDE times the body's length); a still animal idles. None: no clip.
    """
    clips = {str(name).split("|")[-1].lower(): str(name) for name in asset.get("clips") or ()}
    clips.update(asset.get("clip_roles") or {})          # a downloaded rig's "Horse_Walk" is its walk (assets_user)
    if not clips:
        return None
    motion = motion or {}
    kind = str(motion.get("kind", ""))
    speed = max(0.0, float(motion.get("speed", 0.0) or 0.0))
    length = max(1e-3, float(size[0]))
    phase = round((float(motion.get("phase", 0.0)) / (2 * math.pi)) % 1.0, 4)

    def rate(clip: str) -> float:
        low, high = RATE[clip]
        return round(min(high, max(low, speed / (STRIDE[clip] * length))), 4)

    if "swim" in clips:
        moving = (kind == "swim" or kind in GAITS) and speed > 0
        return {"name": clips["swim"], "hz": rate("swim") if moving else RATE["swim"][0], "phase": phase}
    if kind in GAITS and speed > 0:
        ratio = speed / length
        running = kind == "run" or (kind != "walk" and ratio > 1.6)      # a walk asked for is never a run
        if running:
            order = ("run", "walk", "walkslow")
        elif ratio < 0.3:
            order = ("walkslow", "walk")
        else:
            order = ("walk", "walkslow")
        for clip in order:
            if clip in clips:
                return {"name": clips[clip], "hz": rate(clip), "phase": phase}
        out = {"gait": {"stride": round(STRIDE["gait"] * length * (1.6 if running else 1.0), 4),
                        "duty": 0.4 if running else 0.6}, "phase": phase}
        if "idle" in clips:
            out["name"] = clips["idle"]
        return out
    if "idle" in clips:
        return {"name": clips["idle"], "hz": 0.0, "phase": phase}
    return None


CLIP_OF_ACTION = {"run": ("run", "walk", "walkslow"), "walk": ("walk", "walkslow"), "swim": ("swim",),
                  "fly": ("fly",)}
POSES = ("graze", "drink")                  # still acts with the head down (blender_side asset_models.pose)


def matched_speed(asset: dict | None, action: str, size, speed: float) -> float:
    """
    The speed of a travel act at which its clip plays at a pace it can (RATE) with the legs in step (STRIDE): the
    asked speed when the clip can keep up, else the nearest speed it can. No clip: the asked speed.
    """
    clips = {str(name).split("|")[-1].lower() for name in (asset or {}).get("clips") or ()}
    length = max(1e-3, float(size[0]))
    for clip in CLIP_OF_ACTION.get(action, ()):
        if clip in clips:
            low, high = RATE[clip]
            hz = min(high, max(low, speed / (STRIDE[clip] * length)))
            return round(hz * STRIDE[clip] * length, 4)
    return round(speed, 4)


def acts_for(asset: dict, motion: dict | None, size) -> dict | None:
    """
    The clips of a sequence (motion kind "sequence", sequence.py): one per act, at the rate its speed asks (a travel)
    or the idle clip at its own pace (a still act), each from t0 to t1 seconds; grazing and drinking add a pose (the
    head down to the ground over the idle). None when the model has no clips.
    """
    clips = {str(name).split("|")[-1].lower(): str(name) for name in asset.get("clips") or ()}
    if not clips or not motion or motion.get("kind") != "sequence":
        return None
    length = max(1e-3, float(size[0]))
    phase = round((float(motion.get("phase", 0.0)) / (2 * math.pi)) % 1.0, 4)
    acts, poses = [], []
    for act in motion.get("acts") or []:
        action, speed = act["action"], float(act.get("speed") or 0.0)
        clip = next((c for c in CLIP_OF_ACTION.get(action, ()) if c in clips), "") if speed > 0 else ""
        if clip:
            hz = round(speed / (STRIDE[clip] * length), 4)
            made = {"name": clips[clip], "hz": hz, "t0": act["t0"], "t1": act["t1"], "stride": STRIDE[clip]}
        elif "idle" in clips:
            made = {"name": clips["idle"], "hz": 0.0, "t0": act["t0"], "t1": act["t1"]}
        else:
            made = None
        if made and acts and (acts[-1]["name"], acts[-1]["hz"]) == (made["name"], made["hz"]):
            acts[-1]["t1"] = made["t1"]                     # the same clip at the same pace goes on
        elif made:
            acts.append(made)
        if action in POSES:
            poses.append({"pose": action, "t0": act["t0"], "t1": act["t1"]})
    return {"acts": acts, "poses": poses, "blend": float(motion.get("blend", 0.6)), "phase": phase}


def load_shelf(assets_dir: str | os.PathLike | None) -> Shelf | None:
    """The Quaternius index under assets_dir; None when it is missing, unreadable or not CC0 (cached by mtime)."""
    if not assets_dir:
        return None
    root = Path(os.path.expanduser(str(assets_dir))) / QUATERNIUS
    path = root / INDEX
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    cached = _CACHE.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    shelf = None
    if isinstance(data, dict) and data.get("source") == QUATERNIUS and isinstance(data.get("models"), list):
        packs = data.get("packs") if isinstance(data.get("packs"), dict) else {}
        free = {name for name, pack in packs.items() if isinstance(pack, dict) and "CC0" in str(pack.get("licence"))}
        models = [m for m in data["models"] if isinstance(m, dict) and m.get("pack") in free]
        shelf = Shelf(root, models) if models else None
    _CACHE[str(path)] = (stamp, shelf)
    return shelf
