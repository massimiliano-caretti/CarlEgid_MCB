"""
The model writes the Blender code of an object the library does not know (TODO_LIST OBJ-1, strategy C approved by
the owner 2026-12-17): the words of that exchange, pure Python (no I/O, no model, no Blender).

    size_prompt(name) -> str                       first, alone: the object's real size (a short question a small
    parse_size(answer) -> (x, y, z) | None         model answers better than inside a coding task)
    prompt(name, materials, size) -> str           the code's request: its contract, the size given
    fix_prompt(name, code, problems) -> str        the same code back with what went wrong (the checks' numbers, the
                                                   Blender error and its line, what the preview showed), with the
                                                   Blender API facts behind a known error (API_HINTS)
    extract(answer) -> str                         the code of the model's answer ("" when there is none)
    key(name, seed) -> str                         the request's cache key: the same request gives the same object
    verdict(answer) -> (looks_right | None, why)   the vision model's reading of the preview

The contract (blender_side/code_rules.py checks it, blender_side/object_mesh.py measures the result) is the same for
any object: SIZE in metres with the front along +X, standing on z = 0, centred on x = y = 0, parts named with a
material and a colour, randomness only from rng. Nothing here knows one kind of object.
"""

from __future__ import annotations

import hashlib
import json
import re

from engine.formats.scene3d.blender_side.code_rules import MAX_SIZE_M, MIN_SIZE_M
from engine.formats.scene3d.library import normalise

PROMPT_VERSION = 5                  # part of the cache key: a new contract makes new objects
CODE_BLOCK = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL | re.IGNORECASE)

SIZE_PROMPT = """How big is a real {name}? Give its typical real-world size in metres as JSON:
{{"length": ..., "depth": ..., "height": ...}}
length = front to back (its front is where it faces or moves), depth = side to side, height = bottom to top.
Answer with the JSON only."""

PROMPT = """Write Python code that builds a 3D model of: "{name}", from simple pieces.

The code calls a ready function, part(), once for each piece (it is already defined: do not define it, do not import
anything for it, do not use bpy):
    part(shape, name, size, at=(x, y, z), turn=(rx, ry, rz), material="plastic", color=(r, g, b), top=1.0)
  shape     "box", "cylinder", "cone", "sphere" or "torus"
  size      the piece's full extent (x, y, z) in metres; a cylinder or cone: (diameter, diameter, height)
  at        the piece's centre, in metres
  turn      degrees about X, Y, Z; a cylinder stands along Z, turn=(0, 90, 0) lays it along X
  material  one of {materials}
  color     (r, g, b), values from 0 to 1
  top       cylinder or cone only: the top radius as a share of the bottom one (0 = a point)

The whole object: real size {size} metres (length along X, depth along Y, height along Z), standing on z = 0,
centred on x = 0 and y = 0, its front towards +X. Use enough pieces to make it recognisable (usually 4 to 20).

The answer has this form; piece_a and piece_b only show the form: write the real pieces of the {name}, with
their own shapes, sizes and places, and nothing that is not part of it.
```python
import math

SIZE = {size}


def build(rng):
    part("box", "piece_a", (0.2, 0.1, 0.1), at=(0, 0, 0.05), material="plastic", color=(0.5, 0.5, 0.5))
    part("sphere", "piece_b", (0.1, 0.1, 0.1), at=(0.05, 0, 0.15), material="plastic", color=(0.5, 0.5, 0.5))
```
rng is a random.Random for any variation. Answer with one ```python code block and nothing else."""

FIX = """The Blender code below, written for "{name}", did not pass:
{problems}

Rewrite the WHOLE code so it passes, keeping the same form: SIZE in metres with the front along +X, def
build(rng) calling the ready part(shape, name, size, at=..., turn=..., material=..., color=..., top=...) once per
piece (do not define part, do not use bpy), standing on z = 0, centred on x = y = 0. Answer with one ```python code
block and nothing else.

```python
{code}
```"""

LOOK = ("This picture is a 3D model rendered alone, seen from its front-left; it is meant to be: {name}. Answer "
        "YES if a person would recognise it as that, or NO followed by one short line saying what is wrong.")


# Blender API facts behind errors small models make (what the error means, never what to build): pattern -> fact
API_HINTS = (
    (r"'set' object|object is not subscriptable|has no attribute 'object'",
     "bpy.ops operators return a set like {'FINISHED'}: the new object is bpy.context.active_object"),
    (r"context is incorrect|poll\(\) failed",
     "an operator needs the right context: prefer bpy.data.meshes.new + obj = bpy.data.objects.new(name, mesh) + "
     "bpy.context.collection.objects.link(obj), or bmesh, over mode switches"),
    (r"unexpected keyword argument '(\w+)'", "that argument does not exist in Blender 5: remove it or use the "
     "documented ones (radius, depth, size, location, rotation, scale, vertices)"),
)


def size_prompt(name: str) -> str:
    return SIZE_PROMPT.format(name=name.strip()[:120])


def parse_size(answer: str) -> tuple[float, float, float] | None:
    """(length, depth, height) in metres from the size answer, None when it gives no usable size."""
    text = answer or ""
    values = []
    for field in ("length", "depth", "height"):
        found = re.search(rf'"?{field}"?\s*[:=]\s*(-?\d+(?:\.\d+)?)', text, re.IGNORECASE)
        values.append(float(found.group(1)) if found else None)
    if None in values:
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)][:3]
        values = numbers if len(numbers) == 3 else []
    if len(values) != 3 or not all(MIN_SIZE_M <= v <= MAX_SIZE_M for v in values):
        return None
    return tuple(round(v, 4) for v in values)


def prompt(name: str, materials, size: tuple[float, float, float] | None = None) -> str:
    written = "({:g}, {:g}, {:g})".format(*size) if size else "(length, depth, height): your best estimate"
    return PROMPT.format(name=name.strip()[:120], materials=", ".join(materials), size=written)


def fix_prompt(name: str, code: str, problems) -> str:
    problems = list(problems)
    facts = [fact for pattern, fact in API_HINTS if any(re.search(pattern, p, re.IGNORECASE) for p in problems)]
    lines = "\n".join([f"- {problem}" for problem in problems] + [f"- Note: {fact}" for fact in facts])
    return FIX.format(name=name.strip()[:120], problems=lines, code=code.strip())


def look_question(name: str) -> str:
    return LOOK.format(name=name.strip()[:120])


def extract(answer: str) -> str:
    """The longest fenced code block of the answer, else the answer itself when it reads as code, else ""."""
    answer = answer or ""
    blocks = CODE_BLOCK.findall(answer)
    if blocks:
        return max(blocks, key=len).strip() + "\n"
    if "def build" in answer and "SIZE" in answer:
        return answer.strip() + "\n"
    return ""


def key(name: str, seed: int) -> str:
    """The request's identity (the normalised name and the seed; the contract's version): 16 hex characters."""
    text = json.dumps([PROMPT_VERSION, normalise(name), int(seed)], separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def verdict(answer: str) -> tuple[bool | None, str]:
    """(True, "") for a YES, (False, why) for a NO, (None, the answer) when it says neither."""
    text = " ".join((answer or "").split())
    head = re.match(r"[\W_]*(yes|no|si|sì)\b[\s.,:;!-]*(.*)", text, re.IGNORECASE)
    if not head:
        return None, text[:200]
    if head.group(1).lower() == "no":
        return False, head.group(2)[:200] or "the preview does not show it"
    return True, ""
