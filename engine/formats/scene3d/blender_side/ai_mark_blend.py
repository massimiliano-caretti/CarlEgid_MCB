"""
The "AI-generated" mark inside a .blend (TODO_LIST OBJ-2; runs inside Blender, bpy passed in, never imported here).

A .blend can only be written by Blender itself, so the mark is set inside the background run that builds the scene,
right before the file is saved (main.export): never by a byte rewriter afterwards. It carries the fields the glTF
mark carries (engine/storage/ai_mark_3d.py; a test keeps the two equal), in two places a person sees on reopening:

    every scene's custom property "carlegid_ai_mark"   Properties > Scene > Custom Properties
    the text datablock "CarlEgid AI mark"             the Text Editor (kept with a fake user, so always saved)

mark(bpy_data, route, blender="") -> fields      idempotent: the same property and the same one text block, rewritten
read(bpy_data) -> fields | None                   what a reopened file carries ({} parts missing = None)

The one writer for every .blend: main.export imports it, and create_3d_model's script, a single file the person can
run anywhere, carries this module's code (mesh3d/scene/writers.py takes what follows the __future__ line). So no
engine import, and nothing here may need the rest of the package: the constants are repeated here on purpose.
"""

from __future__ import annotations

import json

DIGITAL_SOURCE_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
TEXT = "Generated with AI (CarlEgid)"
SOURCE_KEY = "Iptc4xmpExt:DigitalSourceType"
CREATOR_KEY, COMMENT_KEY, ROUTE_KEY = "xmp:CreatorTool", "carlegid:comment", "carlegid:route"
CREATOR = "CarlEgid"
GENERATOR_MARK = "CarlEgid (AI-generated)"
ROUTES = ("library", "code", "photo")            # procedural builder | code written by the model | from a photograph
PROPERTY = "carlegid_ai_mark"
TEXT_NAME = "CarlEgid AI mark"


class MarkError(RuntimeError):
    """The mark could not be set: the caller must not save an unmarked file."""


def fields(route: str, blender: str = "") -> dict:
    """The mark's fields; an unknown route is refused (a mark never records a route that does not exist)."""
    if route not in ROUTES:
        raise MarkError(f"unknown 3D route {route!r}: one of {ROUTES}")
    generator = f"Blender {blender} + {GENERATOR_MARK}" if blender else GENERATOR_MARK
    return {"generator": generator, SOURCE_KEY: DIGITAL_SOURCE_TYPE, CREATOR_KEY: CREATOR, COMMENT_KEY: TEXT,
            ROUTE_KEY: route}


def mark(bpy_data, route: str, blender: str = "") -> dict:
    """Every scene and the one text block carry the mark (set again, never added twice)."""
    values = fields(route, blender)
    if not len(bpy_data.scenes):
        raise MarkError("no scene to mark")
    for scene in bpy_data.scenes:
        scene[PROPERTY] = dict(values)
    text = bpy_data.texts.get(TEXT_NAME)
    if text is None:
        text = bpy_data.texts.new(TEXT_NAME)
    text.clear()
    text.write(json.dumps(values, indent=1, sort_keys=True) + "\n")
    text.use_fake_user = True                    # saved even though nothing uses it
    if read(bpy_data) != values:
        raise MarkError("the mark did not hold after it was set")
    return values


def read(bpy_data) -> dict | None:
    """The mark a file carries: the scenes' property and the text block agreeing, else None."""
    text = bpy_data.texts.get(TEXT_NAME)
    if text is None or not len(bpy_data.scenes):
        return None
    try:
        written = json.loads(text.as_string())
    except ValueError:
        return None
    for scene in bpy_data.scenes:
        found = scene.get(PROPERTY)
        if found is None:
            return None
        found = found.to_dict() if hasattr(found, "to_dict") else dict(found)
        if found != written:
            return None
    return written if written.get(SOURCE_KEY) == DIGITAL_SOURCE_TYPE else None
