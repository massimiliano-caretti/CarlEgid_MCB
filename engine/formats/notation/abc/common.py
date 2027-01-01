"""ABC notation's limits, patterns, keys, clefs, lengths and the voice state of the reader."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction

from engine.formats.notation.model import (
    Note, Syllable, key_alterations,
)


MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TUNES = 2000
MAX_SLASHES = 8                             # "C////////": a length of 1/256; more slashes are hostile, not music
FIELD_LINE = re.compile(r"^([A-Za-z+]):(.*)$")
INLINE_FIELD = re.compile(r"\[([A-Za-z]):([^\]]*)\]")
NOTE = re.compile(r"(\^\^|\^|__|_|=)?([A-Ga-g])([',]*)(\d*)(/*)(\d*)")
REST = re.compile(r"([zx])(\d*)(/*)(\d*)")
MULTI_REST = re.compile(r"([ZX])(\d*)")
BAR = re.compile(r"(:*)(\[\||\|\]|\|\||\|)?(:*)")
ENDING = re.compile(r"\[?(\d+(?:\s*[,\-]\s*\d+)*)")
TUPLET = re.compile(r"\((\d)(?::(\d*))?(?::(\d*))?")
MODES = {"": 0, "maj": 0, "major": 0, "ion": 0, "ionian": 0, "m": -3, "min": -3, "minor": -3, "aeo": -3,
         "aeolian": -3, "mix": -1, "mixolydian": -1, "dor": -2, "dorian": -2, "phr": -4, "phrygian": -4, "lyd": 1,
         "lydian": 1, "loc": -5, "locrian": -5}
MAJOR_FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7, "F": -1, "Bb": -2, "Eb": -3,
                "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7, "G#": 8, "D#": 9, "A#": 10, "E#": 11, "B#": 12, "Fb": -8}
MAJOR_NAMES = ("Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#")
MINOR_NAMES = ("Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#", "G#", "D#", "A#")
DECORATION_CHARS = set(".~HLMOPSTuvJR")
CLEF_NAMES = {"treble": "treble", "treble-8": "treble_8", "treble8": "treble_8", "bass": "bass", "bass3": "baritone",
              "alto": "alto", "tenor": "tenor", "perc": "percussion", "alto1": "soprano", "treble+8": "treble^8",
              "bass-8": "bass_8"}
ABC_CLEFS = {"treble_8": "treble-8", "bass": "bass", "alto": "alto", "tenor": "tenor", "percussion": "perc",
             "soprano": "alto1", "baritone": "bass3", "treble^8": "treble+8", "bass_8": "bass-8"}


# ---------------------------------------------------------------------------
# Small parsers
# ---------------------------------------------------------------------------

def _length(number: str, slashes: str, denominator: str) -> Fraction:
    top = int(number) if number else 1
    if not slashes:
        return Fraction(top)
    slashes = slashes[:MAX_SLASHES]
    bottom = int(denominator) if denominator else 2 ** len(slashes)
    if denominator and len(slashes) > 1:
        bottom = int(denominator) * 2 ** (len(slashes) - 1)
    return Fraction(top, max(1, bottom))


def parse_meter(text: str) -> tuple[int, int] | None:
    text = text.strip().split("%")[0].strip()
    if text in ("C", ""):
        return (4, 4) if text == "C" else None
    if text == "C|":
        return 2, 2
    if text.lower() == "none":
        return None
    match = re.match(r"\(?([\d+]+)\)?\s*/\s*(\d+)", text)
    if not match:
        return None
    top = sum(int(x) for x in match.group(1).split("+") if x)
    bottom = int(match.group(2))
    return (top, bottom) if 1 <= top <= 64 and bottom in (1, 2, 4, 8, 16, 32, 64) else None


def parse_unit(text: str) -> Fraction | None:
    match = re.match(r"\s*(\d+)\s*/\s*(\d+)", text)
    if not match or int(match.group(2)) == 0:
        return None
    return Fraction(int(match.group(1)), int(match.group(2)))


def parse_tempo(text: str, unit: Fraction) -> float | None:
    """Quarter notes per minute of a Q: field ("1/4=120", "3/8=40", "\"Allegro\" 1/4=120", deprecated "120");
    None when not understood (a 400-digit tempo overflowed float(), 1/0 divided by zero: review 2026-10-29)."""
    text = re.sub(r'"[^"]*"', " ", text).strip()
    try:
        match = re.search(r"((?:\d+/\d+\s*)+)=\s*(\d+(?:\.\d+)?)", text)
        if match:
            beat = sum((Fraction(part) for part in match.group(1).split()), Fraction(0))
            return float(beat * 4 * Fraction(match.group(2)))
        match = re.match(r"C\s*=\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)$", text)
        if match:
            return float(unit * 4 * Fraction(match.group(1) or match.group(2)))
    except (OverflowError, ZeroDivisionError):
        return None
    return None


def parse_key(text: str) -> tuple[int, bool, dict[str, int]]:
    """(fifths, minor, explicit accidentals {step: alter}) of a K: field."""
    text = text.split("%")[0].strip()
    words = text.split()
    explicit: dict[str, int] = {}
    if not words or words[0].lower() in ("none",) or words[0].startswith(("clef=", "transpose=", "middle=")):
        return 0, False, explicit
    head = words[0]
    if head in ("HP", "Hp"):
        return (0, False, explicit) if head == "HP" else (2, False, {"G": 0})
    match = re.match(r"([A-Ga-g])([#b]?)(.*)", head)
    if not match:
        return 0, False, explicit
    tonic = match.group(1).upper() + match.group(2)
    rest = (match.group(3) or "").lower()
    remaining = words[1:]
    if not rest and remaining and remaining[0].lower()[:3] in {m[:3] for m in MODES if m}:
        rest = remaining.pop(0).lower()
    mode_key = rest[:3] if rest[:3] in MODES else rest
    mode = MODES.get(mode_key, MODES.get(rest, 0))
    minor = mode == -3
    fifths = MAJOR_FIFTHS.get(tonic, 0) + mode
    while fifths > 7:
        fifths -= 12
    while fifths < -7:
        fifths += 12
    for word in remaining:
        found = re.fullmatch(r"(\^\^|\^|__|_|=)([A-Ga-g])", word)
        if found:
            explicit[found.group(2).upper()] = {"^": 1, "^^": 2, "_": -1, "__": -2, "=": 0}[found.group(1)]
    return fifths, minor, explicit


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

@dataclass
class _Voice:
    vid: str
    part: int
    measure: int = 0
    measure_start: Fraction = Fraction(0)
    position: Fraction = Fraction(0)
    accidentals: dict[tuple[str, int], int] = field(default_factory=dict)
    key: dict[str, int] = field(default_factory=lambda: key_alterations(0))
    last: tuple[Note | None, Fraction, Fraction] | None = None        # (note or None for a rest, offset, length)
    broken: Fraction | None = None
    tuplet: tuple[int, Fraction] | None = None                         # (notes left, factor)
    lyric_queue: list[Note] = field(default_factory=list)
    lyric_block: list[Note] = field(default_factory=list)              # the notes the w: lines under the music name
    lyric_verse: int = 0                                               # verse of the last w: line (0 = music since)
    content: bool = False
    voice_number: int = 1
    base_voice: int = 1
    overlay_return: Fraction | None = None
    ending: tuple[int, ...] = ()


def _legacy_syllable(token: str) -> Syllable:
    return Syllable(token[:-1], "begin") if token.endswith("-") and len(token) > 1 else Syllable(token)
