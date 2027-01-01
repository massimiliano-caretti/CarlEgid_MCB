"""
Description, input and output schemas of create_3d_scene (engine/tools/media/scene3d.py). The input is flat on
purpose (a 9B model fills flat fields well, and every token travels with each request that offers the tool); to_spec()
maps it onto the nested spec of engine/formats/scene3d/spec.py, which validates it (the nested form is accepted too).
Objects carry their colour, material and size words in their name ("small red glass vase": engine/formats/scene3d/
library.py reads them); the older flat fields (time_of_day, clouds, gulls, glb, pace...) are still accepted, and so
are two fields the schema does not advertise (their tokens would travel with every request): `features` (more
landscapes in one setting: ["lake", "mountains"]) and an object's `then` / `sequence` (what it does over time).

choice_words(arguments) maps the model's own words onto the declared choices before the strict check (the tool's
Tool.choice_words hook, engine/tools/framework/arguments.py): a setting "forest with a lake" is setting forest plus
the feature lake, "bosco" is forest, an object's motion "run then graze" is motion run then graze. A word that means
nothing the tool can make is left as written, and the strict check names the valid choices.
"""

from __future__ import annotations

from engine.formats.scene3d.spec import (ACTOR_KINDS, LIGHT_WORDS, LIGHTS, MOTION_WORDS, MOTIONS, MOVE_WORDS, MOVES,
                                         QUALITIES, RELATION_WORDS, RELATIONS, SETTINGS, SHOTS, SpecError,
                                         motion_and_sequence, setting_of)

# the settings the schema lists: the others are a meadow with that feature (hills, a river), which choice_words maps
SHOWN_SETTINGS = tuple(kind for kind in SETTINGS if kind not in ("hills", "river"))

DESCRIPTION = (
    "A NEW 3D video (MP4 + poster) rendered by Blender; minutes of GPU. Any scene: a setting, objects by "
    "plain name with their colour or material (\"red glass vase\") on, in or next to others, live animals, "
    "motions, light, synthetic people, one camera shot. Set only what was asked; never real or named people. Over the "
    "length limit nothing is made: you get the limit."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "seconds": {"type": "number", "default": 8, "description": "Video length"},
        "setting": {"type": "string", "enum": list(SHOWN_SETTINGS), "description": "Place"},
        "light": {"type": "string", "enum": list(LIGHTS), "description": "Lighting"},
        "objects": {"type": "array", "description": "Things in the scene", "items": {"type": "object", "properties": {
            "what": {"type": "string", "description": "Name, e.g. cat, round table"},
            "count": {"type": "integer", "description": "How many"},
            "where": {"type": "string", "enum": list(RELATIONS), "description": "Relation to of"},
            "of": {"type": "string", "description": "The other object's name"},
            "motion": {"type": "string", "enum": list(MOTIONS), "description": "Movement"}}}},
        "people": {"type": "array", "description": "Synthetic people", "items": {
            "type": "object", "properties": {
                "kind": {"type": "string", "enum": list(ACTOR_KINDS), "description": "Activity"},
                "count": {"type": "integer", "description": "1-30"}}}},
        "shot": {"type": "string", "enum": list(SHOTS), "description": "Camera"},
        "move": {"type": "string", "enum": list(MOVES), "description": "Camera motion"},
        "waves": {"type": "number", "description": "Sea 0-1"},
        "quality": {"type": "string", "enum": list(QUALITIES), "description": "preview fastest, high slowest"},
    },
}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "files": {"type": "array", "items": {"type": "string"}},
        "video": {"type": "string"},
        "seconds": {"type": "number"},
        "frames": {"type": "integer"},
        "fps": {"type": "integer"},
        "resolution": {"type": "string"},
        "engine": {"type": "string"},
        "device": {"type": "string"},
        "timings": {"type": "object", "additionalProperties": {"type": "number"}},
        "notes": {"type": "array", "items": {"type": "string"}},
        "pacing": {"type": "string"},                                  # the probe's pace and the plan it chose
        "partial": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "object"}},        # fidelity.gaps: what the libraries lacked
        "credits": {"type": "array", "items": {"type": "object"}},     # downloaded assets shown, with their licence
    },
    "required": ["files", "video", "seconds", "frames", "fps", "resolution", "engine"],
}

# flat argument -> (path in the nested spec)
FLAT = {"place": ("environment", "kind"), "setting": ("environment", "kind"), "light": ("environment", "light"),
        "features": ("environment", "features"),
        "waves": ("environment", "sea", "waves"),
        "time_of_day": ("environment", "sky", "time_of_day"), "clouds": ("environment", "sky", "clouds"),
        "sun": ("environment", "sky", "sun"), "people": ("actors", "groups"), "direction": ("actors", "direction"),
        "gulls": ("birds", "count"), "shot": ("camera", "shot"), "move": ("camera", "move"),
        "follow": ("camera", "follow"),
        "glb": ("outputs", "glb"), "blend": ("outputs", "blend"), "poster": ("outputs", "poster")}
TOP = ("seconds", "fps", "quality", "resolution", "seed", "environment", "objects", "actors", "birds", "camera",
       "outputs")


def to_spec(arguments: dict) -> dict:
    """The nested spec dict of a call's arguments (flat fields placed, nested ones kept, flat ones win)."""
    spec: dict = {key: arguments[key] for key in TOP if key in arguments}
    for key, path in FLAT.items():
        if key not in arguments or arguments[key] is None:
            continue
        node = spec
        for part in path[:-1]:
            current = node.get(part)
            node[part] = dict(current) if isinstance(current, dict) else {}
            node = node[part]
        node[path[-1]] = arguments[key]
    for key in set(arguments) - set(TOP) - set(FLAT):
        spec[key] = arguments[key]                  # parse_spec refuses identity keys and notes the others as ignored
    return spec


def _word(value, choices: tuple, words: dict):
    """A declared choice for the model's word (synonym, other case, spaces), else the value as written."""
    if not isinstance(value, str) or value in choices:
        return value
    text = value.strip().lower().replace(" ", "_").replace("-", "_")
    found = words.get(text, text)
    return found if found in choices else value


def _light(value):
    """The light as one word; a phrase ("warm evening light") is the first of its words that means a light."""
    light = _word(value, LIGHTS, LIGHT_WORDS)
    if light in LIGHTS or not isinstance(value, str):
        return light
    known = (_word(word, LIGHTS, LIGHT_WORDS) for word in value.replace(",", " ").replace("_", " ").split())
    return next((word for word in known if word in LIGHTS), value)


def choice_words(arguments: dict) -> dict:
    """The call's arguments with the model's words mapped onto the declared choices (module docstring)."""
    out = dict(arguments)
    setting = out.get("setting")
    if isinstance(setting, str) and setting not in SHOWN_SETTINGS:
        kind, features = setting_of(setting)
        if kind and kind not in SHOWN_SETTINGS:                 # hills, a river: a meadow with them
            kind, features = "meadow", ("meadow", *features)
        if kind:
            out["setting"] = kind
            if len(features) > 1 and not out.get("features"):
                out["features"] = list(features[1:])
    out["light"] = _light(out.get("light"))
    out["move"] = _word(out.get("move"), MOVES, MOVE_WORDS)
    objects = out.get("objects")
    if isinstance(objects, list):
        mapped = []
        for entry in objects:
            if isinstance(entry, dict):
                entry = dict(entry, where=_word(entry.get("where"), RELATIONS, RELATION_WORDS))
                motion = entry.get("motion")
                if isinstance(motion, str) and _word(motion, MOTIONS, MOTION_WORDS) not in MOTIONS:
                    try:                              # "run then graze", "graze": a sequence of actions
                        found = motion_and_sequence(entry, "motion", [])
                    except SpecError:
                        found = None
                    if found is not None:
                        entry = dict(entry, motion=found["motion"])
                        if found["sequence"]:
                            entry["sequence"] = [f"{action}@{place}" if place else action
                                                 for action, place in found["sequence"]]
                else:
                    entry["motion"] = _word(motion, MOTIONS, MOTION_WORDS)
                entry = {key: value for key, value in entry.items() if value is not None}
            mapped.append(entry)
        out["objects"] = mapped
    return {key: value for key, value in out.items() if value is not None or key in arguments}
