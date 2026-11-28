"""
Capella (.capx, capella 7 and later): reading. A .capx is a zip holding score.xml (CapXML).

CapXML lays the music out by systems (lines of the printed page): <systems><system><staves><staff layout="name">
<voices><voice><noteObjects> holds, in order, <clefSign clef>, <keySign fifths>, <timeSign time> ("4/4", "C",
"allaBreve"), <barline type> (single, double, end, repEnd, repBegin, repEndBegin), <rest> and <chord> with a
<duration base="1/4" dots> (and a <tuplet count> inside it: 3 notes in the time of 2...), the chord's <heads> (<head
pitch="G4"> with an <alter step> and a <tie begin end>) and its <lyric><verse i hyphen extender> syllables. The staff
layouts (<layout><staves><staffLayout description>) name the staves and give their instrument (<sound instr>); the
<brackets> of the layout (<bracket from to curly>) are the staff groups.

Reading: the staves with the same layout are joined system after system into one part per layout (its voices are the
staff's voices); the times run on across the systems; the bar lines of the first staff make the measures (a measure
longer than its time signature without a bar line is cut, which covers a system ending without one). A head's pitch
is the written note and its <alter> the alteration it sounds with. Grace notes take no time and are left out.

Untrusted input: the zip through SafeZip (listing checks, byte caps), the XML through safe_xml.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.lyrics import set_syllable
from engine.formats.notation.model import (
    MAX_PARTS, NotationError, Note, Part, Score, StaffGroup, Syllable, measures_by_end, measures_from_bars, midi_pitch,
    parse_fraction, parse_int,
)
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 64 * 1024 * 1024
CLEFS = {"treble": "treble", "bass": "bass", "alto": "alto", "tenor": "tenor", "soprano": "soprano",
         "g2": "treble", "g2-": "treble_8", "g2+": "treble^8", "f4": "bass", "f4-": "bass_8", "c3": "alto", "c4": "tenor",
         "c1": "soprano", "f3": "baritone", "percussion": "percussion", "treble8": "treble_8", "treble-8": "treble_8"}


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(element, name: str):
    return next((c for c in element if _local(c.tag) == name), None)


def _children(element, name: str):
    return [c for c in element if _local(c.tag) == name]


def _duration(element) -> Fraction | None:
    """The length (quarter notes) of a chord / rest from its <duration base dots> and an inner <tuplet count>."""
    duration = _child(element, "duration")
    if duration is None:
        return None
    if (duration.get("noDuration") or "").lower() == "true":
        return Fraction(0)
    base = parse_fraction(duration.get("base") or "1/4")
    if base is None:
        return None
    base *= 4
    if base <= 0 or base > 32:
        return None
    dots = int(duration.get("dots") or 0) if (duration.get("dots") or "0").isdigit() else 0
    value = base * (2 - Fraction(1, 2 ** min(dots, 4)))
    tuplet = _child(duration, "tuplet")
    if tuplet is not None and (tuplet.get("count") or "").isdigit():
        count = int(tuplet.get("count"))
        if count > 1:
            # count notes in the time of the power of two below (3 -> 2, 5 -> 4); prolong: the one above (2 -> 3)
            normal = 1
            while normal * 2 < count:
                normal *= 2
            if (tuplet.get("prolong") or "").lower() == "true":
                normal *= 2
            value *= Fraction(normal, count)
    return value


def _pitch(head) -> int | None:
    text = (head.get("pitch") or "").strip()
    if len(text) < 2 or text[0].upper() not in "CDEFGAB":
        return None
    try:
        octave = int(text[1:])
    except ValueError:
        return None
    alter = 0
    element = _child(head, "alter")
    if element is not None:
        alter = parse_int(element.get("step") or 0)
    value = midi_pitch(text[0].upper(), max(-2, min(2, alter)), octave)
    return value if 0 <= value <= 127 else None


def _time(text: str) -> tuple[int, int] | None:
    text = (text or "").strip()
    if text in ("C", "common"):
        return 4, 4
    if text in ("allaBreve", "C|", "cut"):
        return 2, 2
    if "/" in text:
        top, _, bottom = text.partition("/")
        if top.isdigit() and bottom.isdigit() and 1 <= int(top) <= 64 and int(bottom) in (1, 2, 4, 8, 16, 32, 64):
            return int(top), int(bottom)
    return None


def parse_capella(data: bytes, max_notes: int = 200_000) -> Score:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise NotationError(f"the Capella score.xml is not well formed: {exc}") from exc
    if _local(root.tag) != "score":
        raise NotationError(f"not a Capella score (root element <{_local(root.tag)}>)")
    score = Score(source_format="Capella")
    info = _child(root, "info")
    if info is not None:
        title = _child(info, "title")
        composer = _child(info, "composer")
        composer = composer if composer is not None else _child(info, "author")
        score.title = " ".join((title.text or "").split())[:200] if title is not None else ""
        score.composer = " ".join((composer.text or "").split())[:200] if composer is not None else ""
    layouts: list[str] = []
    programs: dict[str, int] = {}
    layout = _child(root, "layout")
    staff_layouts = _child(layout, "staves") if layout is not None else None
    for staff_layout in (list(staff_layouts) if staff_layouts is not None else []):
        if _local(staff_layout.tag) != "staffLayout":
            continue
        name = staff_layout.get("description") or f"Staff {len(layouts) + 1}"
        layouts.append(name)
        for element in staff_layout.iter():
            if _local(element.tag) == "sound" and (element.get("instr") or "").isdigit():
                programs[name] = max(0, min(127, int(element.get("instr"))))
    systems = next((e for e in root.iter() if _local(e.tag) == "systems"), None)
    if systems is None:
        raise NotationError("the Capella score has no systems (no music)")
    parts: dict[str, Part] = {}
    positions: dict[tuple[str, int], Fraction] = {}
    bars: list[Fraction] = []
    marks: list[tuple[Fraction, str]] = []
    signatures: list[tuple[Fraction, tuple[int, int]]] = []
    keys: list[tuple[Fraction, tuple[int, bool]]] = []
    count = 0
    system_start = Fraction(0)
    first_layout = None
    for system in _children(systems, "system"):
        system_end = system_start
        staves = _child(system, "staves")
        for staff in (_children(staves, "staff") if staves is not None else []):
            name = staff.get("layout") or (layouts[0] if layouts else "Staff 1")
            first_layout = first_layout or name
            part = parts.get(name)
            if part is None:
                if len(parts) >= MAX_PARTS:
                    raise NotationError(f"too many staves (limit {MAX_PARTS:,})")
                part = parts[name] = Part(name, programs.get(name, 0))
            voices = _child(staff, "voices")
            for voice_number, voice in enumerate(_children(voices, "voice") if voices is not None else [], 1):
                position = max(positions.get((name, voice_number), system_start), system_start)
                objects = _child(voice, "noteObjects")
                primary = name == first_layout and voice_number == 1
                for element in (list(objects) if objects is not None else []):
                    tag = _local(element.tag)
                    if tag == "clefSign" and not part.clef:
                        part.clef = CLEFS.get((element.get("clef") or "").lower(), "")
                    elif tag == "keySign" and primary:
                        try:
                            keys.append((position, (max(-7, min(7, int(element.get("fifths") or 0))), False)))
                        except ValueError:
                            pass
                    elif tag == "timeSign" and primary:
                        time = _time(element.get("time") or "")
                        if time:
                            signatures.append((position, time))
                    elif tag == "barline" and primary:
                        bars.append(position)
                        marks.append((position, element.get("type") or "single"))
                    elif tag in ("chord", "rest"):
                        length = _duration(element)
                        if not length:
                            continue                 # a grace note or no duration
                        if tag == "chord":
                            count += 1
                            if count > max_notes:
                                raise NotationError(f"too many notes (limit {max_notes:,})")
                            _chord(part, element, position, length, min(4, voice_number))
                        position += length
                positions[(name, voice_number)] = position
                system_end = max(system_end, position)
        if system_end > system_start and (not bars or bars[-1] < system_end):
            bars.append(system_end)                 # a system ends at a bar line, written or not
        system_start = system_end
    if not parts:
        raise NotationError("the Capella score has no staves")
    order = [name for name in layouts if name in parts] + [name for name in parts if name not in layouts]
    score.parts = [parts[name] for name in order]
    for part in score.parts:
        part.notes.sort(key=lambda n: (n.start, n.voice))
    end = max([system_start] + [n.end for p in score.parts for n in p.notes])
    score.measures = measures_from_bars(end, bars, signatures or [(Fraction(0), (4, 4))], keys)
    starts = {m.start: m for m in score.measures}
    ends = measures_by_end(score.measures)
    for at, kind in marks:
        if kind in ("repEnd", "repEndBegin"):
            ending = ends.get(at)
            if ending is not None:
                ending.repeat_end = 2
        if kind in ("repBegin", "repEndBegin") and at in starts:
            starts[at].repeat_start = True
    score.groups = _brackets(layout, layouts, order)
    return score


def _chord(part: Part, element, position: Fraction, length: Fraction, voice: int) -> None:
    heads = _child(element, "heads")
    pitches, ties = [], []
    for head in (_children(heads, "head") if heads is not None else []):
        pitch = _pitch(head)
        if pitch is None:
            continue
        pitches.append(pitch)
        tie = _child(head, "tie")
        if tie is not None and (tie.get("begin") or "").lower() == "true":
            ties.append(pitch)
    if not pitches:
        return
    note = Note(position, length, tuple(sorted(set(pitches))), voice, tuple(sorted(set(ties))))
    lyric = _child(element, "lyric")
    for verse in (_children(lyric, "verse") if lyric is not None else []):
        text = " ".join((verse.text or "").split())
        try:
            number = int(verse.get("i") or 0) + 1
        except ValueError:
            continue
        if text and 1 <= number <= 12:
            hyphen = (verse.get("hyphen") or "").lower() == "true"
            extend = (verse.get("extender") or "").lower() == "true"
            set_syllable(note, number, Syllable(text, "begin" if hyphen else "single", extend))
    part.notes.append(note)


def _brackets(layout, layouts: list[str], order: list[str]) -> list[StaffGroup]:
    groups = []
    brackets = None
    if layout is not None:
        brackets = next((e for e in layout.iter() if _local(e.tag) == "brackets"), None)
    for bracket in (_children(brackets, "bracket") if brackets is not None else []):
        try:
            first, last = int(bracket.get("from") or 0), int(bracket.get("to") or 0)
        except ValueError:
            continue
        names = layouts[first:last + 1]
        indexes = [order.index(n) for n in names if n in order]
        if indexes and max(indexes) > min(indexes):
            curly = (bracket.get("curly") or "").lower() == "true"
            groups.append(StaffGroup(min(indexes), max(indexes), "brace" if curly else "bracket"))
    return groups


def read_capella(path: Path, max_notes: int = 200_000) -> Score:
    from engine.formats.common.safety import SafeZip, UnsafeDocument
    from engine.formats.notation.lyrics import normalize

    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    try:
        with SafeZip(path, MAX_FILE_BYTES) as archive:
            name = "score.xml" if "score.xml" in archive else next(
                (n for n in archive.namelist() if n.lower().endswith(".xml") and not n.upper().startswith("META-INF")), None)
            if name is None:
                raise NotationError("the .capx archive has no score.xml")
            data = archive.read(name, MAX_FILE_BYTES)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except NotationError:
        raise
    except Exception as exc:                          # zipfile.BadZipFile and friends
        raise NotationError(f"cannot read the .capx archive: {type(exc).__name__}: {exc}") from exc
    score = parse_capella(data, max_notes)
    # the hyphen only says "a syllable follows": begin / middle / end from the sequence of each voice and verse
    for part in score.parts:
        for voice in sorted({n.voice for n in part.notes}):
            notes = [n for n in part.notes if n.voice == voice]
            verses = max((len(n.verses) for n in notes), default=0)
            for number in range(verses):
                fixed = normalize([(n.verses[number] if len(n.verses) > number else None) for n in notes])
                for note, syllable in zip(notes, fixed):
                    if syllable is not None:
                        set_syllable(note, number + 1, syllable)
    return score
