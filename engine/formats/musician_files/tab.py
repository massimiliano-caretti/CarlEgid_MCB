"""
ASCII tablature (read and written), the JSON tablature of convert_tablature, and frets for any score.

ASCII tabs (.tab, .btab, or text): blocks of 4-8 consecutive lines made of dashes, fret numbers and bar lines, the
highest string first, each optionally labelled with its note ("e|", "B|", "D|" in drop D). The labels give the
tuning (each note put in the octave nearest the standard tuning of that string); without labels the standard tuning
of the string count is used (4 = bass, 6 = guitar, 7 = seven-string). A column where most strings have "|" is a bar
line. ASCII tabs carry no rhythm: each measure is taken as one bar of the given time signature (4/4 by default) and
a note's onset is its column's position in the measure, rounded to the sixteenth; it lasts until the next onset.
Two digits side by side are one fret (12); h p b r / \\ ~ x and the like are techniques and are skipped (x = a dead
note). Text between the blocks (lyrics, chord names, headings) is left out; blocks follow each other in time.

write_ascii_tab(): a fretted part as ASCII tab (one column per sixteenth, four measures per line).

JSON tablature: {"title", "tempo", "time_signature": "4/4", "tracks": [{"name", "instrument", "tuning": "standard" |
"drop d" | ["E2", "A2", ...], "capo", "notes": [{"start": 0, "duration": 1, "string": 1, "fret": 3} or
{"start", "duration", "frets": [[string, fret], ...]}]}]}: start and duration in quarter notes, string 1 = the
highest.

assign_frets(): strings and frets for a part that has none (a MusicXML / MIDI source made into a tablature): each
chord's pitches go, highest first, to free strings, choosing the fret nearest the current hand position (lower
frets preferred); pitches no string reaches stay in the score without a fret.
"""

from __future__ import annotations

import re
from fractions import Fraction

from engine.formats.musician_files.tabfile import STANDARD_TUNINGS, TabError, TabFile
from engine.formats.notation.model import Note, Part, Score, ScoreBuilder

DEFAULT_TUNINGS = {4: (28, 33, 38, 43), 5: (23, 28, 33, 38, 43), 6: (40, 45, 50, 55, 59, 64),
                   7: (35, 40, 45, 50, 55, 59, 64), 8: (30, 35, 40, 45, 50, 55, 59, 64)}
NAMED_TUNINGS = {name.lower(): pitches for pitches, name in STANDARD_TUNINGS.items()}
NAMED_TUNINGS.update({"standard": DEFAULT_TUNINGS[6], "guitar": DEFAULT_TUNINGS[6], "bass": DEFAULT_TUNINGS[4],
                      "drop d": (38, 45, 50, 55, 59, 64), "ukulele": (67, 60, 64, 69), "7-string": DEFAULT_TUNINGS[7]})
MAX_FRET = 24
TAB_LINE = re.compile(r"^\s*([A-Ga-g][#b]?\d?)?\s*([|:\[])?([-\d|hpbrx/\\~()*<>.^sStTPM=:\]]{4,})\s*$")
PC = {"c": 0, "c#": 1, "db": 1, "d": 2, "d#": 3, "eb": 3, "e": 4, "f": 5, "f#": 6, "gb": 6, "g": 7, "g#": 8, "ab": 8,
      "a": 9, "a#": 10, "bb": 10, "b": 11}
MAX_TAB_LINES = 200_000


def parse_tuning(value, strings: int | None = None) -> tuple[int, ...]:
    """A named tuning ("standard", "drop d", "DADGAD") or a list of notes ("E2"...) / MIDI numbers, lowest first."""
    from engine.formats.midi.theory import parse_note

    if value in (None, "", []):
        return DEFAULT_TUNINGS.get(strings or 6, DEFAULT_TUNINGS[6])
    if isinstance(value, str):
        key = value.strip().lower()
        if key in NAMED_TUNINGS:
            return NAMED_TUNINGS[key]
        value = value.replace(",", " ").split()
    if not isinstance(value, list) or not 3 <= len(value) <= 10:
        raise TabError(f"tuning {value!r} not understood (a name such as standard, drop d, DADGAD, or 4-10 notes like "
                       "[\"E2\", \"A2\", \"D3\", \"G3\", \"B3\", \"E4\"], lowest first)")
    try:
        return tuple(parse_note(v) for v in value)
    except ValueError as exc:
        raise TabError(f"tuning: {exc}") from exc


# ---------------------------------------------------------------------------
# ASCII tab reading
# ---------------------------------------------------------------------------

def _label_tuning(labels: list[str], count: int) -> tuple[int, ...]:
    standard = DEFAULT_TUNINGS.get(count, DEFAULT_TUNINGS[6] if count > 6 else DEFAULT_TUNINGS[4])
    if len(standard) != count:
        standard = tuple(DEFAULT_TUNINGS[6][:count])
    pcs = []
    for label in reversed(labels):                     # labels are highest first
        name = re.sub(r"\d", "", label or "").lower()
        if name not in PC:
            return standard
        pcs.append(PC[name])
    tuning = []
    for pc, reference in zip(pcs, standard):
        candidates = [octave * 12 + pc for octave in range(1, 9)]
        tuning.append(min(candidates, key=lambda p: (abs(p - reference), p)))
    return tuple(tuning)


def find_blocks(text: str) -> list[list[tuple[str, str]]]:
    """[(label, body)] for each block of tab lines (the highest string first)."""
    blocks: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    for line in text.replace("\r\n", "\n").split("\n")[:MAX_TAB_LINES]:
        match = TAB_LINE.match(line)
        if match and match.group(3).count("-") >= 3:
            current.append((match.group(1) or "", match.group(3)))
            continue
        if 4 <= len(current) <= 10:
            blocks.append(current)
        current = []
    if 4 <= len(current) <= 10:
        blocks.append(current)
    return blocks


def looks_like_ascii_tab(text: str) -> bool:
    return bool(find_blocks(text[:200_000]))


def read_ascii_tab(text: str, title: str = "", time: tuple[int, int] = (4, 4), tempo: float = 120.0,
                   max_notes: int = 200_000) -> TabFile:
    blocks = find_blocks(text)
    if not blocks:
        raise TabError("no tablature found (blocks of 4-10 lines like e|---0---3---| one per string)")
    counts = {len(block) for block in blocks}
    strings = max(counts, key=lambda c: sum(1 for b in blocks if len(b) == c))
    blocks = [b for b in blocks if len(b) == strings]
    tuning = _label_tuning([label for label, _ in blocks[0]], strings)
    builder = ScoreBuilder("ASCII tab", max_notes)
    part_index = builder.add_part(Part("Bass" if strings in (4, 5) and tuning[0] < 36 else "Guitar",
                                       33 if strings in (4, 5) and tuning[0] < 36 else 25, tuning=tuning))
    builder.score.parts[part_index].instrument = builder.score.parts[part_index].name
    builder.measure(0).tempos.append((Fraction(0), float(tempo)))
    measure_beats = Fraction(time[0] * 4, time[1])
    measure_index = 0
    for block in blocks:
        width = max(len(body) for _, body in block)
        rows = [body.ljust(width, "-") for _, body in block]
        bars = [c for c in range(width) if sum(1 for row in rows if row[c] in "|]") >= max(2, strings // 2)]
        edges = [-1] + bars + [width]
        for left, right in zip(edges, edges[1:]):
            if right - left <= 2:
                continue
            onsets: dict[int, list[tuple[int, int]]] = {}
            for string_number, row in enumerate(rows, 1):
                column = left + 1
                while column < right:
                    if row[column].isdigit():
                        end = column + 1
                        if end < right and row[end].isdigit() and int(row[column:end + 1]) <= MAX_FRET:
                            end += 1
                        onsets.setdefault(column, []).append((string_number, int(row[column:end])))
                        column = end
                    else:
                        column += 1
            if not onsets and all(set(row[left + 1:right]) <= set("-| ") for row in rows):
                if right - left > 4:
                    measure = builder.measure(measure_index)
                    measure.time = time
                    measure_index += 1
                continue
            measure = builder.measure(measure_index)
            measure.time = time
            span = right - left - 1
            lead = 1 if span > 2 and all(row[left + 1] == "-" for row in rows) else 0     # the dash after a bar line
            left += lead
            span -= lead
            merged: dict[Fraction, list[tuple[int, int]]] = {}
            for column in sorted(onsets):
                beat = min(measure_beats - Fraction(1, 4),
                           Fraction(round((column - left - 1) / span * float(measure_beats) * 4), 4))
                merged.setdefault(beat, []).extend(onsets[column])
            starts = sorted(merged)
            for number, beat in enumerate(starts):
                end = starts[number + 1] if number + 1 < len(starts) else measure_beats
                frets = {}
                for string_number, fret in merged[beat]:
                    frets[string_number] = fret
                triples = tuple((tuning[strings - s] + fret, s, fret) for s, fret in sorted(frets.items()))
                note = Note(beat, end - beat, tuple(sorted({p for p, _, _ in triples})), frets=triples)
                builder.note(part_index, measure_index, beat, note)
            builder.reach(measure_index, measure_beats)
            measure_index += 1
    score = builder.finish()
    score.title = title
    return TabFile(score, "ASCII tab", "", {}, [], "")


# ---------------------------------------------------------------------------
# ASCII tab writing
# ---------------------------------------------------------------------------

def write_ascii_tab(score: Score, part_index: int, measures_per_line: int = 4) -> str:
    part = score.parts[part_index]
    strings = len(part.tuning)
    if not strings:
        raise TabError(f"'{part.name}' has no strings (not a fretted part)")
    from engine.formats.musician_files.tabfile import note_name

    names = [note_name(p)[:-1] for p in reversed(part.tuning)]
    width = max(len(n) for n in names)
    out = [f"{score.title}" if score.title else "", f"{part.name}: tuning " + " ".join(note_name(p) for p in part.tuning)
           + (f", capo {part.capo}" if part.capo else ""), ""]
    for first in range(0, len(score.measures), measures_per_line):
        rows = [names[s].ljust(width) + "|" for s in range(strings)]
        for measure in score.measures[first:first + measures_per_line]:
            steps = max(1, int(measure.length * 4))
            cells = [["-"] * steps for _ in range(strings)]
            for note in part.notes:
                if measure.start <= note.start < measure.start + measure.length:
                    column = min(steps - 1, int((note.start - measure.start) * 4))
                    for _, string, fret in note.frets:
                        if 1 <= string <= strings:
                            cells[string - 1][column] = str(fret)
            for s in range(strings):
                rows[s] += "".join(cell + ("" if len(cell) > 1 else "-") for cell in cells[s]) + "|"
        out += rows + [""]
    return "\n".join(line for line in out if line is not None).strip("\n") + "\n"


# ---------------------------------------------------------------------------
# JSON tablature
# ---------------------------------------------------------------------------

def _beats(value, what: str) -> Fraction:
    """Quarter notes of a JSON number or text (rounded to 1/96); TabError for anything else ("1e999", Infinity)."""
    from engine.formats.notation.model import parse_fraction

    result = None if isinstance(value, bool) else parse_fraction(value)
    if result is None:
        raise TabError(f"{what} {value!r} is not a number of quarter notes")
    return result.limit_denominator(96)


def from_json(raw: dict, max_notes: int = 20_000) -> TabFile:
    from engine.formats.midi.theory import resolve_instrument

    if not isinstance(raw, dict) or not isinstance(raw.get("tracks"), list) or not raw["tracks"]:
        raise TabError("the tablature needs \"tracks\": [{\"name\", \"tuning\", \"notes\": [{\"start\", \"duration\", "
                       "\"string\", \"fret\"}]}]")
    time_text = str(raw.get("time_signature") or "4/4")
    match = re.match(r"^\s*(\d+)\s*/\s*(\d+)\s*$", time_text)
    if not match or int(match.group(2)) not in (1, 2, 4, 8, 16) or not 1 <= int(match.group(1)) <= 32:
        raise TabError(f"time_signature {time_text!r} not understood (use e.g. 4/4, 3/4, 6/8)")
    time = (int(match.group(1)), int(match.group(2)))
    try:
        tempo = float(raw.get("tempo") or 120)
    except (TypeError, ValueError) as exc:
        raise TabError("tempo must be a number of beats per minute") from exc
    if not 20 <= tempo <= 400:
        raise TabError("tempo must be between 20 and 400 bpm")
    score = Score(str(raw.get("title") or "")[:200], str(raw.get("composer") or raw.get("artist") or "")[:120], "JSON")
    end = Fraction(0)
    total = 0
    for number, track in enumerate(raw["tracks"][:16], 1):
        if not isinstance(track, dict):
            raise TabError(f"track {number} must be an object")
        tuning = parse_tuning(track.get("tuning"))
        try:
            program, _ = resolve_instrument(track.get("instrument") or ("electric bass" if tuning[0] < 36 else "acoustic guitar"))
        except ValueError as exc:
            raise TabError(f"track {number}: {exc}") from exc
        try:
            capo = int(track.get("capo") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise TabError(f"track {number}: capo must be a number 0-12") from exc
        if not 0 <= capo <= 12:
            raise TabError(f"track {number}: capo must be 0-12")
        from engine.formats.midi.theory import program_name
        part = Part(str(track.get("name") or f"Track {number}")[:80], program, False, instrument=program_name(program),
                    tuning=tuning, capo=capo)
        strings = len(tuning)
        for index, item in enumerate(track.get("notes") or []):
            total += 1
            if total > max_notes:
                raise TabError(f"too many notes (limit {max_notes:,})")
            if not isinstance(item, dict):
                raise TabError(f"track {number} note {index + 1} must be an object")
            start = _beats(item.get("start", 0), "start")
            duration = _beats(item.get("duration", 1), "duration")
            if start < 0 or duration <= 0:
                raise TabError(f"track {number} note {index + 1}: start >= 0 and duration > 0 are needed")
            pairs = item.get("frets") if isinstance(item.get("frets"), list) else [[item.get("string"), item.get("fret")]]
            triples = []
            for pair in pairs:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise TabError(f"track {number} note {index + 1}: frets are [string, fret] pairs")
                try:
                    string, fret = int(pair[0]), int(pair[1])
                except (TypeError, ValueError) as exc:
                    raise TabError(f"track {number} note {index + 1}: string and fret must be numbers") from exc
                if not 1 <= string <= strings or not 0 <= fret <= MAX_FRET:
                    raise TabError(f"track {number} note {index + 1}: string 1-{strings} (1 = the highest) and fret "
                                   f"0-{MAX_FRET} are needed")
                triples.append((tuning[strings - string] + capo + fret, string, fret))
            part.notes.append(Note(start, duration, tuple(sorted({p for p, _, _ in triples})), frets=tuple(triples)))
            end = max(end, start + duration)
        part.notes.sort(key=lambda n: n.start)
        score.parts.append(part)
    if not any(p.notes for p in score.parts):
        raise TabError("the tablature has no notes")
    from engine.formats.notation.convert import measures_for
    from engine.formats.notation.model import NotationError

    try:
        score.measures = measures_for(end, time, None, [(Fraction(0), tempo)])
    except NotationError as exc:              # too many measures (review 2026-10-29)
        raise TabError(str(exc)) from exc
    return TabFile(score, "JSON tablature")


# ---------------------------------------------------------------------------
# Frets for a score without them
# ---------------------------------------------------------------------------

def assign_frets(part: Part, tuning: tuple[int, ...], capo: int = 0, max_fret: int = MAX_FRET) -> int:
    """Gives every note of the part strings and frets; returns how many pitches no string could play."""
    part.tuning, part.capo = tuple(tuning), capo
    strings = len(tuning)
    position = 0
    missing = 0
    for note in sorted(part.notes, key=lambda n: n.start):
        used: set[int] = set()
        triples = []
        for pitch in sorted(note.pitches, reverse=True):
            options = []
            for index, open_pitch in enumerate(tuning):
                string = strings - index
                fret = pitch - open_pitch - capo
                if string not in used and 0 <= fret <= max_fret:
                    options.append((abs(fret - position) + fret * 0.1 + (0 if fret else -0.5), string, fret))
            if not options:
                missing += 1
                continue
            _, string, fret = min(options)
            used.add(string)
            triples.append((pitch, string, fret))
        note.frets = tuple(triples)
        fretted = [f for _, _, f in triples if f > 0]
        if fretted:
            position = round(sum(fretted) / len(fretted))
    return missing
