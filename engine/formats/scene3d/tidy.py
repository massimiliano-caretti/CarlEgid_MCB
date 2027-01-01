"""
A model's spec made physically sensible before the request completion and the layout read it (pure Python,
deterministic, idempotent: a tidy spec comes back unchanged). General rules, never special cases of one sentence:

    tidy(spec) -> (spec, notes)

    0. count      a number before the thing in its name ("tre pesci rossi", "a pair of swans", "12 sedie": counts.py,
                  five languages, 1 to 30) is its count when the spec's count is 1, never above MAX_COUNT nor the
                  scene's MAX_INSTANCES; the number leaves the name either way (applied after the split).
    1. split      a compound name "X containing Y", "X with Y inside", "X holding Y", "X con dentro Y", "X che
                  contiene Y" (library_words.HOLDS_WORDS, INSIDE_WORDS) is two things: X the container, Y its own
                  object `in` X (`on` X when X is furniture); "one", "two", "un", "due" before Y are its count. A Y
                  the scene already has is put in X instead of being added twice.
    1b. relate    a relation phrase inside a name, "X on Y", "X sul Y", "X dentro Y", "X under Y", "X next to Y",
                  "Y con sopra X" (completion's RELATION_PHRASES, five languages) is two things: X keeps the name and
                  takes the relation from the phrase when its own is missing or impossible (completion.holds); Y is
                  its own object, added unless the scene has one of its kind. "wooden" of the table never reaches
                  the bowl, and neither the relation words nor Y's name are noted as not made.
    1c. merge     a thing said twice (same resolved item and asked details, no count asked, no different relation:
                  "spherical glass aquarium" and, from "spherical glass aquarium on wooden table", the same bowl
                  again) is kept once, with the relation and motion either says; a note says so.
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

from engine.formats.scene3d import variants
from engine.formats.scene3d.capabilities import can_do, capability
from engine.formats.scene3d.completion import _allowed, _filler, _key, _sane, holds, mentions
from engine.formats.scene3d.completion import _patterns as _request_words
from engine.formats.scene3d.completion import target_index as _target
from engine.formats.scene3d.counts import counted, number_at
from engine.formats.scene3d.library import (ITEMS, _compiled, family, match_item, normalise, resolve, shape_of,
                                           word_kind)
from engine.formats.scene3d.library_words import HOLDS_WORDS, INSIDE_WORDS, WITH_WORDS
from engine.formats.scene3d.spec import MAX_COUNT, MAX_INSTANCES, MAX_OBJECTS, SceneObject, SceneSpec

ARTICLES = frozenset("the some il lo la i gli le l les los las el der die das den dem di del della dei degli delle "
                     "of de du des qualche alcuni alcune".split())
RELATED = ("in", "on")


@lru_cache(maxsize=1)
def _patterns() -> tuple[re.Pattern, re.Pattern]:
    holds = re.compile(rf"(?<![a-z0-9])(?:{HOLDS_WORDS})(?![a-z0-9])")
    inside = re.compile(rf"^(.*?)(?<![a-z0-9])(?:{WITH_WORDS})(?![a-z0-9])(.+?)(?<![a-z0-9])(?:{INSIDE_WORDS})\s*$")
    return holds, inside


def _counted(text: str) -> tuple[str, int]:
    """("goldfish", 2) of "two goldfish", "a pair of goldfish"; the articles before a thing dropped."""
    words = text.split()
    count = 1
    while words:
        found = number_at(words, 0)
        if found is not None:
            count, words = found[0], words[found[1]:]
        elif words[0] in ARTICLES or words[0].isdigit():
            words.pop(0)
        else:
            break
    return " ".join(words), max(1, min(MAX_COUNT, count))


def name_count(name: str) -> tuple[int, str] | None:
    """
    (how many, the name without the number) when a name says a number before its thing: (3, "pesci rossi con la
    coda doppia") of "tre pesci rossi con la coda doppia"; None when it says none. Only articles, "of" and
    adjectives (colours, sizes, materials, the variants': "three spotted dogs") may stand between the number and
    the thing.
    """
    key, matched = match_item(name)
    if not key:
        return None
    words = normalise(name).split()
    first = matched.split()
    start = next((i for i in range(len(words)) if words[i:i + len(first)] == first),
                 words.index(first[0]) if first and first[0] in words else 0)
    detail = {words[at] for at in variants.read(words, key).used}         # "three spotted dogs", "two fantail ..."
    found = counted(words, start, lambda word: word in detail or
                    word_kind(word, key) in ("color", "size", "material", "neutral"))
    if found is None:
        return None
    value, used = found
    kept, at = [], 0
    for raw in name.split():                            # the person's own words kept as written, the number left out
        tokens = normalise(raw).split()
        if not tokens or not set(range(at, at + len(tokens))) <= set(used):
            kept.append(raw)
        at += len(tokens)
    return value, " ".join(kept)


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


def _relation_hits(text: str) -> list[tuple[int, int, str]]:
    """(start, end, relation) of the relation words of a normalised name, never inside a thing's own name."""
    *_rest, relations, _with, _round = _request_words()
    things = [(m.start(), m.end()) for _key_, pattern in _compiled()[0] for m in pattern.finditer(text)]
    found = sorted(((m.start(), m.end(), name) for name, pattern in relations for m in pattern.finditer(text)),
                   key=lambda hit: (hit[0], hit[0] - hit[1]))
    out: list[tuple[int, int, str]] = []
    for start, end, name in found:                      # "on top of" before "on"; "pictures on the wall" is a thing
        if out and start < out[-1][1] or any(a <= start and end <= b and b - a > end - start for a, b in things):
            continue
        out.append((start, end, name))
    return out


def related(name: str) -> tuple[str, str, str, int, str, bool] | None:
    """
    (X, relation, Y, how many Y, the words from Y on, reversed) of a name with a relation phrase between two things:
    ("spherical glass aquarium", "on", "wooden table", 1, "wooden table", False) of "spherical glass aquarium on
    wooden table"; ("tavolo", "on", "vaso", 1, "vaso", True) of "un tavolo con sopra un vaso" (the vase on the
    table). Only articles, a number and adjectives may stand between the relation and Y; a relation inside a thing's
    own name ("pictures on the wall") or before a material ("vaso in vetro") is none. None when the name is one
    thing, or two of one kind.
    """
    text = normalise(name)
    _colors, materials, *_rest, with_words, _round = _request_words()
    hits = _relation_hits(text)
    for at, (start, end, relation) in enumerate(hits):
        segment = text[end:hits[at + 1][0] if at + 1 < len(hits) else len(text)].strip()
        found = mentions(segment)
        head = text[:start].strip()
        if not found or not _filler(_counted(segment[:found[0].start])[0]) or not _key(head) or \
                materials.fullmatch(found[0].words):    # "un vase en verre", "vaso in vetro": what it is made of
            continue
        said = re.search(rf"(?<![a-z0-9])(?:{with_words.pattern})\s*$", head)
        head = head[:said.start()].strip() if said else head
        bare, many = _counted(head)
        head = bare if many == 1 else head              # "a goldfish" -> goldfish; "tre pesci": the count rule's
        rest = text[end:].strip()
        chain = related(rest)                           # "X on a table en bois": the table is "table en bois"
        held, count = _counted(chain[0] if chain else rest)
        if not head or not held or family(_key(head)) == family(found[0].key):
            continue
        return head, relation, held, count, rest, bool(said)
    return None


def _relate(objects: list[SceneObject], kind: str, notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    index = 0
    while index < len(out):                             # what is added is read too: "X in Y on Z"
        obj, parts = out[index], related(out[index].name)
        index += 1
        if parts is None:
            continue
        head, relation, held, count, rest, reverse = parts
        me, thing = index - 1, _key(held)
        same = next((i for i, o in enumerate(out) if i != me and _key(o.name)
                     and family(_key(o.name)) == family(thing)), None)
        if same is None and not _allowed(thing, kind):
            continue                                    # never people, kit items, the sky: the name stays
        out[me] = dataclasses.replace(obj, name=head)
        for other in range(len(out)):                   # what pointed at the whole name points at X
            if other != me and out[other].of and normalise(out[other].of) == normalise(obj.name):
                out[other] = dataclasses.replace(out[other], of=head)
        subject, target = (thing, _key(head)) if reverse else (_key(head), thing)
        sound = _sane(subject, relation, target) == (subject, relation, target)
        placed = reverse and sound
        if same is None:
            if len(out) >= MAX_OBJECTS or sum(o.count for o in out) + count > MAX_INSTANCES:
                notes.append(f"{obj.name!r}: no room for the {held} in the scene")
                continue
            out.append(SceneObject(name=rest if related(rest) else held, count=count,   # a chain is read in turn
                                   where=relation if placed else "", of=head if placed else ""))
            same = len(out) - 1
        elif placed and not holds(out, same):
            out[same] = dataclasses.replace(out[same], where=relation, of=head)
        if not reverse and sound and not holds(out, me):
            chain = related(out[same].name)             # the name Y will have once its own chain is split
            out[me] = dataclasses.replace(out[me], where=relation, of=chain[0] if chain else out[same].name)
        words = relation.replace("_", " ")
        notes.append(f"{obj.name!r} read as the {held} {words} the {head}" if reverse else
                     f"{obj.name!r} read as the {head} {words} the {held}")
    return out


def _signature(obj: SceneObject) -> tuple | None:
    """What an object is, as the composer makes it (item, size, colour, material, shape, variant, what is not made)."""
    found = resolve(obj.name, obj.color, obj.material, obj.size)
    if found.key == "primitive":
        return None                                     # two unknown names are never known to be one thing
    return (found.key, found.size, found.color, found.color_asked, found.material, found.material_asked,
            found.shape, found.water, sorted(found.variant.items(), key=str), found.notes)


def _place(objects: list[SceneObject], index: int) -> tuple | None:
    """An object's relation as (where, the object it names), None when it has none that names something."""
    obj = objects[index]
    target = _target(objects, obj.of, index) if obj.of else None
    if not obj.where or (target is None and obj.where != "scattered"):
        return None
    return obj.where, target


def _restated(objects: list[SceneObject], index: int, signatures: list) -> int | None:
    """The earlier object this one says again, None when it is a thing of its own."""
    obj = objects[index]
    if obj.count != 1 or signatures[index] is None:
        return None
    mine = _place(objects, index)
    for other in range(index):
        if signatures[other] != signatures[index]:
            continue
        theirs = _place(objects, other)
        if (mine and mine[1] == other) or (theirs and theirs[1] == index):
            continue                                    # a box on a box: two boxes
        if mine and theirs and mine != theirs:
            continue                                    # a chair by the table and one by the sofa: two chairs
        return other
    return None


def _merge(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    signatures = [_signature(o) for o in out]
    index = 1
    while index < len(out):
        kept_at = _restated(out, index, signatures)
        if kept_at is None:
            index += 1
            continue
        kept, said = out[kept_at], out[index]
        if _place(out, kept_at) is None and _place(out, index) is not None:
            kept = dataclasses.replace(kept, where=said.where, of=said.of)
        if kept.motion == "none" and said.motion != "none":
            kept = dataclasses.replace(kept, motion=said.motion)
        out[kept_at] = kept
        for other, o in enumerate(out):                 # what pointed at the one said again points at the kept one
            if other != index and o.of and _target(out, o.of, other) == index:
                out[other] = dataclasses.replace(o, of=kept.name)
        del out[index], signatures[index]
        notes.append(f"said twice: kept one {kept.name}")
    return out


def _count(objects: list[SceneObject], notes: list[str]) -> list[SceneObject]:
    out = list(objects)
    for index, obj in enumerate(objects):
        said = name_count(obj.name) if compound(obj.name) is None else None
        if said is None or said[0] < 2 or not said[1]:
            continue                                        # "a goldfish", "un gatto": one, the name as it is
        value, name = said
        count = obj.count
        if obj.count == 1 and value > 1:
            room = MAX_INSTANCES - sum(o.count for i, o in enumerate(out) if i != index)
            count = max(1, min(value, MAX_COUNT, room))
            notes.append(f"{obj.name!r}: {count} of them, as the name says" +
                         (f" ({value} asked; at most {MAX_COUNT} of one kind, {MAX_INSTANCES} in a scene)"
                          if count < value else ""))
        for other in range(len(out)):                       # what pointed at the old name points at the new one
            if other != index and out[other].of and normalise(out[other].of) == normalise(obj.name):
                out[other] = dataclasses.replace(out[other], of=name)
        out[index] = dataclasses.replace(out[index], name=name, count=count)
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


def _own_kind(objects: list[SceneObject]) -> list[SceneObject]:
    """An `of` with no relation that names the object's own kind ("realistic horse running" of "horse": live qwen
    2026-12-17) says what it is, not where: it is dropped, and the layout puts it freely without a note."""
    return [dataclasses.replace(obj, of="") if obj.of and not obj.where and _key(obj.name)
            and _key(obj.of) == _key(obj.name) else obj for obj in objects]


def tidy(spec: SceneSpec) -> tuple[SceneSpec, list[str]]:
    """The spec with the rules of the module docstring applied, and a note of each change."""
    if not spec.objects:
        return spec, []
    notes: list[str] = []
    objects = _relate(_split(_own_kind(list(spec.objects)), notes), spec.environment.kind, notes)
    objects = _merge(_count(objects, notes), notes)
    objects = _refer(objects, spec.environment.kind, notes)
    objects = _relations(_inverted(objects, notes), notes)
    objects = _motions(objects, notes)
    if tuple(objects) == spec.objects:
        return spec, notes
    return dataclasses.replace(spec, objects=tuple(objects)), notes
