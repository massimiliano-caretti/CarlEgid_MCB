"""Reading MusicXML (partwise / timewise, .musicxml / .xml / .mxl) into a Score."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.layout import clef_from
from engine.formats.notation.model import (
    ELISION, NotationError, Note, Part, Score, ScoreBuilder, StaffGroup, Syllable, midi_pitch,
    parse_fraction, parse_int,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.musicxml.common import BEAT_UNITS, HARMONY_KINDS, MAX_DIVISIONS, MAX_FILE_BYTES, STEPS


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _root_of(data: bytes) -> ElementTree.Element:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise NotationError(f"the MusicXML is not well formed: {exc}") from exc
    tag = _local(root.tag)
    if tag not in ("score-partwise", "score-timewise"):
        raise NotationError(f"not a MusicXML score (root element <{tag}>, expected score-partwise or score-timewise)")
    return root


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def mxl_score_bytes(path: Path) -> bytes:
    """The score inside a compressed .mxl (META-INF/container.xml rootfile, else the first .xml / .musicxml)."""
    from engine.formats.common.safety import SafeZip, UnsafeDocument, safe_xml

    try:
        with SafeZip(path, MAX_FILE_BYTES) as archive:
            target = None
            if "META-INF/container.xml" in archive:
                container = safe_xml(archive.read("META-INF/container.xml", 1024 * 1024))
                for element in container.iter():
                    if _local(element.tag) == "rootfile" and element.get("full-path"):
                        path_inside = element.get("full-path")
                        media = element.get("media-type", "")
                        if not media or "musicxml" in media or media.endswith("xml"):
                            target = path_inside
                            break
            if target is None:
                target = next((name for name in archive.namelist() if not name.upper().startswith("META-INF/")
                               and name.lower().endswith((".xml", ".musicxml"))), None)
            if target is None or target not in archive:
                raise NotationError("compressed MusicXML (.mxl) without a score inside")
            return archive.read(target, MAX_FILE_BYTES)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except (OSError, ValueError, KeyError) as exc:
        if isinstance(exc, NotationError):
            raise
        raise NotationError(f"cannot read the .mxl archive: {exc}") from exc
    except Exception as exc:                     # zipfile.BadZipFile and friends
        raise NotationError(f"cannot read the .mxl archive: {type(exc).__name__}: {exc}") from exc


def is_musicxml_bytes(head: bytes) -> bool:
    return b"<score-partwise" in head or b"<score-timewise" in head


def read_musicxml(path: Path, max_notes: int = 200_000) -> Score:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    data = mxl_score_bytes(path) if path.suffix.lower() == ".mxl" else path.read_bytes()
    return parse_musicxml(data, max_notes)


def _text(element: ElementTree.Element | None, path: str, default: str = "") -> str:
    if element is None:
        return default
    found = element.find(path)
    return (found.text or "").strip() if found is not None and found.text else default


def _int(text: str, default: int = 0) -> int:
    return parse_int(text, default)


def _number(text: str) -> Fraction | None:
    return parse_fraction(text)


def _alter(text: str) -> int:
    """A chromatic alteration (<alter>, <tuning-alter>, <root-alter>): rounded, at most a triple sharp / flat."""
    value = parse_fraction(text)
    return max(-3, min(3, round(value))) if value is not None else 0


def parse_musicxml(data: bytes, max_notes: int = 200_000) -> Score:
    root = _root_of(data)
    builder = ScoreBuilder("MusicXML", max_notes)
    score = builder.score
    score.title = _text(root, "work/work-title") or _text(root, "movement-title")
    for creator in root.findall("identification/creator"):
        if creator.get("type", "composer") == "composer" and (creator.text or "").strip():
            score.composer = creator.text.strip()
            break
    infos = _part_list(root)
    if _local(root.tag) == "score-partwise":
        streams = [(part.get("id", ""), part.findall("measure")) for part in root.findall("part")]
    else:
        order: list[str] = []
        by_part: dict[str, list[ElementTree.Element]] = {}
        for measure in root.findall("measure"):
            for part in measure.findall("part"):
                pid = part.get("id", "")
                if pid not in by_part:
                    order.append(pid)
                    by_part[pid] = []
                # the part element of a timewise measure holds what a partwise measure holds; the measure's
                # attributes (number, implicit) come from the enclosing measure
                for name, value in measure.attrib.items():
                    if name != "id":
                        part.set(name, value)
                by_part[pid].append(part)
        streams = [(pid, by_part[pid]) for pid in order]
    if not streams:
        raise NotationError("the MusicXML score has no parts")
    for number, (pid, measures) in enumerate(streams):
        info = infos.get(pid, {})
        part = Part(info.get("name") or pid or f"Part {number + 1}", info.get("program", 0), info.get("drums", False),
                    instrument=info.get("instrument", ""))
        index = builder.add_part(part)
        _read_part(builder, index, measures, info, first=number == 0)
    score = builder.finish()
    score.groups = [g for g in _part_groups(root) if g.last < len(score.parts)]
    return score


def _part_list(root: ElementTree.Element) -> dict[str, dict]:
    infos: dict[str, dict] = {}
    for score_part in root.findall("part-list/score-part"):
        pid = score_part.get("id", "")
        info: dict = {"name": _text(score_part, "part-name"), "unpitched": {}}
        instruments = {inst.get("id", ""): _text(inst, "instrument-name") for inst in score_part.findall("score-instrument")}
        if instruments:
            info["instrument"] = next(iter(instruments.values()))
        for midi in score_part.findall("midi-instrument"):
            channel = _int(_text(midi, "midi-channel"), 0)
            program = _int(_text(midi, "midi-program"), 0)
            if channel == 10:
                info["drums"] = True
            if program and "program" not in info:
                info["program"] = max(0, min(127, program - 1))
            unpitched = _int(_text(midi, "midi-unpitched"), 0)
            if unpitched:
                info["unpitched"][midi.get("id", "")] = max(0, min(127, unpitched - 1))
                info["drums"] = True if channel in (0, 10) else info.get("drums", False)
        infos[pid] = info
    return infos


def _read_part(builder: ScoreBuilder, part_index: int, measures: list[ElementTree.Element], info: dict,
               first: bool) -> None:
    divisions = 1
    transpose = 0
    ending: tuple[int, ...] = ()
    last_start = Fraction(0)
    tab = {"staves": 1, "tab": set()}       # a fretted part: its staff count and its TAB staves
    lyric_numbers: dict[str, int] = {}      # <lyric number> -> verse (numbers, or names in order of appearance)
    for measure_index, element in enumerate(measures):
        measure = builder.measure(measure_index)
        if first:
            measure.number = element.get("number") or measure.number
        position = Fraction(0)
        if ending and first:
            measure.endings = ending
        for child in element:
            tag = _local(child.tag)
            if tag == "attributes":
                divisions = max(1, min(MAX_DIVISIONS, _int(_text(child, "divisions"), divisions) or divisions))
                if first:
                    _attributes(builder, measure_index, child)
                for transposition in child.findall("transpose"):
                    transpose = _int(_text(transposition, "chromatic")) + 12 * _int(_text(transposition, "octave-change"))
                _tab_attributes_of(builder.score.parts[part_index], child, tab)
            elif tag == "note":
                if child.find("grace") is not None or child.find("cue") is not None:
                    continue
                duration = Fraction(_int(_text(child, "duration")), divisions)
                if child.find("chord") is not None:
                    start = last_start
                else:
                    start = position
                    position += duration
                last_start = start
                builder.reach(measure_index, position)
                staff = _int(_text(child, "staff"), 1) or 1
                if tab["tab"] and tab["staves"] >= 2 and staff not in tab["tab"]:
                    continue                # the standard staff's copy of the TAB staff's notes
                if child.find("rest") is not None:
                    continue
                pitch = _pitch_of(child, transpose, info)
                if pitch is None:
                    continue
                tied = any(t.get("type") == "start" for t in child.findall("tie")) or \
                    any(t.get("type") in ("start", "let-ring") for t in child.findall("notations/tied"))
                verses = _lyrics_of(child, lyric_numbers)
                lyric = verses[0].token if verses and verses[0] else ""
                voice = _int(_text(child, "voice"), 1) or 1
                if (staff in tab["tab"] or (staff == 2 and tab["staves"] >= 2)) and voice > 4:
                    voice -= 4
                fret = None
                technical = child.find("notations/technical")
                if technical is not None and technical.find("fret") is not None and technical.find("string") is not None:
                    fret = (_int(_text(technical, "string"), 1), _int(_text(technical, "fret"), 0))
                grand = tab["staves"] >= 2 and not tab["tab"]
                _add(builder, part_index, measure_index, start, duration, pitch, voice, tied, lyric,
                     chord=child.find("chord") is not None, fret=fret, verses=verses, staff=staff if grand else 0)
            elif tag == "harmony":
                symbol = _harmony_text(child)
                if symbol:
                    offset = position + Fraction(_int(_text(child, "offset")), divisions)
                    builder.chord_symbol(part_index, measure_index, max(Fraction(0), offset), symbol)
            elif tag == "backup":
                position = max(Fraction(0), position - Fraction(_int(_text(child, "duration")), divisions))
            elif tag == "forward":
                position += Fraction(_int(_text(child, "duration")), divisions)
                builder.reach(measure_index, position)
            elif tag in ("direction", "sound"):
                sounds = [child] if tag == "sound" else child.findall("sound")
                offset = position + Fraction(_int(_text(child, "offset")), divisions) if tag == "direction" else position
                bpm = None
                for sound in sounds:
                    if sound.get("tempo"):
                        bpm = _number(sound.get("tempo"))
                if bpm is None and tag == "direction":
                    metronome = child.find("direction-type/metronome")
                    if metronome is not None:
                        unit = BEAT_UNITS.get(_text(metronome, "beat-unit"), Fraction(1))
                        if metronome.find("beat-unit-dot") is not None:
                            unit *= Fraction(3, 2)
                        per_minute = _number(_text(metronome, "per-minute"))
                        if per_minute:
                            bpm = per_minute * unit
                if bpm and 5 <= bpm <= 1000 and first:
                    measure.tempos.append((max(Fraction(0), offset), float(bpm)))
            elif tag == "barline" and first:
                repeat = child.find("repeat")
                if repeat is not None:
                    if repeat.get("direction") == "forward":
                        measure.repeat_start = True
                    elif repeat.get("direction") == "backward":
                        measure.repeat_end = max(2, _int(repeat.get("times") or "2", 2))
                for volta in child.findall("ending"):
                    numbers = tuple(n for n in (_int(x) for x in (volta.get("number") or "").replace(",", " ").split()) if n)
                    if volta.get("type") == "start":
                        ending = numbers or (1,)
                        measure.endings = ending
                    elif volta.get("type") in ("stop", "discontinue"):
                        if not measure.endings:
                            measure.endings = numbers or ending
                        ending = ()
    if tab["staves"] >= 2 and not tab["tab"]:
        builder.score.parts[part_index].staves = 2         # a grand staff (piano): the notes keep their staff


def _tab_attributes_of(part: Part, element: ElementTree.Element, tab: dict) -> None:
    """Staff count, TAB clefs, and the tuning / capo of a TAB staff's staff-details."""
    if element.find("staves") is not None:
        tab["staves"] = max(1, _int(_text(element, "staves"), 1))
    for clef in element.findall("clef"):
        number = _int(clef.get("number") or "1", 1)
        if _text(clef, "sign").upper() == "TAB":
            tab["tab"].add(number)
        else:
            tab["tab"].discard(number)
            if number == 1 and not part.clef:
                part.clef = clef_from(_text(clef, "sign"), _int(_text(clef, "line"), 2),
                                      _int(_text(clef, "clef-octave-change"), 0))
    for details in element.findall("staff-details"):
        lines = []
        for tuning in details.findall("staff-tuning"):
            step = _text(tuning, "tuning-step").upper()
            if step in STEPS:
                pitch = midi_pitch(step, _alter(_text(tuning, "tuning-alter")), _int(_text(tuning, "tuning-octave"), 3))
                lines.append((_int(tuning.get("line") or "0", 0), pitch))
        if lines and 0 <= min(p for _, p in lines) and max(p for _, p in lines) <= 127:
            part.tuning = tuple(p for _, p in sorted(lines))[:12]
            part.capo = max(0, min(24, _int(_text(details, "capo"), 0)))


def _attributes(builder: ScoreBuilder, measure_index: int, element: ElementTree.Element) -> None:
    measure = builder.measure(measure_index)
    key = element.find("key")
    if key is not None and key.find("fifths") is not None:
        mode = _text(key, "mode", "major").lower()
        measure.key = (max(-7, min(7, _int(_text(key, "fifths")))), mode in ("minor", "aeolian"))
    time = element.find("time")
    if time is not None and time.find("beats") is not None:
        beats = sum(_int(x) for x in _text(time, "beats").split("+"))
        beat_type = _int(_text(time, "beat-type"), 4)
        if 1 <= beats <= 64 and beat_type in (1, 2, 4, 8, 16, 32, 64):
            measure.time = (beats, beat_type)
    # later measures inherit (ScoreBuilder.measure copies the previous one's time and key when it creates a measure)


def _pitch_of(note: ElementTree.Element, transpose: int, info: dict) -> int | None:
    pitch = note.find("pitch")
    if pitch is not None:
        step = _text(pitch, "step").upper()
        if len(step) != 1 or step not in "CDEFGAB":    # "CD" passed the substring test (review 2026-10-29)
            return None
        alter = _alter(_text(pitch, "alter"))
        value = midi_pitch(step, alter, _int(_text(pitch, "octave"), 4)) + transpose
        return value if 0 <= value <= 127 else None
    unpitched = note.find("unpitched")
    if unpitched is not None:
        instrument = note.find("instrument")
        if instrument is not None and instrument.get("id") in info.get("unpitched", {}):
            return info["unpitched"][instrument.get("id")]
        step = _text(unpitched, "display-step", "C").upper()
        if step not in STEPS:
            return None
        return midi_pitch(step, 0, _int(_text(unpitched, "display-octave"), 4))
    return None


def _add(builder: ScoreBuilder, part: int, measure: int, offset: Fraction, duration: Fraction, pitch: int, voice: int,
         tied: bool, lyric: str, chord: bool, fret: tuple[int, int] | None = None,
         verses: tuple[Syllable | None, ...] = (), staff: int = 0) -> None:
    """A note, joined to the chord started at the same offset in the same voice when <chord/> says so."""
    frets = ((pitch, fret[0], fret[1]),) if fret else ()
    if chord and builder._pending:
        last = builder._pending[-1]
        if last.part == part and last.measure == measure and last.offset == offset and last.note.voice == voice:
            note = last.note
            note.pitches = tuple(sorted(set(note.pitches) | {pitch}))
            note.frets += frets
            if tied:
                note.ties = tuple(sorted(set(note.ties) | {pitch}))
            if duration > note.duration:
                note.duration = duration
                builder.reach(measure, offset + duration)
            if verses and not note.verses:
                note.verses, note.lyric = verses, lyric
            return
    builder.note(part, measure, offset, Note(offset, duration, (pitch,), voice, (pitch,) if tied else (), lyric,
                                             frets=frets, verses=verses, staff=staff))


def _lyrics_of(note: ElementTree.Element, numbers: dict[str, int]) -> tuple[Syllable | None, ...]:
    """
    The syllable of each verse of a <note>: <lyric number> (a verse number, or a name numbered in order of
    appearance), <syllabic>, the <text> pieces (joined by an undertie where an <elision> separates them), <extend>
    (an extender line starts; a lyric with only an extend continues the melisma: no syllable).
    """
    found: dict[int, Syllable] = {}
    for element in note.findall("lyric"):
        key = (element.get("number") or "1").strip() or "1"
        if key not in numbers:
            numbers[key] = int(key) if key.isdigit() and 0 < int(key) <= 12 else len(numbers) + 1
        verse = numbers[key]
        if not 1 <= verse <= 12:
            continue
        pieces = [t.text or "" for t in element.findall("text")]
        if not any(piece.strip() for piece in pieces):
            continue
        syllabic = _text(element, "syllabic", "single")
        extend = element.find("extend")
        found[verse] = Syllable(ELISION.join(p.strip() for p in pieces), syllabic if syllabic in
                                ("single", "begin", "middle", "end") else "single",
                                extend is not None and extend.get("type", "start") == "start")
    if not found:
        return ()
    return tuple(found.get(number) for number in range(1, max(found) + 1))


def _harmony_text(element: ElementTree.Element) -> str:
    """A <harmony> as a chord symbol: root, the kind (its text attribute when given), the bass after a slash."""
    kind_element = element.find("kind")
    kind = (kind_element.text or "").strip() if kind_element is not None else ""
    if kind == "none":
        return "N.C."
    step = _text(element, "root/root-step").upper()
    if step not in STEPS:
        return ""
    root = step + _accidental_text(_text(element, "root/root-alter"))
    shown = kind_element.get("text") if kind_element is not None else None
    suffix = shown if shown is not None else HARMONY_KINDS.get(kind, "")
    bass_step = _text(element, "bass/bass-step").upper()
    bass = ("/" + bass_step + _accidental_text(_text(element, "bass/bass-alter"))) if bass_step in STEPS else ""
    return root + suffix + bass


def _accidental_text(alter: str) -> str:
    value = _alter(alter)
    return "#" * value if value > 0 else "b" * -value


def _part_groups(root: ElementTree.Element) -> list[StaffGroup]:
    """The <part-group> brackets and braces of the part list, as part index ranges."""
    groups: list[StaffGroup] = []
    open_groups: dict[str, StaffGroup] = {}
    index = -1
    part_list = root.find("part-list")
    if part_list is None:
        return groups
    for child in part_list:
        tag = _local(child.tag)
        if tag == "score-part":
            index += 1
        elif tag == "part-group":
            number = child.get("number") or "1"
            if child.get("type") == "start":
                symbol = _text(child, "group-symbol", "bracket")
                open_groups[number] = StaffGroup(index + 1, index + 1, symbol if symbol in
                                                 ("bracket", "brace", "line", "square", "none") else "bracket",
                                                 _text(child, "group-name"), _text(child, "group-barline", "yes") != "no")
            elif child.get("type") == "stop" and number in open_groups:
                group = open_groups.pop(number)
                if index >= group.first:
                    group.last = index
                    groups.append(group)
    return sorted(groups, key=lambda g: (g.first, -g.last))
