"""
Objects a weak model left without a name, named from what the spec and the request already say (pure Python,
deterministic, on the nested spec dict before parse_spec). Live 2026-12-17, qwen3.5:4b, "un cavallo che corre in un
bosco ... arriva ad un lago tra le montagne ... si ferma a pascolare": the model put the horse's motion in one entry
and its name in another ({"motion": "run", "of": "bosco verde"}, {"what": "horse"}), or a place in `of` with no name
at all ({"motion": "path", "of": "lago blu"}); each call was refused ("say what the object is") until it gave up.
Never a refusal when the meaning can be recovered:

    name_objects(data, request) -> (data, notes)

    1. place    an `of` that names a place (spec.setting_of, five languages: "lago blu", "bosco", "Wald") is no
                object to stand by: it becomes a feature of a landscape setting (once), and the entry keeps only
                its motion; with no motion either, the entry was the place itself and is left out
    2. merge    an entry with a motion and no name, and a bare named entry (no motion) that can do that motion
                (capabilities.can_do: a horse runs, a tree does not), are one thing: the nearest such entry
    3. of       an `of` that names a thing no other entry is (not a relation target present elsewhere) is the
                entry's own name ({"of": "albero verde"} alone: a green tree)
    4. request  an entry with a motion still nameless takes the first thing the request names (completion.mentions,
                five languages) that can do the motion and the spec does not have yet ("un cavallo che corre")
    5. left     what is still nameless is left out, with a note, when the scene keeps a named object; with none,
                parse_spec refuses as before (nothing could be recovered)

Every step leaves a note; a spec with every entry named comes back unchanged.
"""

from __future__ import annotations

from typing import Any

from engine.formats.scene3d.spec import FEATURES, LANDSCAPES, SpecError, motion_and_sequence, setting_of

NAME_KEYS = ("what", "name", "object")
STILL = (None, "", "none")


def _name(entry: Any) -> str:
    if isinstance(entry, str):
        return entry.strip()
    if not isinstance(entry, dict):
        return ""
    return next((str(entry[key]).strip() for key in NAME_KEYS if str(entry.get(key) or "").strip()), "")


def _motions(entry: dict) -> list[str]:
    """The canonical motions and actions an entry asks for ([] for none, or words that mean nothing)."""
    if entry.get("motion") in STILL and not (entry.get("sequence") or entry.get("then") or entry.get("actions")):
        return []
    try:
        found = motion_and_sequence(entry, "objects", [])
    except SpecError:
        return []
    moves = [found["motion"]] if found["motion"] not in STILL else []
    return moves + [action for action, _place in found["sequence"] if action not in moves]


def _key(name: str) -> str:
    from engine.formats.scene3d.library import match_item

    return match_item(name)[0] or ""


def _able(name: str, motions: list[str]) -> bool:
    from engine.formats.scene3d.capabilities import can_do

    key = _key(name)
    return bool(key) and all(can_do(key, motion) for motion in motions)


def _place(text: str) -> str:
    """The landscape feature an `of` names ("lago blu" -> lake), "" when it names no place."""
    if not text or _key(text):
        return ""
    kind, features = setting_of(text)
    return (features[0] if features else kind) if kind else ""


def _same(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or (bool(_key(a)) and _key(a) == _key(b))


def name_objects(data: Any, request: str = "") -> tuple[Any, list[str]]:
    """The spec dict with its nameless objects named or left out (see the module docstring)."""
    objects = data.get("objects") if isinstance(data, dict) else None
    if not isinstance(objects, list) or all(_name(entry) or not isinstance(entry, dict) for entry in objects):
        return data, []
    entries: list[dict | None] = [dict(entry) if isinstance(entry, dict) else entry for entry in objects]
    notes: list[str] = []
    environment = dict(data.get("environment") or {})
    nameless = [i for i, entry in enumerate(entries) if isinstance(entry, dict) and not _name(entry)]
    for index in nameless:                                                       # 1. a place in `of`
        entry = entries[index]
        place = _place(str(entry.get("of") or ""))
        if not place:
            continue
        kind, _features = setting_of(environment.get("kind"))
        features = list(environment.get("features") or [])
        if kind in LANDSCAPES and place in FEATURES and place != kind and place not in features:
            environment["features"] = features + [place]
            notes.append(f"objects[{index}]: {entry['of']!r} is a place, not a thing: the {place} is part of the "
                         "landscape")
        entry.pop("of", None)
        entry.pop("where", None)
        if not _motions(entry):
            entries[index] = None
            if not any(note.startswith(f"objects[{index}]") for note in notes):
                notes.append(f"objects[{index}]: {place} is a place, not a thing: left out of the objects")
    for index in nameless:                                                       # 2. the motion and its thing
        entry = entries[index]
        moves = _motions(entry) if entry else []
        if not moves:
            continue
        bare = sorted((abs(other - index), other) for other, candidate in enumerate(entries)
                      if isinstance(candidate, dict) and other != index and _name(candidate)
                      and not _motions(candidate) and _able(_name(candidate), moves))
        if not bare:
            continue
        other = bare[0][1]
        thing = entries[other]
        merged = {**thing, **{k: v for k, v in entry.items() if v not in (None, "")}}
        merged["what"] = _name(thing)
        if entry.get("count") in (None, "", 1) and thing.get("count") not in (None, ""):
            merged["count"] = thing["count"]
        entries[index], entries[other] = merged, None
        notes.append(f"objects[{index}] had a motion and no name, objects[{other}] a name and no motion: one thing, "
                     f"the {merged['what']} ({'/'.join(moves)})")
    for index in nameless:                                                       # 3. the name written in `of`
        entry = entries[index]
        named = str((entry or {}).get("of") or "").strip()
        if not entry or _name(entry) or not named:
            continue
        if any(isinstance(other, dict) and _name(other) and _same(_name(other), named) for other in entries):
            continue                                            # a relation target the scene has: not its name
        entry["what"] = named
        entry.pop("of", None)
        entry.pop("where", None)
        notes.append(f"objects[{index}] had no name: {named!r}, written in `of`, is the thing itself")
    taken = {_key(_name(entry)) for entry in entries if isinstance(entry, dict) and _name(entry)}
    if request and any(entry and not _name(entry) and _motions(entry) for entry in entries):
        from engine.formats.scene3d.completion import mentions
        from engine.formats.scene3d.library import normalise

        said = mentions(normalise(request))
        for index in nameless:                                                   # 4. the request's own thing
            entry = entries[index]
            moves = _motions(entry) if entry and not _name(entry) else []
            found = next((m for m in said if m.key not in taken and _able(m.words, moves)), None) if moves else None
            if found is None:
                continue
            entry["what"] = found.words
            taken.add(found.key)
            notes.append(f"objects[{index}] had no name: the request's {found.words!r} does the "
                         f"{'/'.join(moves)}")
    if any(isinstance(entry, dict) and _name(entry) for entry in entries):      # 5. nothing to recover
        for index in nameless:
            if entries[index] is not None and not _name(entries[index]):
                entries[index] = None
                notes.append(f"objects[{index}] named nothing the scene or the request has: left out")
    out = dict(data, objects=[entry for entry in entries if entry is not None])
    if environment != (data.get("environment") or {}):
        out["environment"] = environment
    return out, notes
