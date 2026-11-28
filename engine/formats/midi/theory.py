"""
Music theory tables for MIDI: note names, General MIDI programs and percussion, key signatures, chord symbols.

Note names use scientific pitch notation: middle C = C4 = MIDI note 60 (some programs call it C3), A4 = 69 = 440 Hz.
Channel 10 (index 9) is the General MIDI drum channel: its note numbers name drums, not pitches.
"""

from __future__ import annotations

import re

DRUM_CHANNEL = 9                    # channel 10 counted from 1

SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
LETTER_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NOTE_PATTERN = re.compile(r"^\s*([A-Ga-g])\s*(#{1,2}|b{1,2}|♯|♭|x)?\s*(-?\d{1,2})\s*$")

GM_PROGRAMS = (
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano", "Honky-tonk Piano", "Electric Piano 1",
    "Electric Piano 2", "Harpsichord", "Clavinet", "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba",
    "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ", "Percussive Organ", "Rock Organ", "Church Organ",
    "Reed Organ", "Accordion", "Harmonica", "Tango Accordion", "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)",
    "Electric Guitar (jazz)", "Electric Guitar (clean)", "Electric Guitar (muted)", "Overdriven Guitar",
    "Distortion Guitar", "Guitar Harmonics", "Acoustic Bass", "Electric Bass (finger)", "Electric Bass (pick)",
    "Fretless Bass", "Slap Bass 1", "Slap Bass 2", "Synth Bass 1", "Synth Bass 2", "Violin", "Viola", "Cello",
    "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp", "Timpani", "String Ensemble 1",
    "String Ensemble 2", "Synth Strings 1", "Synth Strings 2", "Choir Aahs", "Voice Oohs", "Synth Voice",
    "Orchestra Hit", "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn", "Brass Section", "Synth Brass 1",
    "Synth Brass 2", "Soprano Sax", "Alto Sax", "Tenor Sax", "Baritone Sax", "Oboe", "English Horn", "Bassoon",
    "Clarinet", "Piccolo", "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle", "Ocarina",
    "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)", "Lead 4 (chiff)", "Lead 5 (charang)",
    "Lead 6 (voice)", "Lead 7 (fifths)", "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)",
    "Pad 3 (polysynth)", "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)", "Pad 7 (halo)", "Pad 8 (sweep)",
    "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)", "FX 4 (atmosphere)", "FX 5 (brightness)", "FX 6 (goblins)",
    "FX 7 (echoes)", "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba", "Bagpipe", "Fiddle", "Shanai",
    "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock", "Taiko Drum", "Melodic Tom", "Synth Drum", "Reverse Cymbal",
    "Guitar Fret Noise", "Breath Noise", "Seashore", "Bird Tweet", "Telephone Ring", "Helicopter", "Applause",
    "Gunshot",
)
GM_FAMILIES = ("Piano", "Chromatic Percussion", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass", "Reed",
               "Pipe", "Synth Lead", "Synth Pad", "Synth Effects", "Ethnic", "Percussive", "Sound Effects")

GM_DRUMS = {
    35: "Acoustic Bass Drum", 36: "Bass Drum", 37: "Side Stick", 38: "Snare", 39: "Hand Clap", 40: "Electric Snare",
    41: "Low Floor Tom", 42: "Closed Hi-hat", 43: "High Floor Tom", 44: "Pedal Hi-hat", 45: "Low Tom",
    46: "Open Hi-hat", 47: "Low-Mid Tom", 48: "High-Mid Tom", 49: "Crash Cymbal", 50: "High Tom", 51: "Ride Cymbal",
    52: "Chinese Cymbal", 53: "Ride Bell", 54: "Tambourine", 55: "Splash Cymbal", 56: "Cowbell", 57: "Crash Cymbal 2",
    58: "Vibraslap", 59: "Ride Cymbal 2", 60: "High Bongo", 61: "Low Bongo", 62: "Mute High Conga",
    63: "Open High Conga", 64: "Low Conga", 65: "High Timbale", 66: "Low Timbale", 67: "High Agogo", 68: "Low Agogo",
    69: "Cabasa", 70: "Maracas", 71: "Short Whistle", 72: "Long Whistle", 73: "Short Guiro", 74: "Long Guiro",
    75: "Claves", 76: "High Wood Block", 77: "Low Wood Block", 78: "Mute Cuica", 79: "Open Cuica", 80: "Mute Triangle",
    81: "Open Triangle",
}
# Short drum names a score may use instead of numbers
DRUM_ALIASES = {
    "kick": 36, "bass drum": 36, "bd": 36, "snare": 38, "sd": 38, "rim": 37, "side stick": 37, "rimshot": 37,
    "clap": 39, "hand clap": 39, "hihat": 42, "hi-hat": 42, "hh": 42, "closed hihat": 42, "closed hi-hat": 42,
    "pedal hihat": 44, "pedal hi-hat": 44, "open hihat": 46, "open hi-hat": 46, "oh": 46, "crash": 49, "ride": 51,
    "ride bell": 53, "splash": 55, "china": 52, "tambourine": 54, "cowbell": 56, "tom low": 45, "low tom": 45,
    "tom mid": 47, "mid tom": 47, "tom high": 50, "high tom": 50, "floor tom": 41, "shaker": 70, "maracas": 70,
    "conga": 63, "bongo": 60, "claves": 75, "woodblock": 76, "triangle": 81, "cabasa": 69,
}
# Plain names a score may use for an instrument (looked up before the General MIDI names)
INSTRUMENT_ALIASES = {
    "piano": 0, "grand piano": 0, "acoustic piano": 0, "bright piano": 1, "electric piano": 4, "rhodes": 4,
    "e-piano": 4, "harpsichord": 6, "clavinet": 7, "celesta": 8, "glockenspiel": 9, "music box": 10,
    "vibraphone": 11, "vibes": 11, "marimba": 12, "xylophone": 13, "bells": 14, "tubular bells": 14, "organ": 16,
    "church organ": 19, "accordion": 21, "harmonica": 22, "guitar": 24, "classical guitar": 24, "nylon guitar": 24,
    "acoustic guitar": 25, "steel guitar": 25, "jazz guitar": 26, "electric guitar": 27, "clean guitar": 27,
    "muted guitar": 28, "overdrive guitar": 29, "distortion guitar": 30, "bass": 33, "electric bass": 33,
    "bass guitar": 33, "acoustic bass": 32, "upright bass": 32, "double bass": 32, "fretless bass": 35,
    "slap bass": 36, "synth bass": 38, "violin": 40, "viola": 41, "cello": 42, "contrabass": 43, "strings": 48,
    "string ensemble": 48, "pizzicato": 45, "harp": 46, "timpani": 47, "synth strings": 50, "choir": 52,
    "voice": 53, "trumpet": 56, "trombone": 57, "tuba": 58, "french horn": 60, "horn": 60, "brass": 61,
    "synth brass": 62, "sax": 65, "saxophone": 65, "soprano sax": 64, "alto sax": 65, "tenor sax": 66,
    "baritone sax": 67, "oboe": 68, "english horn": 69, "bassoon": 70, "clarinet": 71, "piccolo": 72, "flute": 73,
    "recorder": 74, "pan flute": 75, "whistle": 78, "ocarina": 79, "lead": 80, "synth lead": 80, "square lead": 80,
    "saw lead": 81, "sawtooth": 81, "pad": 89, "synth pad": 89, "warm pad": 89, "sitar": 104, "banjo": 105,
    "koto": 107, "kalimba": 108, "bagpipe": 109, "fiddle": 110, "steel drums": 114, "taiko": 116,
}
DRUM_WORDS = {"drums", "drum", "drum kit", "drumkit", "kit", "percussion", "batteria", "standard kit"}

# Keys: number of sharps (positive) or flats (negative) of the major and minor key with each tonic
MAJOR_KEYS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7, "F": -1, "Bb": -2, "Eb": -3,
              "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7}
MINOR_KEYS = {"A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7, "D": -1, "G": -2, "C": -3,
              "F": -4, "Bb": -5, "Eb": -6, "Ab": -7}
MAJOR_BY_SHARPS = {v: k for k, v in MAJOR_KEYS.items()}
MINOR_BY_SHARPS = {v: k for k, v in MINOR_KEYS.items()}

# Chord symbols: quality -> semitones above the root
CHORD_QUALITIES = {
    "": (0, 4, 7), "maj": (0, 4, 7), "M": (0, 4, 7), "m": (0, 3, 7), "min": (0, 3, 7), "-": (0, 3, 7),
    "dim": (0, 3, 6), "°": (0, 3, 6), "aug": (0, 4, 8), "+": (0, 4, 8), "sus2": (0, 2, 7), "sus4": (0, 5, 7),
    "sus": (0, 5, 7), "5": (0, 7), "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11),
    "M7": (0, 4, 7, 11), "m7": (0, 3, 7, 10), "min7": (0, 3, 7, 10), "dim7": (0, 3, 6, 9), "m7b5": (0, 3, 6, 10),
    "ø": (0, 3, 6, 10), "9": (0, 4, 7, 10, 14), "maj9": (0, 4, 7, 11, 14), "m9": (0, 3, 7, 10, 14),
    "add9": (0, 4, 7, 14), "7sus4": (0, 5, 7, 10),
}
CHORD_PATTERN = re.compile(r"^\s*([A-Ga-g])(#|b)?(.*?)(?:/([A-Ga-g])(#|b)?)?\s*$")


def note_name(number: int, flats: bool = False) -> str:
    names = FLAT_NAMES if flats else SHARP_NAMES
    return f"{names[number % 12]}{number // 12 - 1}"


def parse_note(value) -> int:
    """A note name (C4, F#3, Bb2, c#5) or a MIDI number 0-127 -> the MIDI number; ValueError otherwise."""
    if isinstance(value, bool):
        raise ValueError(f"{value!r} is not a note")
    if isinstance(value, (int, float)):
        if float(value) != int(value) or not 0 <= int(value) <= 127:
            raise ValueError(f"note number {value} out of range 0-127")
        return int(value)
    text = str(value)
    if text.strip().isdigit():
        return parse_note(int(text.strip()))
    match = NOTE_PATTERN.match(text)
    if not match:
        raise ValueError(f"'{text}' is not a note name (use C4, F#3, Bb2 or a number 0-127)")
    letter, accidental, octave = match.group(1).upper(), match.group(2) or "", int(match.group(3))
    shift = {"#": 1, "##": 2, "x": 2, "♯": 1, "b": -1, "bb": -2, "♭": -1}.get(accidental, 0)
    number = (octave + 1) * 12 + LETTER_SEMITONES[letter] + shift
    if not 0 <= number <= 127:
        raise ValueError(f"note {text} out of the MIDI range (C-1 to G9)")
    return number


def parse_drum(value) -> int:
    """A drum name (kick, snare, hihat...) or a note number -> the General MIDI percussion note."""
    if isinstance(value, str) and not value.strip().isdigit():
        key = value.strip().lower().replace("_", " ")
        if key in DRUM_ALIASES:
            return DRUM_ALIASES[key]
        for number, name in GM_DRUMS.items():
            if name.lower() == key:
                return number
        try:
            return parse_note(value)
        except ValueError:
            raise ValueError(f"'{value}' is not a drum name (use kick, snare, hihat, open hihat, clap, crash, ride, "
                             "tom low/mid/high, rim, tambourine, cowbell, shaker or a note number 35-81)") from None
    return parse_note(value)


def resolve_instrument(value) -> tuple[int, bool]:
    """(program 0-127, is_drums) from a program number or an instrument name; ValueError with examples otherwise."""
    if value is None or value == "":
        return 0, False
    if isinstance(value, bool):
        raise ValueError("instrument must be a name or a program number 0-127")
    if isinstance(value, (int, float)) or str(value).strip().isdigit():
        number = int(float(value))
        if not 0 <= number <= 127:
            raise ValueError(f"program {number} out of range 0-127 (0 = Acoustic Grand Piano)")
        return number, False
    key = re.sub(r"\s+", " ", str(value).strip().lower().replace("_", " "))
    if key in DRUM_WORDS:
        return 0, True
    if key in INSTRUMENT_ALIASES:
        return INSTRUMENT_ALIASES[key], False
    for number, name in enumerate(GM_PROGRAMS):
        if name.lower() == key:
            return number, False
    for number, name in enumerate(GM_PROGRAMS):
        if key in name.lower():
            return number, False
    raise ValueError(f"unknown instrument '{value}' (use a General MIDI name such as piano, electric piano, strings, "
                     "violin, cello, acoustic guitar, electric bass, trumpet, flute, choir, synth lead, pad, drums, "
                     "or a program number 0-127)")


def program_name(program: int) -> str:
    return GM_PROGRAMS[program] if 0 <= program < 128 else f"program {program}"


def family_of(program: int) -> str:
    return GM_FAMILIES[max(0, min(127, program)) // 8]


def drum_name(number: int) -> str:
    return GM_DRUMS.get(number, f"percussion {number}")


def parse_key(text) -> tuple[int, bool]:
    """'C', 'C major', 'A minor', 'Am', 'F#m', 'Bb major', 'Eb' -> (sharps, minor); ValueError otherwise."""
    raw = str(text or "").strip()
    match = re.match(r"^([A-Ga-g])\s*(#|b|♯|♭)?\s*(.*)$", raw)
    if not match:
        raise ValueError(f"'{raw}' is not a key (use e.g. C major, A minor, F#m, Bb)")
    tonic = match.group(1).upper() + {"♯": "#", "♭": "b"}.get(match.group(2) or "", match.group(2) or "")
    rest = match.group(3).strip().lower()
    if rest in ("", "maj", "major", "dur", "maggiore", "majeur", "mayor"):
        table, minor = MAJOR_KEYS, False
    elif rest in ("m", "min", "minor", "moll", "minore", "mineur", "menor"):
        table, minor = MINOR_KEYS, True
    else:
        raise ValueError(f"'{raw}' is not a key (use e.g. C major, A minor, F#m, Bb)")
    if tonic not in table:
        raise ValueError(f"'{raw}' is not a usual key signature (try the enharmonic one, e.g. Db instead of C#)")
    return table[tonic], minor


def key_name(sharps: int, minor: bool) -> str:
    table = MINOR_BY_SHARPS if minor else MAJOR_BY_SHARPS
    return f"{table.get(sharps, '?')} {'minor' if minor else 'major'}"


def parse_chord(symbol: str, octave: int = 4) -> list[int]:
    """'C', 'Am', 'G7', 'Fmaj7', 'Dm7b5', 'C/E' -> MIDI notes, root in the given octave (a slash bass below it)."""
    match = CHORD_PATTERN.match(str(symbol or ""))
    if not match or match.group(3) not in CHORD_QUALITIES:
        raise ValueError(f"'{symbol}' is not a chord symbol (use e.g. C, Am, G7, Fmaj7, Dm7, Bdim, Esus4, C/E)")
    root = parse_note(f"{match.group(1).upper()}{match.group(2) or ''}{octave}")
    notes = [root + interval for interval in CHORD_QUALITIES[match.group(3)]]
    if match.group(4):
        bass = parse_note(f"{match.group(4).upper()}{match.group(5) or ''}{octave}")
        while bass >= root:
            bass -= 12
        notes.insert(0, bass)
    if any(not 0 <= n <= 127 for n in notes):
        raise ValueError(f"chord {symbol} in octave {octave} goes out of the MIDI range")
    return notes


# Krumhansl-Kessler key profiles (major, minor), used to estimate the key of a file without a key signature
KK_MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
KK_MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)


def estimate_key(pitch_class_weights) -> tuple[str, float] | None:
    """(key name, correlation) of the best Krumhansl-Kessler profile for 12 pitch-class weights; None without notes."""
    import numpy as np

    weights = np.asarray(pitch_class_weights, dtype=float)
    if weights.sum() <= 0:
        return None
    best = None
    for minor, profile in ((False, KK_MAJOR), (True, KK_MINOR)):
        for tonic in range(12):
            rotated = np.roll(np.asarray(profile), tonic)
            score = float(np.corrcoef(weights, rotated)[0, 1]) if weights.std() > 0 else 0.0
            if best is None or score > best[1]:
                name = (FLAT_NAMES if tonic in (1, 3, 8, 10) and not minor else SHARP_NAMES)[tonic]
                best = (f"{name} {'minor' if minor else 'major'}", score)
    return best
