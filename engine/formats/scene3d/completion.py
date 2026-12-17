"""
The request completion of a 3D scene (pure Python, deterministic): what the person's own words name that the model's
spec left out. A small local model often calls create_3d_scene with only the main thing ("un pesce rosso dentro un
acquario sferico su un tavolo" -> objects [goldfish]); the scene then lacks the bowl and the table the person asked
for. The guard is here, in code, not in the prompt.

    complete(spec, request) -> (spec, notes)
    honour_quality(spec, request, default) -> (spec, notes)    quality "high" only when the request asks for it

    1. mentions   the library's item words found in the request (library_words.ITEM_WORDS, five languages), the
                  longest first, never overlapping; a colour word that is also a thing ("rosa", "orange") is a colour;
                  two things written side by side ("pesce palla", "apple tree") are one thing of unknown kind: neither
                  is used; "acquario a forma sferica" is the fishbowl, "tavolo rotondo" the round table
    2. relations  between two consecutive mentions, the relation word nearest the second one, followed only by
                  articles and adjectives ("dentro un", "sull", "next to the"): the first is in / on / under / next
                  to... the second; "con" / "with" before it turns it round ("un tavolo con sopra un acquario"), alone
                  it means in or on ("un acquario con un pesce"); a relation whose sizes cannot hold is dropped
    3. merge      a named thing the spec has no item of its kind for (goldfish = fish, fishbowl = aquarium, table =
                  round table) is added, once; a relation the request states fills an object that has none, or one
                  that cannot hold (holds(): `in` with no `of`, an `of` naming nothing in the scene, `in` / `on`
                  something smaller, `in` what has neither an inside nor a top): the model's sound choices stay.
                  Chains work ("un pesce dentro un acquario su un tavolo": the fish in the bowl, the bowl on the
                  table); a relation that would close a loop (the table on the bowl on the table) is never made

Never added: people (synthetic people are the model's and the likeness check's business), the gulls and other kit
items, the sky and space things outside space, buildings indoors. Nothing is ever invented: only what the request
names.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from functools import lru_cache

from engine.formats.scene3d.capabilities import capability
from engine.formats.scene3d.library import ITEMS, ROUND_OF, _compiled, canonical, family, match_item, normalise
from engine.formats.scene3d.library_words import (COLOR_WORDS, HIGH_QUALITY_WORDS, MATERIAL_WORDS, RELATION_PHRASES,
                                                  ROUND_WORDS, SIZE_WORDS, STOP_WORDS, WITH_WORDS)
from engine.formats.scene3d.spec import MAX_INSTANCES, MAX_OBJECTS, SceneObject, SceneSpec

MAX_GAP = 7                     # words between two things for a relation between them
# small words that may stand between a relation word and its thing ("auf einem Tisch", "sobre la mesa")
FILLER = STOP_WORDS | frozenset("""
an this that my his her its their your our these those einem einer eines dem den des am im zum zur ins au aux l
el los las unos unas del al lo gli ai agli alle sul nel quel quella questo questa
""".split())


@dataclass
class Mention:
    key: str
    start: int
    end: int
    words: str
    name: str = ""


def _boundary(words: str) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")


@lru_cache(maxsize=1)
def _patterns():
    colors = _boundary("|".join(words for words, _rgb in COLOR_WORDS.values()))
    materials = _boundary("|".join(MATERIAL_WORDS.values()))
    sizes = _boundary("|".join(SIZE_WORDS))
    relations = [(name, _boundary(words)) for name, words in RELATION_PHRASES.items()]
    return colors, materials, sizes, relations, _boundary(WITH_WORDS), _boundary(ROUND_WORDS)


def _fullmatch(pattern: re.Pattern, text: str) -> bool:
    found = pattern.match(text)
    return bool(found) and found.end() == len(text)


def _adjective(word: str) -> bool:
    colors, materials, sizes, *_ = _patterns()
    return any(_fullmatch(p, word) for p in (colors, materials, sizes))


def _filler(text: str) -> bool:
    """Only articles, small words and adjectives: nothing that could be a thing of its own."""
    return all(word in FILLER or word.isdigit() or _adjective(word) for word in text.split())


def mentions(text: str) -> list[Mention]:
    """The things a normalised request names, in order (see the module docstring)."""
    colors, materials, *_rest = _patterns()
    found = []
    for key, pattern in _compiled()[0]:
        for match in pattern.finditer(text):
            found.append(Mention(key, match.start(), match.end(), match.group(0)))
    found.sort(key=lambda m: (-(m.end - m.start), m.start))
    chosen: list[Mention] = []
    for mention in found:
        if all(mention.end <= other.start or mention.start >= other.end for other in chosen):
            chosen.append(mention)
    chosen = sorted((m for m in chosen if not _fullmatch(colors, m.words)), key=lambda m: m.start)
    drop: set[int] = set()
    for i in range(1, len(chosen)):
        a, b = chosen[i - 1], chosen[i]
        if text[a.end:b.start].strip():
            continue
        if _fullmatch(materials, a.words):              # "glass vase": glass is what the vase is made of
            drop.add(i - 1)
        elif _fullmatch(materials, b.words):
            drop.add(i)
        else:                                           # "pesce palla", "apple tree": one thing, kind unknown
            drop |= {i - 1, i}
    chosen = [m for i, m in enumerate(chosen) if i not in drop]
    return _rounded(text, chosen)


def _rounded(text: str, chosen: list[Mention]) -> list[Mention]:
    """'acquario a forma sferica' -> the fishbowl, 'tavolo rotondo' -> the round table; and each thing's adjectives."""
    *_rest, round_words = _patterns()
    out: list[Mention] = []
    skip = -1
    for i, mention in enumerate(chosen):
        if i == skip:
            continue
        nxt = chosen[i + 1] if i + 1 < len(chosen) else None
        after = text[mention.end:nxt.start if nxt else len(text)].split()[:4]
        if mention.key in ROUND_OF:
            if nxt is not None and nxt.key == "sphere" and len(after) <= 3 and _filler_or_shape(after):
                mention.key, skip = ROUND_OF[mention.key], i + 1
            elif any(_fullmatch(round_words, word) for word in after[:3]):
                mention.key = ROUND_OF[mention.key]
        start = chosen[i - 1].end if i else 0                  # never the adjectives of the thing before
        before = _after_relation(text[start:mention.start].split())[-2:]
        prefix = [w for w in before if _adjective(w)]
        suffix = [w for w in _until_relation(after) if _adjective(w)]
        mention.name = " ".join(prefix + [canonical(mention.key)] + suffix)
        out.append(mention)
    return out


def _filler_or_shape(words: list[str]) -> bool:
    return all(w in FILLER or w in ("a", "forma", "shape", "shaped", "form", "of", "like", "come") for w in words)


def _after_relation(words: list[str]) -> list[str]:
    *_rest, relations, with_words, _round = _patterns()
    for at in range(len(words) - 1, -1, -1):
        if with_words.fullmatch(words[at]) or any(p.fullmatch(words[at]) for _n, p in relations):
            return words[at + 1:]
    return words


def _until_relation(words: list[str]) -> list[str]:
    *_rest, relations, with_words, _round = _patterns()
    out = []
    for word in words:
        if with_words.fullmatch(word) or any(p.fullmatch(word) for _n, p in relations):
            break
        out.append(word)
    return out


def relation_between(text: str, a: Mention, b: Mention) -> tuple[str, bool] | None:
    """(relation, reversed) that the words between two things state or imply, None when they say nothing."""
    gap = text[a.end:b.start].strip()
    if len(gap.split()) > MAX_GAP:
        return None
    *_rest, relations, with_words, _round = _patterns()
    best = None
    for name, pattern in relations:
        for match in pattern.finditer(gap):
            rank = (match.end(), match.end() - match.start())
            if best is None or rank > best[0]:
                best = (rank, name, match)
    if best is not None:
        _rank, name, match = best
        if not _filler(gap[match.end():]):
            return None                                 # "in sala e un tavolo": the relation is about the room
        reverse = bool(re.search(rf"(?:{with_words.pattern})\s*$", gap[:match.start()].strip()))
        return name, reverse
    found = with_words.search(gap)
    if found and _filler(gap[found.end():]):
        held, holder = ITEMS[b.key], ITEMS[a.key]
        if holder.inner and max(held.size) < max(holder.size):
            return "in", True
        if holder.group == "furniture" and max(held.size) < max(holder.size):
            return "on", True
    return None


def _sane(subject: str, relation: str, target: str) -> tuple[str, str, str] | None:
    """A relation the sizes can hold: a table is never on a goldfish; a bowl "in" a fish is the fish in the bowl."""
    small, big = ITEMS[subject], ITEMS[target]
    if relation in ("in", "on") and max(small.size) > max(big.size):
        if relation == "in" and small.inner and not big.inner:
            return target, "in", subject
        return None
    return subject, relation, target


def _key(name: str) -> str:
    return match_item(name)[0] if name else ""


def target_index(objects, name: str, me: int) -> int | None:
    """The object an `of` names (as compose._entry_of: same name, same item, a word in common, same family)."""
    if not name:
        return None
    text = normalise(name)
    key = _key(name)
    tests = (lambda o: normalise(o.name) == text, lambda o: bool(key) and _key(o.name) == key,
             lambda o: bool(set(text.split()) & set(normalise(o.name).split())),
             lambda o: bool(key) and bool(_key(o.name)) and family(_key(o.name)) == family(key))
    for test in tests:
        for index, obj in enumerate(objects):
            if index != me and test(obj):
                return index
    return None


def holds(objects, index: int) -> bool:
    """Whether an object's relation is complete and physically possible (the capabilities table and the sizes)."""
    obj = objects[index]
    if not obj.where or (obj.where == "scattered" and not obj.of):
        return False
    found = target_index(objects, obj.of, index)
    if found is None:
        return False
    own, other = _key(obj.name), _key(objects[found].name)
    if not own or not other or obj.where not in ("in", "on"):
        return True
    if max(ITEMS[own].size) > max(ITEMS[other].size):
        return False
    able = capability(other)
    return obj.where != "in" or able.container or able.support


def _loops(objects, subject: int, target: int) -> bool:
    """Whether putting `subject` in relation to `target` closes a loop (target rests, through others, on subject)."""
    seen, at = set(), target
    while at is not None and at not in seen:
        if at == subject:
            return True
        seen.add(at)
        at = target_index(objects, objects[at].of, at) if objects[at].where and objects[at].of else None
    return False


def _allowed(key: str, kind: str) -> bool:
    item = ITEMS[key]
    if key == "primitive" or item.kit or item.group in ("person", "sky"):
        return False
    if item.group == "space" and kind != "space":
        return False
    return not (item.group == "building" and kind in ("room", "studio"))


def complete(spec: SceneSpec, request: str) -> tuple[SceneSpec, list[str]]:
    """The spec with the things and relations the request names and the model left out, and a note of them."""
    text = normalise(request or "")
    if not text:
        return spec, []
    kind = spec.environment.kind
    named = [m for m in mentions(text) if _allowed(m.key, kind)]
    if not named:
        return spec, []
    objects = list(spec.objects)
    keys = [match_item(obj.name)[0] for obj in objects]
    index_of: dict[str, int] = {}                       # family -> the spec entry of that kind
    for number, key in enumerate(keys):
        if key:
            index_of.setdefault(family(key), number)
    added = []
    total = sum(obj.count for obj in objects)
    for mention in named:
        fam = family(mention.key)
        if fam in index_of:
            continue
        if len(objects) >= MAX_OBJECTS or total >= MAX_INSTANCES:
            break
        objects.append(SceneObject(name=mention.name))
        index_of[fam] = len(objects) - 1
        added.append(mention.name)
        total += 1
    related = []
    for a, b in zip(named, named[1:]):
        found = relation_between(text, a, b)
        if found is None:
            continue
        relation, reverse = found
        subject, target = (b, a) if reverse else (a, b)
        sane = _sane(subject.key, relation, target.key)
        if sane is None or family(sane[0]) == family(sane[2]):
            continue
        one, other = index_of.get(family(sane[0])), index_of.get(family(sane[2]))
        if one is None or other is None:
            continue
        obj = objects[one]
        if holds(objects, one) or _loops(objects, one, other):
            continue                                    # the model's own sound choice stays
        objects[one] = dataclasses.replace(obj, where=relation, of=objects[other].name)
        related.append(f"{objects[one].name} {relation.replace('_', ' ')} the {objects[other].name}")
    if not added and not related:
        return spec, []
    notes = []
    if added:
        notes.append(f"added from your request: {', '.join(added)}")
    if related:
        notes.append(f"placed as your request says: {'; '.join(related)}")
    return dataclasses.replace(spec, objects=tuple(objects)), notes


def asks_high_quality(request: str) -> bool:
    """Whether the person's words ask for high quality (library_words.HIGH_QUALITY_WORDS, five languages)."""
    return bool(_boundary(HIGH_QUALITY_WORDS).search(normalise(request)))


def honour_quality(spec: SceneSpec, request: str, default: str = "standard") -> tuple[SceneSpec, list[str]]:
    """
    A model's quality (or resolution) "high" kept only when the request asks for it: live 2026-12-17 qwen3.5:4b set
    quality high on "un pesce rosso dentro un acquario sferico", and the 1920x1080 Cycles render (16 s a frame) was
    stopped at the call's ceiling with nothing to show. Otherwise the default quality (standard unless the owner set
    high in scene3d.default_quality), with a note. With no request text (a direct call) the arguments stand.
    """
    fallback = default if default in ("preview", "standard") else ""
    if not request.strip() or not fallback or "high" not in (spec.quality, spec.resolution):
        return spec, []
    if asks_high_quality(request):
        return spec, []
    quality = fallback if spec.quality == "high" else spec.quality
    resolution = fallback if spec.resolution == "high" else spec.resolution
    return dataclasses.replace(spec, quality=quality, resolution=resolution), [
        f"high quality was not asked in the request: made at {fallback} quality (much faster); ask for high "
        "quality to get it"]
