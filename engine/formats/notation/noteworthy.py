"""
NoteWorthy Composer text format (.nwctxt, NoteWorthy Composer 2.5 / 2.75): reading and writing.

The file starts with !NoteWorthyComposer(2.75) and ends with !NoteWorthyComposer-End; every other line is an object
"|Kind|Field:value|Field:value" (text values in double quotes with \\" \\' \\n \\r escapes).
  |SongInfo|Title|Author        the title and the composer
  |AddStaff|Name|Group          a new staff; |StaffProperties| gives its BracketWithNext / BraceWithNext and Layer
                                (a layered staff is drawn on the next one: its notes are another voice of that staff),
                                |StaffInstrument|Patch the MIDI program, |Lyrics| and |Lyric1| |Lyric2|... the verses
  |Clef|Type|OctaveShift        Treble, Bass, Alto, Tenor, Percussion; Octave Down = a tenor's treble clef
  |Key|Signature                F#,C# or Bb,Eb (C = none)
  |TimeSig|Signature            3/4, Common, AllaBreve
  |Tempo|Tempo|Base             beats per minute of a base value (Quarter, Eighth, Half, dotted)
  |Note|Dur|Pos  |Chord|Dur|Pos  |Rest|Dur
                                Dur: Whole, Half, 4th ... 64th with Dotted / DblDotted / Triplet / Grace (grace notes
                                take no time); Pos: the staff position (0 = the middle line, one step per line or
                                space) with an accidental before it (# b n x v) and ^ after it for a tie; a chord
                                lists several positions
  |Bar|Style                    Single, Double, SectionClose, Local / Master RepeatOpen / RepeatClose (|Ending| marks
                                volta endings)
Accidentals last until the bar line, the key signature applies otherwise. The lyrics of a staff are spread over its
notes in order (rests take none; a note tied from the previous one or slurred into takes none, as NoteWorthy's
standard rules do), in the w: syntax of engine/formats/notation/lyrics.py (hyphens between syllables, _ to hold one, spaces
between words).

Writing: one staff per voice (the voices after the first of a part are layered on it), its clef / key / time / tempo,
the notes and rests with their positions, ties and triplets, bar lines with repeats, the verses as Lyric lines;
brackets and braces from the score's groups.
"""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from engine.formats.notation.layout import Event, clef_name, event_syllables, measure_events, staff_parts
from engine.formats.notation.lyrics import MAX_VERSES, assign_verse, verse_text
from engine.formats.notation.model import (
    MAX_PARTS, Measure, NotationError, Note, Part, Score, StaffGroup, bpm_text, key_alterations, measures_by_end,
    measures_from_bars, midi_pitch, notation_of, spell, split_duration,
)
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 16 * 1024 * 1024
DURATIONS = {"whole": Fraction(4), "half": Fraction(2), "4th": Fraction(1), "8th": Fraction(1, 2),
             "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16)}
DURATION_NAMES = {"whole": "Whole", "half": "Half", "quarter": "4th", "eighth": "8th", "16th": "16th", "32nd": "32nd",
                  "64th": "64th"}
STEPS = "CDEFGAB"
# the diatonic number (octave * 7 + step) of each clef's middle line
MIDDLE_LINES = {"treble": 4 * 7 + 6, "bass": 3 * 7 + 1, "alto": 4 * 7 + 0, "tenor": 3 * 7 + 5,
                "percussion": 3 * 7 + 1}
NWC_CLEFS = {"treble": ("Treble", ""), "treble_8": ("Treble", "Octave Down"), "treble^8": ("Treble", "Octave Up"),
             "bass": ("Bass", ""), "bass_8": ("Bass", "Octave Down"), "alto": ("Alto", ""), "tenor": ("Tenor", ""),
             "percussion": ("Percussion", "")}
ACCIDENTAL_ALTERS = {"#": 1, "b": -1, "n": 0, "x": 2, "v": -2}
ALTER_ACCIDENTALS = {1: "#", -1: "b", 0: "n", 2: "x", -2: "v"}
TEMPO_BASES = {"eighth": Fraction(1, 2), "eighth dotted": Fraction(3, 4), "quarter": Fraction(1),
               "quarter dotted": Fraction(3, 2), "half": Fraction(2), "half dotted": Fraction(3)}
FIELD = re.compile(r'\|([A-Za-z0-9]+)(?::("(?:[^"\\]|\\.)*"|[^|]*))?')
POSITION = re.compile(r"([#bnxv]?)(-?\d+)([a-zA-Z]?)(\^?)")


def _fields(line: str) -> tuple[str, dict[str, str]]:
    """(object kind, {field: value}) of a "|Kind|Field:value..." line, the quoted values unescaped."""
    matches = FIELD.findall(line)
    if not matches:
        return "", {}
    kind = matches[0][0]
    values: dict[str, str] = {}
    for name, value in matches[1:]:
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            value = re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), value[1:-1])
        values[name] = value.strip() if not value.startswith(" ") else value
    return kind, values


def _length(text: str) -> Fraction | None:
    """The length (quarter notes) of a Dur value; 0 for a grace note; None when it is not understood."""
    words = [w.strip() for w in text.split(",")]
    base = DURATIONS.get(words[0].lower()) if words else None
    if base is None:
        return None
    flags = {w.split("=")[0].lower() for w in words[1:]}
    if "grace" in flags:
        return Fraction(0)
    if "dbldotted" in flags:
        base *= Fraction(7, 4)
    elif "dotted" in flags:
        base *= Fraction(3, 2)
    if "triplet" in flags:
        base *= Fraction(2, 3)
    return base


def _key(signature: str) -> dict[str, int]:
    alters = {step: 0 for step in STEPS}
    for item in signature.split(","):
        item = item.strip()
        if len(item) == 2 and item[0].upper() in STEPS and item[1] in "#b":
            alters[item[0].upper()] = 1 if item[1] == "#" else -1
    return alters


def _fifths(alters: dict[str, int]) -> int:
    sharps = sum(1 for v in alters.values() if v > 0)
    flats = sum(1 for v in alters.values() if v < 0)
    return sharps if sharps >= flats else -flats


class _Staff:
    def __init__(self, name: str):
        self.part = Part(name)
        self.layer = False
        self.bracket = self.brace = False
        self.middle = MIDDLE_LINES["treble"]
        self.octave = 0
        self.key = {step: 0 for step in STEPS}
        self.bar: dict[int, int] = {}
        self.position = Fraction(0)
        self.notes: list[Note] = []
        self.lyric_targets: list[Note] = []
        self.verses: list[str] = []
        self.slurred = False
        self.tied: set[int] = set()
        self.bar_start = Fraction(0)
        self.bars: list[Fraction] = []
        self.marks: list[tuple[Fraction, str, int]] = []      # (position, bar style, repeat count)
        self.endings: list[tuple[Fraction, tuple[int, ...]]] = []
        self.signatures: list[tuple[Fraction, tuple[int, int]]] = []
        self.keys: list[tuple[Fraction, tuple[int, bool]]] = []
        self.tempos: list[tuple[Fraction, float]] = []


def parse_nwctxt(text: str, max_notes: int = 200_000) -> Score:
    if "!NoteWorthyComposer" not in text[:200] and "|AddStaff" not in text:
        raise NotationError("not a NoteWorthy Composer text file (no !NoteWorthyComposer header)")
    score = Score(source_format="NoteWorthy Composer")
    staves: list[_Staff] = []
    count = 0
    staff: _Staff | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        kind, values = _fields(line)
        if kind == "SongInfo":
            score.title = values.get("Title", "")[:200]
            score.composer = values.get("Author", "")[:200]
            continue
        if kind == "AddStaff":
            if len(staves) >= MAX_PARTS:
                raise NotationError(f"too many staves (limit {MAX_PARTS:,})")
            staff = _Staff(values.get("Name") or f"Staff {len(staves) + 1}")
            staves.append(staff)
            continue
        if staff is None:
            continue
        bars, marks, endings = staff.bars, staff.marks, staff.endings
        signatures, keys, tempos = staff.signatures, staff.keys, staff.tempos
        if kind == "StaffProperties":
            staff.layer = staff.layer or values.get("Layer", "N") == "Y"
            staff.bracket = staff.bracket or values.get("BracketWithNext", "N") == "Y"
            staff.brace = staff.brace or values.get("BraceWithNext", "N") == "Y"
        elif kind == "StaffInstrument" and values.get("Patch", "").isdigit():
            staff.part.program = max(0, min(127, int(values["Patch"])))
        elif kind.startswith("Lyric") and kind[5:].isdigit() and "Text" in values:
            staff.verses.append(values["Text"])
        elif kind == "Clef":
            clef = values.get("Type", "Treble").lower()
            staff.middle = MIDDLE_LINES.get(clef, MIDDLE_LINES["treble"])
            shift = values.get("OctaveShift", "")
            staff.octave = -7 if "Down" in shift else 7 if "Up" in shift else 0
            name = {"treble": "treble_8" if staff.octave < 0 else "treble", "bass": "bass", "alto": "alto",
                    "tenor": "tenor", "percussion": "percussion"}.get(clef, "")
            staff.part.clef = staff.part.clef or name
            if clef == "percussion":
                staff.part.drums = True
        elif kind == "Key":
            staff.key = _key(values.get("Signature", "C"))
            keys.append((staff.position, (_fifths(staff.key), False)))
        elif kind == "TimeSig":
            signature = values.get("Signature", "4/4")
            time = (4, 4) if signature == "Common" else (2, 2) if signature == "AllaBreve" else None
            match = re.fullmatch(r"(\d+)/(\d+)", signature)
            if match and 1 <= int(match.group(1)) <= 64 and int(match.group(2)) in (1, 2, 4, 8, 16, 32, 64):
                time = (int(match.group(1)), int(match.group(2)))
            if time:
                signatures.append((staff.position, time))
        elif kind == "Tempo" and values.get("Tempo", "").replace(".", "", 1).isdigit() and len(values["Tempo"]) <= 12:
            # (a 400-digit tempo overflowed float(): review 2026-10-29)
            base = TEMPO_BASES.get(values.get("Base", "Quarter").lower(), Fraction(1))
            bpm = float(Fraction(values["Tempo"]) * base)
            if 5 <= bpm <= 1000:
                tempos.append((staff.position, bpm))
        elif kind == "Bar":
            staff.bar = {}
            staff.bar_start = staff.position
            bars.append(staff.position)
            repeat = values.get("Repeat", "")    # |Repeat:N| of a repeat close, read back (review 2026-10-29)
            marks.append((staff.position, values.get("Style", "Single"), int(repeat) if repeat.isdigit()
                          and 2 <= int(repeat) <= 99 else 2))
        elif kind == "Ending":
            numbers = tuple(int(n) for n in re.findall(r"\d+", values.get("Endings", "")))
            if numbers:
                endings.append((staff.position, numbers))
        elif kind in ("Note", "Chord", "Rest", "RestChord"):
            length = _length(values.get("Dur", ""))
            if length is None:
                warning = f"NoteWorthy: duration '{values.get('Dur', '')[:40]}' not understood (skipped)"
                if warning not in score.warnings and len(score.warnings) < 20:
                    score.warnings.append(warning)
                continue
            if length == 0:
                continue                             # a grace note
            if kind in ("Rest", "RestChord"):
                if values.get("Dur", "").split(",")[0].lower() == "whole" and staff.position == staff.bar_start:
                    time = signatures[-1][1] if signatures else (4, 4)
                    length = Fraction(time[0] * 4, time[1])
                staff.position += length
                staff.slurred = False
                continue
            count += 1
            if count > max_notes:
                raise NotationError(f"too many notes (limit {max_notes:,})")
            pitches, ties = [], []
            for position in values.get("Pos", "").split(","):
                match = POSITION.fullmatch(position.strip())
                if not match:
                    continue
                pitch = _staff_pitch(staff, match.group(1), int(match.group(2)))
                if pitch is None:
                    continue
                pitches.append(pitch)
                if match.group(4):
                    ties.append(pitch)
            if pitches:
                note = Note(staff.position, length, tuple(sorted(set(pitches))), 1, tuple(sorted(set(ties))))
                staff.notes.append(note)
                # NoteWorthy's standard rules: a note tied from the previous one or slurred into takes no syllable
                if not (staff.slurred or set(note.pitches) <= staff.tied):
                    staff.lyric_targets.append(note)
                staff.tied = set(ties)
                staff.slurred = "Slur" in values.get("Dur", "")
            staff.position += length
    if not staves:
        raise NotationError("the NoteWorthy file has no staff (|AddStaff)")
    # the measures, keys, meters and tempos of the first staff that is not layered on another one
    main = next((s for s in staves if not s.layer), staves[0])
    return _build(score, staves, main.bars, main.marks + [m for s in staves for m in s.marks if s is not main
                                                          and "Repeat" in m[1]],
                  main.endings, main.signatures, main.keys, main.tempos)


def _staff_pitch(staff: _Staff, accidental: str, position: int) -> int | None:
    number = staff.middle + position + staff.octave
    octave, step_index = divmod(number, 7)
    step = STEPS[step_index]
    if accidental:
        alter = ACCIDENTAL_ALTERS[accidental]
        staff.bar[number] = alter
    else:
        alter = staff.bar.get(number, staff.key.get(step, 0))
    value = midi_pitch(step, alter, octave)
    return value if 0 <= value <= 127 else None


def _build(score: Score, staves: list[_Staff], bars, marks, endings, signatures, keys, tempos) -> Score:
    for staff in staves:
        for number, text in enumerate(staff.verses[:MAX_VERSES], 1):
            assign_verse(staff.lyric_targets, number, text.replace("\r", " ").replace("\n", " "))
    # a layered staff is drawn on the next one: its notes are another voice of that staff's part
    parts: list[Part] = []
    owner: dict[int, int] = {}
    pending: list[_Staff] = []
    for index, staff in enumerate(staves):
        pending.append(staff)
        if staff.layer and index + 1 < len(staves):
            continue
        main = pending[-1]
        part = main.part
        part.notes = list(main.notes)
        for voice, layered in enumerate(pending[:-1], 2):
            for note in layered.notes:
                note.voice = min(4, voice)
            part.notes += layered.notes
            part.voice_names[voice] = layered.part.name
        if len(pending) > 1:
            named = [n.strip() for n in main.part.name.split("/")]
            layered_names = [s.part.name for s in pending[:-1]]
            if len(named) == len(pending) and named[1:] == layered_names:
                part.voice_names[1] = named[0]           # "Soprano/Alto" over its layered "Alto"
            elif all(n == main.part.name or n.startswith(main.part.name + " ") for n in layered_names):
                for voice in range(2, len(pending) + 1):
                    part.voice_names.pop(voice, None)    # "Piano" layered on "Piano": voices of one instrument
            else:
                part.voice_names[1] = main.part.name
                part.name = "/".join([main.part.name] + layered_names)
        part.notes.sort(key=lambda n: (n.start, n.voice))
        for staff_in in pending:
            owner[id(staff_in)] = len(parts)
        parts.append(part)
        pending = []
    # two braced staves of the same name are one part on a grand staff (a piano)
    merged: dict[int, int] = {}
    for index, staff in enumerate(staves[:-1]):
        upper, lower = owner[id(staff)], owner[id(staves[index + 1])]
        if staff.brace and lower == upper + 1 and parts[upper].name == parts[lower].name and \
                parts[upper].staves == 1 and upper not in merged and lower not in merged:
            for note in parts[upper].notes:
                note.staff = 1
            for note in parts[lower].notes:
                note.staff = 2
            parts[upper].notes = sorted(parts[upper].notes + parts[lower].notes, key=lambda n: (n.start, n.staff, n.voice))
            parts[upper].staves = 2
            parts[upper].clef = ""
            merged[lower] = upper
            staff.brace = False
    kept = [i for i in range(len(parts)) if i not in merged]
    renumber = {old: new for new, old in enumerate(kept)}
    renumber.update({old: renumber[target] for old, target in merged.items()})
    owner = {key: renumber[value] for key, value in owner.items()}
    parts = [parts[i] for i in kept]
    score.parts = parts
    end = max([Fraction(0)] + [s.position for s in staves])
    score.measures = measures_from_bars(end, bars, signatures or [(Fraction(0), (4, 4))], keys, tempos)
    starts = {m.start: m for m in score.measures}
    ends = measures_by_end(score.measures)
    for at, style, times in marks:
        if "RepeatClose" in style:
            ending = ends.get(at)
            if ending is not None:
                ending.repeat_end = times
        if "RepeatOpen" in style and at in starts:
            starts[at].repeat_start = True
    for at, numbers in endings:
        if at in starts:
            starts[at].endings = numbers
    groups = []
    for index, staff in enumerate(staves):
        if (staff.bracket or staff.brace) and index + 1 < len(staves):
            first, last = owner[id(staff)], owner[id(staves[index + 1])]
            if last > first:
                symbol = "brace" if staff.brace else "bracket"
                if groups and groups[-1].symbol == symbol and groups[-1].last == first:
                    groups[-1].last = last
                else:
                    groups.append(StaffGroup(first, last, symbol))
    score.groups = groups
    return score


def read_nwctxt(path: Path, max_notes: int = 200_000) -> Score:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_nwctxt(text, max_notes)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _quote(text: str) -> str:
    text = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("'", "\\'").replace("\n", "\\n")
    # \r escaped too, and the other characters str.splitlines() breaks at become spaces: one object per line
    text = re.sub(r"[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]", " ", text.replace("\r", "\\r"))
    return '"' + text + '"'


def _signature(fifths: int) -> str:
    if fifths > 0:
        return ",".join(f"{s}#" for s in "FCGDAEB"[:fifths])
    if fifths < 0:
        return ",".join(f"{s}b" for s in "BEADGCF"[:-fifths])
    return "C"


def _dur(piece: Fraction) -> str:
    shape = notation_of(piece)
    if shape is None or shape[0] not in DURATION_NAMES or shape[2] not in (None, (3, 2)):
        # NoteWorthy has no 128ths and no tuplet but the triplet: a quarter note or 16th written in their place
        # shifted every later note (review 2026-10-29)
        raise NotationError(f"a duration of {piece} quarter notes cannot be written for NoteWorthy (no 128th notes, "
                            "no tuplets other than triplets)")
    name, dots, ratio = shape
    text = DURATION_NAMES[name] + (",DblDotted" if dots == 2 else ",Dotted" if dots == 1 else "")
    return text + (",Triplet" if ratio == (3, 2) else "")


MAX_TIED_WHOLE_NOTES = 4096                 # a longer note (a damaged or absurd duration) is refused, not looped over


def _pieces(duration: Fraction) -> list[Fraction]:
    """Tied pieces NoteWorthy can show (no breve: two tied whole notes)."""
    out = []
    for piece in split_duration(duration):
        if piece > 4 * MAX_TIED_WHOLE_NOTES:
            raise NotationError(f"a note of {float(piece):.3g} quarter notes is too long to write for NoteWorthy")
        while piece > 6:                    # longer than a dotted whole note
            out.append(Fraction(4))
            piece -= 4
        out.append(piece)
    return out


def write_nwctxt(score: Score) -> str:
    if not score.measures:
        raise NotationError("the score has no measures")
    lines = ["!NoteWorthyComposer(2.75)", "|Editor|ActiveStaff:1|CaretIndex:1|CaretPos:0",
             f"|SongInfo|Title:{_quote(score.title or 'Untitled')}|Author:{_quote(score.composer)}|Lyricist:\"\"|"
             'Copyright1:""|Copyright2:""',
             '|PgSetup|StaffSize:16|Zoom:4|TitlePage:Y|JustifyVertically:Y|PrintSystemSepMark:N|ExtendLastSystem:N|'
             'DurationPadding:Y|PageNumbers:0|StaffLabels:None|BarNumbers:None|StartingBar:1']
    groups = [g for g in score.groups if 0 <= g.first <= g.last < len(score.parts)]
    staff_rows: list[tuple[int, Part, Part, int, bool]] = []          # (part index, whole, staff part, voice, layered)
    for index, whole in enumerate(score.parts):
        for staff_number, part in enumerate(staff_parts(whole), 1):
            events = measure_events(score, part)
            voices = sorted({v for measure in events for v in measure}) or [1]
            # the voices after the first are layered staves drawn on the main one: written first, layered with next
            for voice in voices[1:] + [voices[0]]:
                staff_rows.append((index, whole, part, voice, voice != voices[0]))
    for row, (index, whole, part, voice, layered) in enumerate(staff_rows):
        is_last_of_part = row + 1 >= len(staff_rows) or staff_rows[row + 1][0] != index
        next_index = staff_rows[row + 1][0] if row + 1 < len(staff_rows) else None
        bracket = any(g.symbol == "bracket" and g.first <= index and next_index is not None and next_index <= g.last
                      and is_last_of_part for g in groups)
        brace = (part.staves < 2 and whole.staves >= 2 and not is_last_of_part and not layered) or any(
            g.symbol == "brace" and g.first <= index and next_index is not None and next_index <= g.last
            and is_last_of_part for g in groups)
        name = whole.voice_names.get(voice, whole.name) if layered else whole.name
        lines.append(f"|AddStaff|Name:{_quote(name[:60])}|Group:{_quote('Standard')}")
        lines.append("|StaffProperties|EndingBar:Section Close|Visible:Y|BoundaryTop:12|BoundaryBottom:12|Lines:5"
                     f"|BracketWithNext:{'Y' if bracket else 'N'}|BraceWithNext:{'Y' if brace else 'N'}"
                     f"|ConnectBarsWithNext:{'Y' if bracket or brace else 'N'}|Layer:{'Y' if layered else 'N'}"
                     "|MultiPartDotPlacement:Offset|Color:Default")
        lines.append(f"|StaffProperties|Muted:N|Volume:127|StereoPan:64|Device:0|Channel:{10 if part.drums else 1}")
        lines.append(f"|StaffInstrument|Patch:{part.program}|Trans:0|DynVel:10,30,45,60,75,92,108,127")
        lines += _staff_body(score, part, voice)
    lines.append("!NoteWorthyComposer-End")
    return "\n".join(lines) + "\n"


def _staff_body(score: Score, part: Part, voice: int) -> list[str]:
    events = measure_events(score, part)
    clef = clef_name(part)
    clef_type, shift = NWC_CLEFS.get(clef, ("Treble", ""))
    middle = MIDDLE_LINES.get(clef_type.lower(), MIDDLE_LINES["treble"]) + (-7 if "Down" in shift else 7 if "Up" in shift else 0)
    body: list[str] = []
    verses: list[list] = []
    first = score.measures[0]
    fifths = (first.key or (0, False))[0]
    body.append(f"|Clef|Type:{clef_type}" + (f"|OctaveShift:{shift}" if shift else ""))
    body.append(f"|Key|Signature:{_signature(fifths)}")
    body.append(f"|TimeSig|Signature:{first.time[0]}/{first.time[1]}")
    previous: Measure | None = None
    for index, measure in enumerate(score.measures):
        if previous is not None:
            if (previous.key or (0, False)) != (measure.key or (0, False)):
                fifths = (measure.key or (0, False))[0]
                body.append(f"|Key|Signature:{_signature(fifths)}")
            if previous.time != measure.time:
                body.append(f"|TimeSig|Signature:{measure.time[0]}/{measure.time[1]}")
        if measure.endings and (previous is None or previous.endings != measure.endings):
            body.append("|Ending|Endings:" + ",".join(str(n) for n in measure.endings))
        for offset, bpm in measure.tempos:
            if offset == 0:
                body.append(f"|Tempo|Tempo:{bpm_text(round(bpm))}|Pos:8")
        key = key_alterations(fifths)
        bar_state: dict[int, int] = {}
        voice_events = events[index].get(voice) or [Event(Fraction(0), measure.length, (), whole_measure=True)]
        body += _events(voice_events, middle, fifths, key, bar_state, verses)
        next_measure = score.measures[index + 1] if index + 1 < len(score.measures) else None
        if measure.repeat_end:
            body.append("|Bar|Style:MasterRepeatClose" + (f"|Repeat:{measure.repeat_end}" if measure.repeat_end > 2 else ""))
        elif next_measure is not None and next_measure.repeat_start:
            body.append("|Bar|Style:MasterRepeatOpen")
        elif next_measure is None:
            body.append("|Bar|Style:SectionClose")
        else:
            body.append("|Bar")
        if measure.repeat_end and next_measure is not None and next_measure.repeat_start:
            body.append("|Bar|Style:MasterRepeatOpen")
        previous = measure
    lyrics = []
    count = max((len(v) for v in verses), default=0)
    for number in range(count):
        column = [v[number] if len(v) > number else None for v in verses]
        if any(column):
            text = verse_text(column).replace("*", "_")
            lyrics.append(f"|Lyric{number + 1}|Text:{_quote(text)}")
    head = ["|Lyrics|Placement:Bottom|Align:Standard Rules|Offset:0"] + lyrics if lyrics else []
    return head + body


def _events(events: list[Event], middle: int, fifths: int, key: dict[str, int], bar_state: dict[int, int],
            verses: list) -> list[str]:
    out: list[str] = []
    pieces: list[tuple[Event, Fraction, bool, bool]] = []
    for event in events:
        parts = _pieces(event.duration)
        for number, piece in enumerate(parts):
            pieces.append((event, piece, number == 0, number == len(parts) - 1))
    # triplet groups: the first piece of each group of three marked First, the last one End
    triplets = [bool((notation_of(piece) or (None, 0, None))[2] == (3, 2)) for _, piece, _, _ in pieces]
    marks = [""] * len(pieces)
    run: list[int] = []
    for k, triplet in enumerate(triplets + [False]):
        if triplet:
            run.append(k)
        if (not triplet or len(run) == 3) and run:
            marks[run[0]] = "=First"
            if len(run) > 1:
                marks[run[-1]] = "=End"
            run = []
    for k, (event, piece, first, last) in enumerate(pieces):
        duration = _dur(piece) + marks[k]
        if not event.pitches:
            out.append(f"|Rest|Dur:{duration}")
            continue
        positions = []
        for pitch in event.pitches:
            step, alter, octave = spell(pitch, fifths)
            number = octave * 7 + STEPS.index(step)
            current = bar_state.get(number, key.get(step, 0))
            accidental = ""
            if alter != current:
                accidental = ALTER_ACCIDENTALS.get(alter, "")
                bar_state[number] = alter
            tie = (not last) or pitch in event.tie_start
            positions.append(f"{accidental}{number - middle}{'^' if tie else ''}")
        kind = "Note" if len(positions) == 1 else "Chord"
        out.append(f"|{kind}|Dur:{duration}|Pos:{','.join(positions)}")
        tied_from = first and event.tie_stop and set(event.tie_stop) >= set(event.pitches)
        if first and not tied_from:
            verses.append(event_syllables(event))
    return out
