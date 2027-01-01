"""
Music theory computed, never recalled: scales, chords, intervals, diatonic chords, the key of a chord list, the
Camelot wheel, notes on a fretted neck, instrument ranges and the transposition that fits a melody into a voice.

Pitch names follow scientific pitch notation (C4 = middle C = MIDI 60). Seven-note scales are spelled with one letter
per degree (F major has Bb, not A#); other scales use the key's accidentals. Chord symbols and keys reuse
engine/formats/musician_files/chords.py (parsing, transposition, spelling with the fewest accidentals) and engine/formats/midi/theory.py
(note names, key signatures, Krumhansl-Kessler key profiles).
"""

from __future__ import annotations

from engine.formats.midi.theory import LETTER_SEMITONES, estimate_key, note_name, parse_key, parse_note
from engine.domains.arts.music import MusicError
from engine.formats.musician_files import chords as chordlib

SCALES = {
    "major": (0, 2, 4, 5, 7, 9, 11), "ionian": (0, 2, 4, 5, 7, 9, 11),
    "natural minor": (0, 2, 3, 5, 7, 8, 10), "minor": (0, 2, 3, 5, 7, 8, 10), "aeolian": (0, 2, 3, 5, 7, 8, 10),
    "harmonic minor": (0, 2, 3, 5, 7, 8, 11), "melodic minor": (0, 2, 3, 5, 7, 9, 11),
    "dorian": (0, 2, 3, 5, 7, 9, 10), "phrygian": (0, 1, 3, 5, 7, 8, 10), "lydian": (0, 2, 4, 6, 7, 9, 11),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10), "locrian": (0, 1, 3, 5, 6, 8, 10),
    "major pentatonic": (0, 2, 4, 7, 9), "minor pentatonic": (0, 3, 5, 7, 10), "blues": (0, 3, 5, 6, 7, 10),
    "major blues": (0, 2, 3, 4, 7, 9), "whole tone": (0, 2, 4, 6, 8, 10), "chromatic": tuple(range(12)),
    "diminished": (0, 2, 3, 5, 6, 8, 9, 11),
}
SCALE_ALIASES = {"maggiore": "major", "minore": "natural minor", "minore naturale": "natural minor",
                 "minore armonica": "harmonic minor", "minore melodica": "melodic minor",
                 "pentatonica maggiore": "major pentatonic", "pentatonica minore": "minor pentatonic",
                 "pentatonica": "major pentatonic", "cromatica": "chromatic", "esatonale": "whole tone",
                 "dorica": "dorian", "frigia": "phrygian", "lidia": "lydian", "misolidia": "mixolydian",
                 "locria": "locrian", "ionica": "ionian", "eolia": "aeolian"}
MINOR_SCALES = {"natural minor", "minor", "aeolian", "harmonic minor", "melodic minor", "dorian", "phrygian",
                "locrian", "minor pentatonic", "blues"}
LETTERS = "CDEFGAB"
INTERVAL_NAMES = ("unison", "minor second", "major second", "minor third", "major third", "perfect fourth",
                  "tritone", "perfect fifth", "minor sixth", "major sixth", "minor seventh", "major seventh", "octave")
INTERVAL_SHORT = ("P1", "m2", "M2", "m3", "M3", "P4", "TT", "P5", "m6", "M6", "m7", "M7", "P8")
ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII")
TRIADS = {(4, 7): "", (3, 7): "m", (3, 6): "dim", (4, 8): "aug"}
SEVENTHS = {(4, 7, 11): "maj7", (4, 7, 10): "7", (3, 7, 10): "m7", (3, 6, 10): "m7b5", (3, 6, 9): "dim7",
            (3, 7, 11): "mmaj7", (4, 8, 11): "maj7#5"}

# Sounding ranges (MIDI) of instruments and voices, and the written transposition (written = sounding + semitones)
INSTRUMENTS = {
    "piano": (21, 108, 0), "guitar": (40, 86, 12), "bass guitar": (28, 67, 12), "ukulele": (60, 81, 0),
    "mandolin": (55, 88, 0), "violin": (55, 103, 0), "viola": (48, 91, 0), "cello": (36, 81, 0),
    "double bass": (28, 67, 12), "harp": (24, 103, 0), "flute": (60, 96, 0), "piccolo": (74, 108, -12),
    "recorder": (72, 98, -12), "oboe": (58, 91, 0), "clarinet": (50, 94, 2), "bassoon": (34, 75, 0),
    "alto sax": (49, 80, 9), "tenor sax": (44, 75, 14), "baritone sax": (36, 68, 21), "trumpet": (52, 82, 2),
    "horn": (35, 77, 7), "trombone": (40, 77, 0), "tuba": (26, 65, 0),
    # voices in the bass clef are written at pitch; the tenor in the octave-treble clef (written an octave up)
    "bass voice": (40, 64, 0), "baritone voice": (43, 67, 0), "tenor voice": (48, 72, 12),
    "alto voice": (53, 77, 0), "mezzo-soprano voice": (57, 81, 0), "soprano voice": (60, 84, 0),
}
INSTRUMENT_ALIASES = {"pianoforte": "piano", "chitarra": "guitar", "basso elettrico": "bass guitar",
                      "bass": "bass guitar", "violino": "violin", "violoncello": "cello", "contrabbasso": "double bass",
                      "arpa": "harp", "flauto": "flute", "ottavino": "piccolo", "flauto dolce": "recorder",
                      "oboe": "oboe", "clarinetto": "clarinet", "fagotto": "bassoon", "sax alto": "alto sax",
                      "sax tenore": "tenor sax", "tromba": "trumpet", "corno": "horn", "trombone": "trombone",
                      "basso": "bass voice", "baritono": "baritone voice", "tenore": "tenor voice",
                      "contralto": "alto voice", "alto": "alto voice", "mezzosoprano": "mezzo-soprano voice",
                      "mezzo-soprano": "mezzo-soprano voice", "soprano": "soprano voice", "bass voice": "bass voice"}


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #

def key_tonic(text: str) -> tuple[int, bool, int]:
    """(tonic pitch class, minor, sharps) of 'C major', 'Am', 'F# minor', 'Bb'."""
    try:
        sharps, minor = parse_key(text)
    except ValueError as exc:
        raise MusicError(str(exc)) from exc
    return ((7 * sharps) + (9 if minor else 0)) % 12, minor, sharps


def key_label(pc: int, minor: bool) -> str:
    name, _flats = chordlib.key_spelling(pc, minor)
    return f"{name} {'minor' if minor else 'major'}"


def chord_key(text: str) -> str:
    """'A minor' -> 'Am', 'Bb major' -> 'Bb' (the form chords.transpose_key reads)."""
    pc, minor, _ = key_tonic(text)
    name, _flats = chordlib.key_spelling(pc, minor)
    return name + ("m" if minor else "")


def camelot(key: str) -> dict:
    """The Camelot wheel code of a key (DJ harmonic mixing) and the keys that mix well with it."""
    pc, minor, _ = key_tonic(key)
    major_pc = (pc + 3) % 12 if minor else pc
    number = ((major_pc * 7) % 12 + 7) % 12 + 1
    letter = "A" if minor else "B"

    def code_key(n: int, letter_: str) -> str:
        major = ((n - 8) * 7) % 12                       # inverse of the formula above (7 is its own inverse mod 12)
        return key_label((major + 9) % 12, True) if letter_ == "A" else key_label(major, False)

    up, down = number % 12 + 1, (number - 2) % 12 + 1
    other = "B" if minor else "A"
    compatible = [(f"{number}{other}", code_key(number, other)), (f"{up}{letter}", code_key(up, letter)),
                  (f"{down}{letter}", code_key(down, letter))]
    return {"key": key_label(pc, minor), "camelot": f"{number}{letter}",
            "compatible": [{"camelot": code, "key": name} for code, name in compatible],
            "energy_boost": {"camelot": f"{(number + 1) % 12 + 1}{letter}",
                             "key": code_key((number + 1) % 12 + 1, letter)}}


# --------------------------------------------------------------------------- #
# Scales
# --------------------------------------------------------------------------- #

def scale_name(text: str) -> str:
    key = " ".join(str(text or "major").lower().replace("_", " ").split())
    key = SCALE_ALIASES.get(key, key)
    if key not in SCALES:
        raise MusicError(f"unknown scale '{text}' (known: {', '.join(sorted(SCALES))})")
    return key


def _spell_degree(tonic_letter: str, tonic_pc: int, degree: int, semitones: int) -> str:
    letter = LETTERS[(LETTERS.index(tonic_letter) + degree) % 7]
    target = (tonic_pc + semitones) % 12
    shift = (target - LETTER_SEMITONES[letter]) % 12
    shift = shift - 12 if shift > 6 else shift
    return letter + {0: "", 1: "#", 2: "##", -1: "b", -2: "bb"}.get(shift, "?")


def scale_notes(tonic: str, scale: str = "major") -> dict:
    """The notes of a scale on a tonic ('D', 'Bb', 'F#'), spelled, with the semitone steps."""
    name = scale_name(scale)
    chord = chordlib.parse_chord(tonic.strip()[:2] if tonic.strip()[1:2] in ("#", "b") else tonic.strip()[:1])
    if chord is None:
        raise MusicError(f"'{tonic}' is not a note name")
    intervals = SCALES[name]
    if len(intervals) == 7:
        notes = [_spell_degree(chord.root_text[0], chord.root, i, step) for i, step in enumerate(intervals)]
    else:
        minor = name in MINOR_SCALES
        flats = chordlib.key_spelling(chord.root, minor)[1] or "b" in chord.root_text
        notes = [chordlib.pc_name(chord.root + step, flats) for step in intervals]
    steps = [(intervals[(i + 1) % len(intervals)] - intervals[i]) % 12 or 12 for i in range(len(intervals))]
    return {"tonic": chord.root_text, "scale": name, "notes": notes, "semitones_from_tonic": list(intervals),
            "steps": steps}


def diatonic_chords(key: str, sevenths: bool = False) -> dict:
    """The chords built on each degree of a major or minor key (natural minor, plus the harmonic-minor V)."""
    pc, minor, _ = key_tonic(key)
    tonic, _flats = chordlib.key_spelling(pc, minor)
    scale = scale_notes(tonic, "natural minor" if minor else "major")
    intervals = SCALES["natural minor" if minor else "major"]
    rows = []
    for degree in range(7):
        stack = [intervals[(degree + k) % 7] + 12 * ((degree + k) // 7) for k in (0, 2, 4, 6)]
        shape = tuple(s - stack[0] for s in stack[1:])
        quality = SEVENTHS.get(shape, "") if sevenths else TRIADS.get(shape[:2], "?")
        numeral = ROMAN[degree] if shape[0] == 4 else ROMAN[degree].lower()
        if shape[:2] == (3, 6):
            numeral += "°" if not sevenths or quality == "dim7" else "ø"
        rows.append({"degree": degree + 1, "numeral": numeral, "chord": scale["notes"][degree] + quality})
    result = {"key": key_label(pc, minor), "chords": rows}
    if minor:
        dominant = scale["notes"][4]
        result["harmonic_minor_dominant"] = dominant + ("7" if sevenths else "")
    return result


# --------------------------------------------------------------------------- #
# Chords and intervals
# --------------------------------------------------------------------------- #

def chord_notes(symbol: str, octave: int = 4) -> dict:
    chord = chordlib.parse_chord(symbol)
    if chord is None:
        raise MusicError(f"'{symbol}' is not a chord symbol (e.g. C, Am, G7, Fmaj7, Dm7b5, Bb/D)")
    flats = "b" in chord.root_text or chordlib.flat_key(chord.root_text + ("m" if chord.minor else "")) is True
    names = [chordlib.pc_name(chord.root + i, flats) for i in chord.intervals]
    root_midi = parse_note(f"{chord.root_text}{octave}")
    pitches = [root_midi + i for i in chord.intervals]
    result = {"chord": chord.name(), "notes": names, "intervals": [INTERVAL_SHORT[i % 12] if i < 12 else
                                                                   f"{INTERVAL_SHORT[i % 12]}+8va" for i in
                                                                   chord.intervals],
              "pitches": [note_name(p, flats) for p in pitches]}
    if chord.bass is not None:
        result["bass"] = chord.bass_text
    return result


def interval(a: str, b: str) -> dict:
    low, high = parse_note(a), parse_note(b)
    semitones = high - low
    size = abs(semitones)
    octaves, rest = divmod(size, 12)
    name = INTERVAL_NAMES[rest] if not octaves or rest else ("octave" if octaves == 1 else f"{octaves} octaves")
    if octaves and rest:
        name = f"{name} + {octaves} octave{'s' if octaves > 1 else ''}"
    return {"from": note_name(low), "to": note_name(high), "semitones": semitones,
            "direction": "up" if semitones > 0 else "down" if semitones < 0 else "same", "name": name,
            "short": INTERVAL_SHORT[size] if size <= 12 else f"{INTERVAL_SHORT[rest]}+{octaves}oct"}


def key_of_chords(symbols: list[str]) -> dict:
    """The most likely keys of a chord progression: chords that belong to each key, then the KK profile."""
    chords = [c for c in (chordlib.parse_chord(s) for s in symbols) if c is not None]
    if not chords:
        raise MusicError("no chord symbol recognised")
    weights = [0.0] * 12
    for chord in chords:
        for pc in chord.pitch_classes:
            weights[pc] += 1.0
        weights[chord.root] += 1.0
    candidates = []
    for minor in (False, True):
        for pc in range(12):
            tonic, _ = chordlib.key_spelling(pc, minor)
            scale = {(pc + i) % 12 for i in SCALES["natural minor" if minor else "major"]}
            if minor:
                scale.add((pc + 11) % 12)                                # harmonic-minor leading tone
            fit = sum(1 for c in chords if set(c.pitch_classes) <= scale)
            bonus = (0.5 if chords[0].root == pc and chords[0].minor == minor else 0) + \
                    (0.75 if chords[-1].root == pc and chords[-1].minor == minor else 0)
            candidates.append((fit + bonus, key_label(pc, minor), fit))
    candidates.sort(key=lambda item: -item[0])
    profile = estimate_key(weights)
    return {"chords": [c.name() for c in chords],
            "best": [{"key": name, "chords_in_key": fit, "of": len(chords)} for _score, name, fit in candidates[:3]],
            "profile_estimate": {"key": profile[0], "correlation": round(profile[1], 3)} if profile else None}


def transpose_chords(symbols: list[str], semitones: int | None = None, from_key: str = "", to_key: str = "") -> dict:
    if semitones is None:
        if not (from_key and to_key):
            raise MusicError("give semitones, or from_key and to_key")
        semitones = chordlib.interval_between(chord_key(from_key), chord_key(to_key))
    flats = None
    target_key = ""
    if from_key:
        target_key, flats = chordlib.transpose_key(chord_key(from_key), semitones)
    if to_key:
        target_key = chord_key(to_key)
        flats = chordlib.flat_key(target_key)
    return {"semitones": semitones, "key": target_key,
            "chords": [chordlib.transpose_chord(s, semitones, flats) for s in symbols]}


# --------------------------------------------------------------------------- #
# Fretboard and instruments
# --------------------------------------------------------------------------- #

def fretboard(pitch_classes: set[int], instrument: str = "guitar", frets: int = 12,
              tuning: tuple[int, ...] | None = None, flats: bool = False) -> dict:
    strings = tuning or chordlib.TUNINGS.get(instrument)
    if not strings:
        raise MusicError(f"unknown tuning for '{instrument}' (known: {', '.join(chordlib.TUNINGS)})")
    rows = []
    for open_pitch in reversed(strings):                    # highest string first, as tablature shows it
        positions = [fret for fret in range(frets + 1) if (open_pitch + fret) % 12 in pitch_classes]
        rows.append({"string": note_name(open_pitch, flats), "frets": positions})
    return {"instrument": instrument, "strings_high_to_low": rows, "frets_shown": frets}


def instrument(name: str) -> tuple[str, int, int, int]:
    key = " ".join(str(name or "").lower().split())
    key = INSTRUMENT_ALIASES.get(key, key)
    if key not in INSTRUMENTS:
        raise MusicError(f"unknown instrument '{name}' (known: {', '.join(sorted(INSTRUMENTS))})")
    low, high, written = INSTRUMENTS[key]
    return key, low, high, written


def range_check(name: str, pitches: list[int]) -> dict:
    key, low, high, written = instrument(name)
    out = sorted({p for p in pitches if p < low or p > high})
    result = {"instrument": key, "sounding_range": f"{note_name(low)}-{note_name(high)}",
              "written_transposition_semitones": written}
    if pitches:
        result.update({"part_range": f"{note_name(min(pitches))}-{note_name(max(pitches))}",
                       "notes_out_of_range": [note_name(p) for p in out], "fits": not out})
    return result


def fit_transposition(melody_low: int, melody_high: int, voice_low: int, voice_high: int, key: str = "",
                      max_shift: int = 12) -> dict:
    """The transpositions (semitones) that put a melody inside a voice's range, best first."""
    if melody_high < melody_low or voice_high < voice_low:
        raise MusicError("a range must go from low to high")
    voice_centre = (voice_low + voice_high) / 2
    options = []
    for shift in range(-max_shift, max_shift + 1):
        low, high = melody_low + shift, melody_high + shift
        outside = max(0, voice_low - low) + max(0, high - voice_high)
        options.append((outside, abs((low + high) / 2 - voice_centre), abs(shift), shift))
    options.sort()
    def row(outside: int, shift: int) -> dict:
        new_key, flats = chordlib.transpose_key(chord_key(key), shift) if key else ("", False)
        item = {"semitones": shift, "melody_range": f"{note_name(melody_low + shift, bool(flats))}-"
                                                    f"{note_name(melody_high + shift, bool(flats))}",
                "semitones_outside_the_voice": outside}
        if key:
            item["new_key"] = new_key
        return item

    rows = [row(outside, shift) for outside, _distance, _size, shift in options[:3]]
    octaves = [row(outside, shift) for outside, _distance, _size, shift in options
               if shift % 12 == 0 and outside == 0]
    span = melody_high - melody_low
    return {"melody_range": f"{note_name(melody_low)}-{note_name(melody_high)}", "melody_span_semitones": span,
            "voice_range": f"{note_name(voice_low)}-{note_name(voice_high)}",
            "voice_span_semitones": voice_high - voice_low, "best": rows,
            "same_key_options": octaves, "fits_at_all": span <= voice_high - voice_low}
