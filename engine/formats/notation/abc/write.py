"""Writing a Score as ABC notation."""

from __future__ import annotations

from fractions import Fraction

from engine.formats.notation.layout import Event, clef_name, measure_events, staff_parts, voices
from engine.formats.notation.lyrics import verse_text
from engine.formats.notation.model import (
    Measure, Part, Score, Syllable, bpm_text, key_alterations,
    notation_of, spell, split_duration,
)

from engine.formats.notation.abc.common import ABC_CLEFS, MAJOR_NAMES, MINOR_NAMES, _legacy_syllable



# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

UNIT = Fraction(1, 2)                       # L:1/8 = half a quarter-note beat


def key_text(key: tuple[int, bool] | None) -> str:
    if key is None:
        return "C"
    fifths, minor = max(-7, min(7, key[0])), key[1]
    return (MINOR_NAMES[fifths + 7] + "m") if minor else MAJOR_NAMES[fifths + 7]


def _length_text(beats: Fraction) -> str:
    value = beats / UNIT
    if value == 1:
        return ""
    if value.denominator == 1:
        return str(value.numerator)
    if value.numerator == 1:
        return "/" if value.denominator == 2 else f"/{value.denominator}"
    return f"{value.numerator}/{value.denominator}"


def _note_text(pitch: int, fifths: int, bar_state: dict[tuple[str, int], int], key: dict[str, int]) -> str:
    step, alter, octave = spell(pitch, fifths)
    current = bar_state.get((step, octave), key.get(step, 0))
    accidental = ""
    if alter != current:
        accidental = {1: "^", 2: "^^", -1: "_", -2: "__", 0: "="}[alter]
        bar_state[(step, octave)] = alter
    if octave >= 5:
        letter = step.lower() + "'" * (octave - 5)
    else:
        letter = step + "," * (4 - octave)
    return accidental + letter


def _one_line(text: str) -> str:
    """A header value on one line: a line break in a title would start a new ABC field."""
    return " ".join(str(text).split())


def write_abc(score: Score, number: int = 1) -> str:
    lines = [f"X:{number}", f"T:{_one_line(score.title) or 'Untitled'}"]
    if score.composer:
        lines.append(f"C:{_one_line(score.composer)}")
    first = score.measures[0] if score.measures else Measure("1")
    lines.append(f"M:{first.time[0]}/{first.time[1]}")
    lines.append("L:1/8")
    if first.tempos and first.tempos[0][0] == 0:
        lines.append(f"Q:1/4={bpm_text(first.tempos[0][1])}")
    # (voice id, the part of that staff, voice number, the score part index); a two-staff part gives two staves
    voice_ids: list[tuple[str, Part, int, int]] = []
    staves: list[tuple[int, list[str]]] = []                 # (score part index, the voice ids of one staff)
    definitions: list[str] = []
    for number_part, whole in enumerate(score.parts, 1):
        for staff_number, part in enumerate(staff_parts(whole), 1):
            base = f"P{number_part}" if staff_number == 1 else f"P{number_part}_lower"
            count = max(1, len(voices(part)))
            ids = []
            for voice_number in range(1, count + 1):
                vid = base if voice_number == 1 else f"{base}v{voice_number}"
                name = whole.name + (" lower" if staff_number == 2 else "")
                if voice_number > 1:
                    name = whole.voice_names.get(voice_number) if staff_number == 1 and \
                        whole.voice_names.get(voice_number) else f"{name} {voice_number}"
                clef = ABC_CLEFS.get(clef_name(part))
                clef_text = f" clef={clef}" if clef else ""
                definitions.append(f'V:{vid} name="{_one_line(name).replace(chr(34), chr(39))}"{clef_text}')
                voice_ids.append((vid, part, voice_number, number_part - 1))
                ids.append(vid)
            staves.append((number_part - 1, ids))
    layout = _score_directive(score, staves)
    if layout:
        lines.append(layout)
    lines += definitions
    lines.append(f"K:{key_text(first.key)}")
    events_by_part: dict[int, list[dict[int, list[Event]]]] = {}
    for vid, part, voice_number, _ in voice_ids:
        events = events_by_part.setdefault(id(part), measure_events(score, part))
        lines.append(f"V:{vid}")
        lines.append("%%MIDI channel 10" if part.drums else f"%%MIDI program {part.program}")
        chords = part.chords if voice_number == 1 else []
        lines += _voice_lines(score, events, voice_number, conductor=vid == voice_ids[0][0], chords=chords)
    return "\n".join(lines) + "\n"


def _score_directive(score: Score, staves: list[tuple[int, list[str]]]) -> str:
    """%%score: the staves in order, a staff's voices in parentheses, the groups in [ ] (bracket) or { } (brace)."""
    groups = [g for g in score.groups if 0 <= g.first <= g.last < len(score.parts) and g.symbol in ("bracket", "brace")]
    if not groups and all(len(ids) == 1 for _, ids in staves):
        return ""
    first_staff = {part: next(i for i, s in enumerate(staves) if s[0] == part) for part, _ in staves}
    last_staff = {part: max(i for i, s in enumerate(staves) if s[0] == part) for part, _ in staves}
    items: list[str] = []
    for number, (_, ids) in enumerate(staves):
        opening = "".join("[" if g.symbol == "bracket" else "{" for g in groups if first_staff.get(g.first) == number)
        closing = "".join("]" if g.symbol == "bracket" else "}" for g in reversed(groups)
                          if last_staff.get(g.last) == number)
        staff = ids[0] if len(ids) == 1 else "(" + " ".join(ids) + ")"
        items.append(opening + staff + closing)
    return "%%score " + " ".join(items)


def _voice_lines(score: Score, events: list[dict[int, list[Event]]], voice_number: int, conductor: bool,
                 chords=()) -> list[str]:
    out: list[str] = []
    line = ""
    syllables: list[tuple[Syllable | None, ...]] = []           # per note of the line: the syllable of each verse
    previous: Measure | None = None
    fifths = score.measures[0].key[0] if score.measures and score.measures[0].key else 0
    pending_chords = sorted(chords, key=lambda c: c.start)
    for index, measure in enumerate(score.measures):
        chunk = []
        if index == 0 and measure.repeat_start:
            chunk.append("|:")
        if measure.endings and (previous is None or previous.endings != measure.endings):
            chunk.append("[" + ",".join(str(n) for n in measure.endings) + " ")
        if previous is not None:
            if measure.time != previous.time:
                chunk.append(f"[M:{measure.time[0]}/{measure.time[1]}]")
            if (measure.key or (0, False)) != (previous.key or (0, False)):
                chunk.append(f"[K:{key_text(measure.key)}]")
                fifths = (measure.key or (0, False))[0]
        key = key_alterations(fifths)
        tempos = list(measure.tempos) if conductor else []
        if previous is None:
            tempos = [t for t in tempos if t[0] != 0]          # the first one is the header's Q:
        bar_state: dict[tuple[str, int], int] = {}
        voice_events = events[index].get(voice_number)
        if voice_events is None:
            voice_events = [Event(Fraction(0), measure.length, (), whole_measure=True)]
        pieces: list[tuple[Event, Fraction, bool, bool, tuple[int, int] | None]] = []
        for event in voice_events:
            parts = split_duration(event.duration)
            for number, piece in enumerate(parts):
                shape = notation_of(piece)
                pieces.append((event, piece, number == 0, number == len(parts) - 1, shape[2] if shape else None))
        position = Fraction(0)
        run_left = 0
        last_measure = index == len(score.measures) - 1
        for k, (event, piece, first, last, ratio) in enumerate(pieces):
            while tempos and tempos[0][0] <= position:
                chunk.append(f"[Q:1/4={bpm_text(tempos.pop(0)[1])}]")
            while pending_chords and (pending_chords[0].start < measure.start + position + piece
                                      or (last_measure and k == len(pieces) - 1)):
                text = _one_line(pending_chords.pop(0).text).replace('"', "'")
                chunk.append(f'"{text}"')
            if ratio and run_left == 0:
                # one tuplet mark (p:q:r for the whole run of notes and rests sharing the ratio
                run_left = 1
                while k + run_left < len(pieces) and pieces[k + run_left][4] == ratio:
                    run_left += 1
                chunk.append(f"({ratio[0]}:{ratio[1]}:{run_left}")
            run_left = max(0, run_left - 1)
            written = piece * Fraction(ratio[0], ratio[1]) if ratio else piece
            if not event.pitches:
                chunk.append("z" + _length_text(written))
            else:
                names = [_note_text(p, fifths, bar_state, key) for p in event.pitches]
                text = names[0] if len(names) == 1 else "[" + "".join(names) + "]"
                tie = (not last) or bool(event.tie_start)
                chunk.append(text + _length_text(written) + ("-" if tie else ""))
                verses = event.verses or ((_legacy_syllable(event.lyric),) if event.lyric else ())
                syllables.append(verses if first else ())
            position += piece
        next_measure = score.measures[index + 1] if index + 1 < len(score.measures) else None
        if next_measure is None:
            chunk.append(" :|" if measure.repeat_end else " |]")
        elif measure.repeat_end and next_measure.repeat_start:
            chunk.append(" :|:")
        elif measure.repeat_end:
            chunk.append(" :|")
        elif next_measure.repeat_start:
            chunk.append(" |:")
        elif measure.endings and next_measure.endings != measure.endings and not next_measure.endings:
            chunk.append(" ||")
        else:
            chunk.append(" |")
        line += " ".join(c for c in chunk if c) + " "
        previous = measure
        if (index + 1) % 4 == 0 or next_measure is None:
            out.append(line.rstrip())
            count = max((len(v) for v in syllables), default=0)
            last_used = max((n for n in range(count) if any(len(v) > n and v[n] for v in syllables)), default=-1)
            for verse in range(last_used + 1):
                out.append("w: " + verse_text([v[verse] if len(v) > verse else None for v in syllables]))
            line, syllables = "", []
    return out
