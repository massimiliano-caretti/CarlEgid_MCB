"""
LilyPond (.ly) writing: a score as LilyPond source, for lilypond.org (engraving) or Frescobaldi.

The file: \\version, a \\header (title, composer), one music variable per voice (absolute pitches: c' = middle C,
the Dutch note names cis / bes; durations with dots, \\tuplet groups, ties ~, chords < >, rests r, whole-measure rests
R, spacers s for a voice silent in a measure), the key / time / tempo marks, a pickup (\\partial), repeat bar lines and
volta brackets (Score.repeatCommands), one \\lyricmode variable per verse ("Glo" -- "ry", __ after a held syllable,
_ for a note without one, "a"~"e" for an elision; tied notes take no syllable, as LilyPond's own melisma rule says),
and the chord symbols as a \\chordmode line (ChordNames) over the part that has them.

The \\score: the staves in order; a group with a bracket is a ChoirStaff (voices) or a StaffGroup, one with a brace a
PianoStaff (a part with two staves always is); a single-voice staff gets its verses with \\addlyrics, a staff shared
by voices (soprano and alto) puts each voice in its own Voice (\\voiceOne, \\voiceTwo) and its verses in Lyrics
contexts \\lyricsto that voice.
"""

from __future__ import annotations

from fractions import Fraction

from engine.formats.notation.layout import Event, clef_name, event_syllables, measure_events, staff_parts
from engine.formats.notation.lyrics import syllables_of
from engine.formats.notation.model import ELISION, Measure, Part, Score, Syllable, bpm_text, notation_of, spell, split_duration

LILYPOND_VERSION = "2.24.0"
DURATIONS = {"breve": "\\breve", "whole": "1", "half": "2", "quarter": "4", "eighth": "8", "16th": "16", "32nd": "32",
             "64th": "64", "128th": "128"}
CLEFS = {"treble": "treble", "treble_8": "treble_8", "bass": "bass", "alto": "alto", "tenor": "tenor",
         "soprano": "soprano", "baritone": "varbaritone", "treble^8": "treble^8", "bass_8": "bass_8",
         "percussion": "percussion"}
MAJOR_TONICS = ("ces", "ges", "des", "aes", "ees", "bes", "f", "c", "g", "d", "a", "e", "b", "fis", "cis")
MINOR_TONICS = ("aes", "ees", "bes", "f", "c", "g", "d", "a", "e", "b", "fis", "cis", "gis", "dis", "ais")
VOICE_COMMANDS = ("\\voiceOne", "\\voiceTwo", "\\voiceThree", "\\voiceFour")
# chord-symbol suffixes -> \chordmode modifiers
CHORD_MODIFIERS = {"": "", "m": "m", "min": "m", "mi": "m", "-": "m", "7": "7", "maj7": "maj7", "M7": "maj7",
                   "ma7": "maj7", "Δ": "maj7", "Δ7": "maj7", "m7": "m7", "min7": "m7", "mi7": "m7", "-7": "m7",
                   "dim": "dim", "o": "dim", "°": "dim", "dim7": "dim7", "o7": "dim7", "°7": "dim7", "aug": "aug",
                   "+": "aug", "aug7": "aug7", "+7": "aug7", "7#5": "aug7", "m7b5": "m7.5-", "ø": "m7.5-",
                   "ø7": "m7.5-", "m7-5": "m7.5-", "6": "6", "m6": "m6", "9": "9", "m9": "m9", "maj9": "maj9",
                   "11": "11", "m11": "m11", "13": "13", "m13": "m13", "sus": "sus4", "sus4": "sus4", "sus2": "sus2",
                   "7sus4": "sus4.7", "7sus": "sus4.7", "add9": "5.9", "add2": "5.9", "2": "5.9", "5": "5",
                   "6/9": "6.9", "69": "6.9", "7b9": "9-", "7#9": "9+", "m(maj7)": "m7+", "mmaj7": "m7+",
                   "mM7": "m7+"}
ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI")


def _string(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def note_name(pitch: int, fifths: int = 0) -> str:
    """The absolute LilyPond name of a MIDI pitch: c' = middle C, cis'' , bes, ..."""
    step, alter, octave = spell(pitch, fifths)
    name = step.lower() + {1: "is", 2: "isis", -1: "es", -2: "eses"}.get(alter, "")
    name = {"ees": "es", "aes": "as", "eeses": "eses", "aeses": "asas"}.get(name, name)
    marks = octave - 3
    return name + ("'" * marks if marks > 0 else "," * -marks)


def _tonic(fifths: int, minor: bool) -> str:
    name = (MINOR_TONICS if minor else MAJOR_TONICS)[max(-7, min(7, fifths)) + 7]
    return {"ees": "es", "aes": "as"}.get(name, name)


def duration_text(beats: Fraction) -> str:
    """A LilyPond duration for any length: 4, 8., or 1*5/4 (a multiplied whole note)."""
    shape = notation_of(beats)
    if shape and shape[2] is None:
        return DURATIONS[shape[0]] + "." * shape[1]
    whole = beats / 4
    return f"1*{whole.numerator}/{whole.denominator}" if whole.denominator != 1 else f"1*{whole.numerator}"


def _id(text: str) -> str:
    """A LilyPond variable name from a number (letters only)."""
    letters = ""
    number = int(text)
    while True:
        number, rest = divmod(number, 26)
        letters = chr(ord("A") + rest) + letters
        if number == 0:
            break
        number -= 1
    return letters


def _voice_music(score: Score, part: Part, events: list[dict[int, list[Event]]], voice: int, conductor: bool,
                 first_voice: bool) -> tuple[str, list[list[Syllable | None]]]:
    """The music of one voice of a staff, and its syllables note by note for each verse (tied notes left out)."""
    items: list[str] = []
    syllables: list[tuple[Syllable | None, ...]] = []
    fifths = (score.measures[0].key or (0, False))[0] if score.measures else 0
    previous: Measure | None = None
    length_set = None
    for index, measure in enumerate(score.measures):
        bar: list[str] = []
        if previous is None or (previous.key or (0, False)) != (measure.key or (0, False)):
            key = measure.key or (0, False)
            fifths = key[0]
            if previous is not None or measure.key is not None:
                mode = "\\minor" if key[1] else "\\major"
                bar.append(f"\\key {_tonic(*key)} {mode}")
        if previous is None or previous.time != measure.time:
            bar.append(f"\\time {measure.time[0]}/{measure.time[1]}")
        if conductor:
            if index == 0 and measure.length < measure.nominal:
                bar.append(f"\\partial {duration_text(measure.length)}")
            elif index > 0 and measure.length != measure.nominal and length_set != measure.length:
                whole = measure.length / 4
                bar.append(f"\\set Timing.measureLength = #(ly:make-moment {whole.numerator}/{whole.denominator})")
                length_set = measure.length
            elif index > 0 and length_set is not None and measure.length == measure.nominal:
                whole = measure.nominal / 4
                bar.append(f"\\set Timing.measureLength = #(ly:make-moment {whole.numerator}/{whole.denominator})")
                length_set = None
            if measure.repeat_start and index > 0:
                bar.append('\\bar ".|:"')
            if measure.endings and (previous is None or previous.endings != measure.endings):
                label = ", ".join(str(n) for n in measure.endings) + "."
                bar.append(f"\\set Score.repeatCommands = #'((volta {_string(label)}))")
            for offset, bpm in measure.tempos:
                if offset == 0:
                    bar.append(f"\\tempo 4 = {bpm_text(round(bpm))}")
        voice_events = events[index].get(voice)
        if voice_events is None:
            spacer = "R" if first_voice else "s"
            bar.append(f"{spacer}{duration_text(measure.length)}")
        else:
            bar += _events(voice_events, fifths, syllables)
        next_measure = score.measures[index + 1] if index + 1 < len(score.measures) else None
        if conductor:
            if measure.endings and (next_measure is None or next_measure.endings != measure.endings):
                bar.append("\\set Score.repeatCommands = #'((volta #f))")
            if measure.repeat_end:
                bar.append('\\bar ":|.:"' if next_measure is not None and next_measure.repeat_start else '\\bar ":|."')
            elif next_measure is None:
                bar.append('\\bar "|."')
        items.append(" ".join(bar) + " |")
        previous = measure
    count = max((len(v) for v in syllables), default=0)
    verses = [[(v[n] if len(v) > n else None) for v in syllables] for n in range(count)]
    return "\n    ".join(items), verses


def _events(events: list[Event], fifths: int, syllables: list) -> list[str]:
    pieces: list[tuple[Event, Fraction, bool, bool, tuple[int, int] | None]] = []
    for event in events:
        parts = [event.duration] if event.whole_measure else split_duration(event.duration)
        for number, piece in enumerate(parts):
            shape = None if event.whole_measure else notation_of(piece)
            pieces.append((event, piece, number == 0, number == len(parts) - 1, shape[2] if shape else None))
    out: list[str] = []
    run_left = 0
    for k, (event, piece, first, last, ratio) in enumerate(pieces):
        if ratio and run_left == 0:
            run_left = 1
            while k + run_left < len(pieces) and pieces[k + run_left][4] == ratio:
                run_left += 1
            out.append(f"\\tuplet {ratio[0]}/{ratio[1]} {{")
        written = piece * Fraction(ratio[0], ratio[1]) if ratio else piece
        if event.whole_measure:
            text = f"R{duration_text(piece)}"
        elif not event.pitches:
            text = "r" + duration_text(written)
        else:
            names = [note_name(p, fifths) for p in event.pitches]
            head = names[0] if len(names) == 1 else "<" + " ".join(names) + ">"
            tie = (not last) or bool(event.tie_start)
            text = head + duration_text(written) + (" ~" if tie else "")
            tied_from = first and event.tie_stop and set(event.tie_stop) >= set(event.pitches)
            if first and not tied_from:
                syllables.append(event_syllables(event))
        out.append(text)
        if ratio:
            run_left -= 1
            if run_left == 0:
                out.append("}")
    return out


def _lyric_text(verse: list[Syllable | None]) -> str:
    out: list[str] = []
    for syllable in verse:
        if syllable is None:
            out.append("_")
            continue
        word = "~".join(_string(piece) for piece in syllable.text.split(ELISION))
        if syllable.hyphen_after:
            word += " --"
        if syllable.extend:
            word += " __"
        out.append(word)
    return " ".join(out)


def _chord_mode(part: Part, score: Score) -> str:
    """The chord symbols of a part as \\chordmode: spacers before the first, each chord until the next one."""
    from engine.formats.musician_files.chords import parse_chord

    end = score.end
    pickup = score.measures[0].length < score.measures[0].nominal if score.measures else False
    items: list[str] = []
    if pickup:
        items.append(f"\\partial {duration_text(score.measures[0].length)}")
    position = Fraction(0)
    symbols = sorted(part.chords, key=lambda c: c.start)
    for number, symbol in enumerate(symbols):
        start = min(symbol.start, end)
        until = symbols[number + 1].start if number + 1 < len(symbols) else end
        if start > position:
            items.append(f"s{duration_text(start - position)}")
        length = max(Fraction(0), min(until, end) - start)
        if length <= 0:
            continue
        chord = parse_chord(symbol.text)
        if chord is None:
            items.append(f"r{duration_text(length)}")
        else:
            root = note_name(60 + chord.root, -1 if "b" in chord.root_text else 1).rstrip("',")
            modifier = CHORD_MODIFIERS.get(chord.suffix)
            if modifier is None:
                modifier = "m" if chord.minor else ""
            bass = ""
            if chord.bass is not None:
                bass = "/" + note_name(60 + chord.bass, -1 if "b" in chord.bass_text else 1).rstrip("',")
            items.append(f"{root}{duration_text(length)}{':' + modifier if modifier else ''}{bass}")
        position = start + length
    return " ".join(items)


def write_lilypond(score: Score) -> str:
    """The score as a LilyPond source file."""
    lines = [f'\\version "{LILYPOND_VERSION}"', ""]
    header = []
    if score.title:
        header.append(f"  title = {_string(score.title)}")
    if score.composer:
        header.append(f"  composer = {_string(score.composer)}")
    header.append("  tagline = ##f")
    lines += ["\\header {", *header, "}", ""]
    staves: dict[int, list[str]] = {}                     # part index -> the staff expressions of that part
    definitions: list[str] = []
    conductor_done = False
    for part_number, whole in enumerate(score.parts):
        staff_list = staff_parts(whole)
        expressions = []
        for staff_number, part in enumerate(staff_list, 1):
            events = measure_events(score, part)
            voice_numbers = sorted({v for measure in events for v in measure}) or [1]
            name = _id(str(part_number)) + ("Lower" if staff_number == 2 else "")
            voice_parts = []
            for position, voice in enumerate(voice_numbers):
                music, verses = _voice_music(score, part, events, voice, conductor=not conductor_done,
                                             first_voice=position == 0)
                conductor_done = True
                variable = f"music{name}{ROMAN[min(voice, len(ROMAN)) - 1]}"
                definitions.append(f"{variable} = {{\n    {music}\n}}")
                lyric_variables = []
                for verse_number, verse in enumerate(verses, 1):
                    if not any(verse):
                        continue
                    lyric_variable = f"lyrics{name}{ROMAN[min(voice, len(ROMAN)) - 1]}Verse{ROMAN[verse_number - 1]}"
                    stanza = f'\\set stanza = "{verse_number}." ' if len(verses) > 1 else ""
                    text = _lyric_text(verse)
                    definitions.append(f"{lyric_variable} = \\lyricmode {{\n  {stanza}{text}\n}}")
                    lyric_variables.append((lyric_variable, text))
                voice_parts.append((voice, variable, lyric_variables))
            clef = CLEFS.get(clef_name(part), "treble")
            label = whole.name if len(staff_list) == 1 or staff_number == 1 else ""
            with_block = f' \\with {{ instrumentName = {_string(label)} }}' if label else ""
            if part.chords:
                chords_variable = f"chords{name}"
                definitions.append(f"{chords_variable} = \\chordmode {{\n  {_chord_mode(part, score)}\n}}")
                expressions.append(f"\\new ChordNames \\{chords_variable}")
            if len(voice_parts) == 1:
                voice, variable, lyric_variables = voice_parts[0]
                expression = (f"\\new Staff{with_block} {{ \\clef {_string(clef)} \\{variable} }}"
                              + "".join(f" \\addlyrics {{ \\{v} }}" for v, _ in lyric_variables))
                expressions.append(expression)
            else:
                inner = []
                lyric_lines = []
                sung: set[str] = set()
                for position, (voice, variable, lyric_variables) in enumerate(voice_parts):
                    voice_id = f"{name}{voice}"
                    command = VOICE_COMMANDS[min(position, 3)]
                    inner.append(f'\\new Voice = "{voice_id}" {{ {command} \\{variable} }}')
                    # the same words in two voices of one staff (a homophonic hymn) are printed once
                    lyric_lines += [f'\\new Lyrics \\lyricsto "{voice_id}" {{ \\{v} }}' for v, text in lyric_variables
                                    if text.replace('\\set stanza', '') not in sung]
                    sung.update(text for _, text in lyric_variables)
                expressions.append(f"\\new Staff{with_block} << \\clef {_string(clef)} " + " ".join(inner) + " >>")
                expressions += lyric_lines
        if len(staff_list) == 2:
            name_block = f" \\with {{ instrumentName = {_string(whole.name)} }}"
            body = [e.replace(f" \\with {{ instrumentName = {_string(whole.name)} }}", "", 1) for e in expressions]
            expressions = [f"\\new PianoStaff{name_block} <<\n      " + "\n      ".join(body) + "\n    >>"]
        staves[part_number] = expressions
    lines += definitions
    lines += ["", "\\score {", "  <<"]
    index = 0
    groups = sorted((g for g in score.groups if 0 <= g.first <= g.last < len(score.parts)),
                    key=lambda g: (g.first, -g.last))
    while index < len(score.parts):
        group = next((g for g in groups if g.first == index), None)
        if group is None or (group.first == group.last and score.parts[index].staves >= 2):
            lines += [f"    {e}" for e in staves[index]]
            index += 1
            continue
        members = range(group.first, group.last + 1)
        vocal = any(syllables_of(n) for i in members for n in score.parts[i].notes) or group.name.lower() in ("choir",)
        kind = ("ChoirStaff" if vocal else "StaffGroup") if group.symbol != "brace" else "GrandStaff"
        label = f" \\with {{ instrumentName = {_string(group.name)} }}" if group.name and kind != "ChoirStaff" else ""
        lines.append(f"    \\new {kind}{label} <<")
        for member in members:
            lines += [f"      {e}" for e in staves[member]]
        lines.append("    >>")
        index = group.last + 1
    lines += ["  >>", "  \\layout { }", "}", ""]
    return "\n".join(lines)
