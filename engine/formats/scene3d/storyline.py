"""
What the request says about time and place that a weak model's spec left out (pure Python, deterministic): the
length asked ("un video di 20 secondi"), the landscapes named ("un bosco ... un lago tra le montagne") and what a
thing does over time ("un cavallo che corre in un bosco, arriva a un lago e li si ferma a pascolare"). Words in
landscape_words.py (five languages). Live 2026-12-17: qwen3.5:4b answered that request with 8 s, a meadow and a
horse that only ran; the person had asked 20 s, a forest, a lake among mountains, and the horse stopping to graze.

    seconds_in(request) -> float | None              the length asked (the one said of the video, else the longest)
    features_in(request) -> [feature]                 the landscapes named, in the order named
    sequence_in(request, key) -> [(action, place)]    what the thing of library item `key` does, in order
    complete_story(spec, request, max_seconds) -> (spec, notes)     SpecError: a length over the limit

The request wins over the model where it is explicit: its length (within scene3d.max_seconds: over it nothing is
made and the answer gives the limit), its landscapes (added to a landscape setting; a meadow that the request calls a
forest becomes the forest), its sequence (on the thing it is said of, when the spec gave that thing a plain motion
or none). A request that says none of these changes nothing.
"""

from __future__ import annotations

import dataclasses
import re
from functools import lru_cache

from engine.formats.scene3d.capabilities import can_do
from engine.formats.scene3d.counts import NUMBERS
from engine.formats.scene3d.landscape_words import (ACTION_WORDS, ARRIVE_WORDS, FEATURE_WORDS, HALF_MINUTE,
                                                    MINUTES_WORDS, SECONDS_WORDS, THEN_WORDS, TOWARD_WORDS,
                                                    VIDEO_WORDS)
from engine.formats.scene3d.library import match_item, normalise
from engine.formats.scene3d.spec import (FEATURES, LANDSCAPES, STILL_ACTIONS, TRAVEL_ACTIONS, SceneSpec, SpecError)

BREAK = "zzbreak"                    # a comma or a full stop between two steps (normalise drops punctuation)
VIDEO_NEAR = 4                       # words between "video" and its length ("un video 3d di 20 secondi")


def _b(words: str) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")


@lru_cache(maxsize=1)
def _patterns():
    number = r"\d{1,4}(?:[.,]\d+)?|" + "|".join(sorted((re.escape(w) for w in NUMBERS if len(w) > 1),
                                                         key=len, reverse=True))
    length = re.compile(rf"(?<![a-z0-9])({number})\s*(?:-\s*)?({SECONDS_WORDS}|{MINUTES_WORDS})(?![a-z0-9])")
    features = [(name, _b(words)) for name, words in FEATURE_WORDS.items()]
    actions = [(name, _b(words)) for name, words in ACTION_WORDS.items()]
    return (length, _b(MINUTES_WORDS), _b(HALF_MINUTE), _b(VIDEO_WORDS), features, actions, _b(ARRIVE_WORDS),
            _b(TOWARD_WORDS), _b(f"{THEN_WORDS}|{BREAK}"))


def seconds_in(request: str) -> float | None:
    """The length the request asks for, in seconds; None when it names none (see the module docstring)."""
    text = normalise(request or "")
    length, minutes, half, video, *_rest = _patterns()
    found = []
    for match in length.finditer(text):
        raw = match.group(1).replace(",", ".")
        value = float(raw) if raw[0].isdigit() else float(NUMBERS.get(raw, 0))
        if minutes.fullmatch(match.group(2)):
            value *= 60.0
        before = text[:match.start()].split()[-VIDEO_NEAR:]
        said_of_video = any(video.fullmatch(word) for word in before)
        found.append((said_of_video, value))
    for match in half.finditer(text):
        found.append((True, 30.0))
    if not found:
        return None
    said = [value for of_video, value in found if of_video]
    value = said[0] if said else max(value for _of, value in found)
    return value if value > 0 else None


def features_in(request: str) -> list[str]:
    """The landscapes the request names, in the order it names them."""
    text = normalise(request or "")
    *_rest, features, _actions, _arrive, _toward, _then = _patterns()
    hits = [(match.start(), name) for name, pattern in features for match in pattern.finditer(text)]
    return list(dict.fromkeys(name for _at, name in sorted(hits)))


def _clauses(text: str) -> list[tuple[int, int]]:
    """The spans of the steps of a sentence: split at commas and full stops (already spaces) and at THEN_WORDS."""
    *_rest, then = _patterns()
    cuts = [0] + [m.start() for m in then.finditer(text)] + [len(text)]
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]


def _subject_end(text: str, key: str) -> int | None:
    """Where the words of the thing (library item `key`) end in the request, None when it is not named."""
    from engine.formats.scene3d.library import _compiled

    for item, pattern in _compiled()[0]:
        if item == key:
            found = pattern.search(text)
            return found.end() if found else None
    return None


def _next_actor(text: str, start: int, key: str) -> int:
    """Where the words about the thing end: at the next thing named that can move on its own (another animal, a
    person, a vehicle), else at the end of the request."""
    from engine.formats.scene3d.completion import mentions
    from engine.formats.scene3d.library import ITEMS

    for mention in mentions(text):
        if mention.start >= start and mention.key != key and ITEMS[mention.key].group in ("animal", "person",
                                                                                            "vehicle"):
            return mention.start
    return len(text)


def sequence_in(request: str, key: str) -> list[tuple[str, str]]:
    """
    What the thing of library item `key` does, in order: [(action, place)], place "" (where it is) or a landscape
    feature. A travel's place is where it ends: "corre in un bosco" (run, forest), "arriva a un lago" (the same run,
    to the lake). "si ferma a pascolare" is grazing (a stop before a still action is the start of it). [] when the
    request says no action of it after naming it.
    """
    text = f" {BREAK} ".join(normalise(part) for part in re.split(r"[,;.!?:]+", request or ""))
    start = _subject_end(text, key)
    if start is None:
        return []
    *_rest, features, actions, arrive, toward, _then = _patterns()
    end = _next_actor(text, start, key)
    acts: list[tuple[str, str]] = []
    for a, b in _clauses(text[start:end]):
        clause = text[start + a:start + b]
        verbs = sorted((m.start(), name) for name, pattern in actions for m in pattern.finditer(clause))
        places = sorted((m.start(), name) for name, pattern in features for m in pattern.finditer(clause))
        reach = arrive.search(clause) or toward.search(clause)
        through = [name for at, name in places if reach is None or at < reach.start()]
        goal = [name for at, name in places if reach is not None and at > reach.start()]
        travel = [name for _at, name in verbs if name in TRAVEL_ACTIONS]
        still = [name for _at, name in verbs if name in STILL_ACTIONS]
        moving = travel[0] if travel else next((act for act, _p in reversed(acts) if act in TRAVEL_ACTIONS), "walk")
        here = next((place for _act, place in reversed(acts) if place), "")
        if travel and (through or not goal):
            acts.append((moving, through[0] if through else ""))
        if goal:
            acts.append((moving, goal[0]))                  # "arriva a un lago": the travel ends at the lake
        elif still and through and through[0] != here and acts:
            acts.append((moving, through[0]))               # "s'arrete au bord du lac": it got to the lake first
        for action in still:
            acts.append((action, ""))
    out: list[tuple[str, str]] = []
    for i, act in enumerate(acts):
        if act[0] == "stop" and i + 1 < len(acts) and acts[i + 1][0] in STILL_ACTIONS:
            continue                                        # "si ferma a pascolare": it grazes
        if out and out[-1] == act:
            continue
        out.append(act)
    return out if len(out) > 1 or (out and (out[0][0] in STILL_ACTIONS[1:] or out[0][1])) else []


def complete_story(spec: SceneSpec, request: str, max_seconds: float = 60.0) -> tuple[SceneSpec, list[str]]:
    """The spec with the length, the landscapes and the sequences the request states (module docstring)."""
    if not (request or "").strip():
        return spec, []
    notes: list[str] = []
    asked = seconds_in(request)
    if asked is not None and abs(asked - spec.seconds) > 0.05:
        if asked > max_seconds:
            raise SpecError(f"too long: {asked:g} s asked, at most {max_seconds:g} s per video")
        notes.append(f"length as your request says: {asked:g} s (not {spec.seconds:g})")
        spec = dataclasses.replace(spec, seconds=round(max(1.0, asked), 3))
    env = spec.environment
    if env.kind in LANDSCAPES:
        named = [f for f in features_in(request) if f in FEATURES]
        features = tuple(dict.fromkeys([*env.features, *named]))
        kind = env.kind
        if kind == "meadow" and features:
            kind = features[0]                                   # "un bosco" asked, a meadow given: the forest
        if features != env.features or kind != env.kind:
            added = [f for f in features if f not in env.features]
            notes.append(f"landscape as your request says: {kind}" + (f" with {', '.join(added)}" if added else ""))
            spec = dataclasses.replace(spec, environment=dataclasses.replace(env, kind=kind, features=features))
    objects = list(spec.objects)
    for index, obj in enumerate(objects):
        key = match_item(obj.name)[0]
        if not key or obj.sequence:
            continue
        acts = sequence_in(request, key)
        if not any(can_do(key, action) for action, _p in acts if action != "stop"):
            continue                                        # what cannot act ("tra gli alberi e arriva": the trees)
        motion = next((action for action, _p in acts if action in TRAVEL_ACTIONS), obj.motion)
        objects[index] = dataclasses.replace(obj, sequence=tuple(acts), motion=motion)
        said = ", then ".join(action + (f" to the {place}" if place else "") for action, place in acts)
        notes.append(f"{obj.name}: as your request says, {said}")
    if objects != list(spec.objects):
        spec = dataclasses.replace(spec, objects=tuple(objects))
    return spec, notes
