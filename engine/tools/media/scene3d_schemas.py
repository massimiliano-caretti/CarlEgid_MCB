"""
Description, input and output schemas of create_3d_scene (engine/tools/media/scene3d.py). The input is flat on
purpose (a 9B model fills flat fields well, and every token travels with each request that offers the tool); to_spec()
maps it onto the nested spec of engine/formats/scene3d/spec.py, which validates it (the nested form is accepted too).
Objects carry their colour, material and size words in their name ("small red glass vase": engine/formats/scene3d/
library.py reads them); the older flat fields (time_of_day, clouds, gulls, glb, pace...) are still accepted.
"""

from __future__ import annotations

from engine.formats.scene3d.spec import ACTOR_KINDS, LIGHTS, MOTIONS, MOVES, QUALITIES, RELATIONS, SETTINGS, SHOTS

DESCRIPTION = (
    "A NEW 3D video (MP4 + poster) rendered by Blender; takes minutes of GPU. Any scene: a setting, objects by "
    "plain name with their colour or material (\"red glass vase\") placed on, in or next to others, motions, light, "
    "synthetic people, one camera shot. Set only what was asked; never real or named people. Over the length limit "
    "nothing is made: you get the limit."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "seconds": {"type": "number", "default": 8, "description": "Video length"},
        "setting": {"type": "string", "enum": list(SETTINGS), "description": "Place"},
        "light": {"type": "string", "enum": list(LIGHTS), "description": "Lighting"},
        "objects": {"type": "array", "description": "Things in the scene", "items": {"type": "object", "properties": {
            "what": {"type": "string", "description": "Name, e.g. goldfish, round table"},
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
        "partial": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["files", "video", "seconds", "frames", "fps", "resolution", "engine"],
}

# flat argument -> (path in the nested spec)
FLAT = {"place": ("environment", "kind"), "setting": ("environment", "kind"), "light": ("environment", "light"),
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
