"""
A model's spec made physically sensible before the request completion and the layout read it (pure Python,
deterministic, idempotent: a tidy spec comes back unchanged). General rules, never special cases of one sentence:

    tidy(spec) -> (spec, notes)

    1. split      a compound name "X containing Y", "X with Y inside", "X holding Y", "X con dentro Y", "X che
                  contiene Y" (library_words.HOLDS_WORDS, INSIDE_WORDS) is two things: X the container, Y its own
                  object `in` X (`on` X when X is furniture); "one", "two", "un", "due" before Y are its count. A Y
                  the scene already has is put in X instead of being added twice.
    2. refer      an `of` that names a library thing the scene does not have adds it, once ("the bowl on the round
                  table" with no table: a round table); an `of` naming a shape of a thing the scene has in no shape
                  ("round table" for the scene's "table") gives that thing the shape.
    3. relations  `in` a support that is no container (a table, a shelf, a desk) is `on` it; `above` for a thing
                  that does not live in the air is `on` a support (it would float). Containment written backwards
                  (a container `around` a thing that fits inside it, or `in` a thing that holds nothing: "the bowl
                  around the goldfish") is the thing `in` the container; the container takes the place the thing
                  had (the fish on the table: the bowl on the table).
    4. motions    a motion the thing cannot do (capabilities.can_do: a bowl does not swim, a table does not walk)
                  goes to what it holds if that can do it (the goldfish in the bowl swims), else it is dropped with
                  a note: a container never moves.

Every physical fact comes from the capabilities table (capabilities.py), never from an item's name.
"""

from __future__ import annotations

import dataclasses
import re
from functools import lru_cache

from engine.formats.scene3d.capabilities import can_do, capability
from engine.formats.scene3d.completion import _allowed, _key
from engine.formats.scene3d.completion import target_index as _target
from engine.formats.scene3d.library import ITEMS, family, normalise, shape_of
from engine.formats.scene3d.library_words import HOLDS_WORDS, INSIDE_WORDS, WITH_WORDS
from engine.formats.scene3d.spec import MAX_COUNT, MAX_INSTANCES, MAX_OBJECTS, SceneObject, SceneSpec

NUMBERS = {"a": 1, "an": 1, "one": 1, "un": 1, "uno": 1, "una": 1, "une": 1, "ein": 1, "eine": 1, "einen": 1,
           "two": 2, "due": 2, "deux": 2, "dos": 2, "zwei": 2, "three": 3, "tre": 3, "trois": 3, "tres": 3,
           "drei": 3, "four": 4, "quattro": 4, "quatre": 4, "cuatro": 4, "vier": 4, "five": 5, "cinque": 5,
           "cinq": 5, "cinco": 5, "funf": 5}
ARTICLES = frozenset("the some il lo la i gli le l les los las el der die das den dem di del della dei degli delle "
                     "of de du des qualche alcuni alcune".split())
RELATED = ("in", "on")


@lru_cache(maxsize=1)
def _patterns() -> tuple[re.Pattern, re.Pattern]:
    holds = re.compile(rf"(?<![a-z0-9])(?:{HOLDS_WORDS})(?![a-z0-9])")
    inside = re.compile(rf"^(.*?)(?<![a-z0-9])(?:{WITH_WORDS})(?![a-z0-9])(.+?)(?<![a-z0-9])(?:{INSIDE_WORDS})\s*$")
    return holds, inside


def _counted(text: str) -> tuple[str, int]:
    """("goldfish", 2) of "two goldfish"; the articles before a thing dropped."""
    words = text.split()
    count = 1
    while words and (words[0] in NUMBERS or words[0] in ARTICLES or words[0].isdigit()):
        word = words.pop(0)
        if word.isdigit():
            count = max(1, min(MAX_COUNT, int(word)))
        elif word in NUMBERS:
            count = NUMBERS[word]
    return " ".join(words), count


def compound(name: str) -> tuple[str, str, int] | None:
    """(the container, what it holds, how many) of a compound name, None when it is one thing."""
    text = normalise(name)
    holds, inside = _patterns()
    found = holds.search(text)
    if found:
        outer, rest = text[:found.start()], text[found.end():]
    else:
        match = inside.match(text)
        if not match:
            return None
        outer, rest = match.group(1), match.group(2)
    outer = outer.strip()
    held, count = _counted(rest.strip())
    if not outer or not held:
        return None
    holder, thing = _key(outer), _key(held)
    if not holder or not thing or holder == thing:
        return None
    able = capability(holder)
    if not (able.container or able.support) or max(ITEMS[thing].size) >= max(ITEMS[holder].size):
        return None
    return outer, held, count


def _split(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    for index in range(len(objects)):
        obj = out[index]
        parts = compound(obj.name)
        if parts is None:
            continue
        outer, held, count = parts
        relation = "in" if capability(_key(outer)).container else "on"
        out[index] = dataclasses.replace(obj, name=outer)
        for other in range(len(out)):                       # what pointed at the compound points at the container
            if other != index and out[other].of and normalise(out[other].of) == normalise(obj.name):
                out[other] = dataclasses.replace(out[other], of=outer)
        thing = _key(held)
        same = next((i for i, o in enumerate(out) if i != index and _key(o.name)
                     and family(_key(o.name)) == family(thing)), None)
        if same is not None:
            if not out[same].where:
                out[same] = dataclasses.replace(out[same], where=relation, of=outer)
            notes.append(f"{obj.name!r} read as a {outer} with the {out[same].name} {relation} it")
            continue
        if len(out) >= MAX_OBJECTS or sum(o.count for o in out) + count > MAX_INSTANCES:
            notes.append(f"{obj.name!r}: no room for the {held} in the scene")
            continue
        out.append(SceneObject(name=held, count=count, where=relation, of=outer))
        notes.append(f"{obj.name!r} read as a {outer} with {count} {held} {relation} it")
    return out


def _refer(objects: list[SceneObject], kind: str, notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    for index in range(len(objects)):
        obj = out[index]
        if not obj.of or obj.where in ("", "scattered"):
            continue
        key = _key(obj.of)
        found = _target(out, obj.of, index)
        if found is None:
            if not key or not _allowed(key, kind):          # never people, kit items, the sky (completion's rule)
                continue
            if len(out) >= MAX_OBJECTS or sum(o.count for o in out) >= MAX_INSTANCES:
                continue
            out.append(SceneObject(name=obj.of))
            notes.append(f"added: {obj.of}, which the {obj.name} names")
            continue
        shape = shape_of(obj.of)
        other = out[found]
        if shape and not shape_of(other.name) and key and _key(other.name) and \
                family(_key(other.name)) == family(key):
            renamed = obj.of
            for k, o in enumerate(out):                    # everything that pointed at it follows the new name
                if o.of and _target(out, o.of, k) == found:
                    out[k] = dataclasses.replace(o, of=renamed)
            out[found] = dataclasses.replace(other, name=renamed)
            notes.append(f"{other.name} made {shape}, as {obj.of!r} says")
    return out


def _inverted(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    """A container `around` what fits inside it (or `in` what holds nothing) holds it: the relation turned round."""
    out = list(objects)
    for index in range(len(out)):
        obj = out[index]
        found = _target(out, obj.of, index) if obj.where in ("around", "in") and obj.of else None
        if found is None:
            continue
        outer, inner = _key(obj.name), _key(out[found].name)
        if not outer or not inner or not capability(outer).container:
            continue
        held = capability(inner)
        if max(ITEMS[inner].size) >= max(ITEMS[outer].size) or held.container or \
                (obj.where == "in" and held.support):
            continue
        thing = out[found]
        before = _target(out, thing.of, found) if thing.where and thing.of else None
        where, of = (thing.where, thing.of) if before is not None and before != index else ("", "")
        out[index] = dataclasses.replace(obj, where=where, of=of)
        out[found] = dataclasses.replace(thing, where="in", of=obj.name)
        notes.append(f"{obj.name} {obj.where} the {thing.name}: the {thing.name} put in it")
    return out


def _relations(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    for index, obj in enumerate(out):
        found = _target(out, obj.of, index) if obj.of else None
        if found is None:
            continue
        own, target = capability(_key(obj.name)), capability(_key(out[found].name))
        if obj.where == "in" and not target.container and target.support:
            out[index] = dataclasses.replace(obj, where="on")      # "in" a table: on it
        elif obj.where == "above" and own.lives in ("ground", "surface") and target.support:
            out[index] = dataclasses.replace(obj, where="on")
            notes.append(f"{obj.name}: it cannot float, put on the {out[found].name}")
    return out


def _motions(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    for index, obj in enumerate(out):
        key = _key(obj.name) or "primitive"
        if obj.motion == "none" or can_do(key, obj.motion):
            continue
        held = [i for i, o in enumerate(out) if i != index and o.where in RELATED and o.of
                and _target(out, o.of, i) == index]
        taker = next((i for i in held if out[i].motion == "none"
                      and can_do(_key(out[i].name) or "primitive", obj.motion)), None)
        if taker is not None:
            out[taker] = dataclasses.replace(out[taker], motion=obj.motion)
            notes.append(f"{obj.name}: cannot {obj.motion}; the {out[taker].name} in it does")
        else:
            notes.append(f"{obj.name}: cannot {obj.motion}, kept still")
        out[index] = dataclasses.replace(obj, motion="none")
    return out


def tidy(spec: SceneSpec) -> tuple[SceneSpec, list[str]]:
    """The spec with the four rules of the module docstring applied, and a note of each change."""
    if not spec.objects:
        return spec, []
    notes: list[str] = []
    objects = _split(list(spec.objects), notes)
    objects = _refer(objects, spec.environment.kind, notes)
    objects = _relations(_inverted(objects, notes), notes)
    objects = _motions(objects, notes)
    if tuple(objects) == spec.objects:
        return spec, notes
    return dataclasses.replace(spec, objects=tuple(objects)), notes
