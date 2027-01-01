"""
Chord symbols for chord sheets and tablatures: parsing, transposition, the pitch classes of a chord and its
fingering on a fretted instrument (the shape a chord diagram draws).

Parsing: a root (A-G with # / b, also the Unicode sharp and flat), a quality suffix (m, 7, maj7, m7b5, sus4, add9,
6/9, dim7...) and an optional slash bass (C/E). Anything else (N.C., %, a lyric word in brackets) is not a chord:
transposition leaves it as it is.

Transposition moves the root and the bass by semitones and keeps the suffix text. The spelling of the new root
follows the target key when one is known (flats in F, Bb, Eb... and in their relative minors), otherwise the usual
names of the guitar repertoire (C# F# but Eb Ab Bb).

Fingerings: the shapes everybody learns for the open chords of guitar (standard tuning) and ukulele (GCEA) come from
small tables; any other chord (or tuning) is searched: every 4-fret window up the neck, each string muted, open or
fretted on a chord tone; a candidate must contain the chord's essential tones (root, third, seventh / sixth and
the highest extension; the fifth may be left out), have the right lowest note on a non re-entrant tuning (the root,
or the slash bass), and need at most four fingers (a barre counts once). The best one is low on the neck, uses
many strings, few mutes inside the chord and a small stretch.
"""

from __future__ import annotations

import functools
import itertools
import re
from dataclasses import dataclass

from engine.formats.midi.theory import CHORD_QUALITIES

SHARP_ROOTS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_ROOTS = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
# The usual names when no key decides: C# and F# are sharps, Eb Ab Bb flats
COMMON_ROOTS = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
COMMON_MINOR_ROOTS = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B")     # G#m rather than Abm
LETTERS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
ACCIDENTALS = {"": 0, "#": 1, "b": -1, "♯": 1, "♭": -1, "##": 2, "bb": -2}

CHORD_RE = re.compile(r"^([A-G])(##|bb|#|b|♯|♭)?([^/\s]*?)(?:/([A-G])(#|b|♯|♭)?)?$")

# Qualities beyond engine/formats/midi/theory's table (semitones above the root)
EXTRA_QUALITIES = {
    "mmaj7": (0, 3, 7, 11), "mM7": (0, 3, 7, 11), "m(maj7)": (0, 3, 7, 11), "minmaj7": (0, 3, 7, 11),
    "aug7": (0, 4, 8, 10), "7#5": (0, 4, 8, 10), "7+5": (0, 4, 8, 10), "+7": (0, 4, 8, 10), "7b5": (0, 4, 6, 10),
    "7-5": (0, 4, 6, 10), "7sus2": (0, 2, 7, 10), "7sus": (0, 5, 7, 10), "sus24": (0, 2, 5, 7),
    "add2": (0, 2, 4, 7), "2": (0, 2, 4, 7), "madd9": (0, 3, 7, 14), "madd2": (0, 2, 3, 7), "add4": (0, 4, 5, 7),
    "add11": (0, 4, 7, 17), "6/9": (0, 4, 7, 9, 14), "69": (0, 4, 7, 9, 14), "m6/9": (0, 3, 7, 9, 14),
    "m69": (0, 3, 7, 9, 14), "11": (0, 7, 10, 14, 17), "m11": (0, 3, 7, 10, 14, 17), "13": (0, 4, 7, 10, 14, 21),
    "m13": (0, 3, 7, 10, 14, 21), "maj13": (0, 4, 7, 11, 14, 21), "7b9": (0, 4, 7, 10, 13), "7#9": (0, 4, 7, 10, 15),
    "7#11": (0, 4, 7, 10, 18), "maj7#11": (0, 4, 7, 11, 18), "9sus4": (0, 5, 7, 10, 14), "dim9": (0, 3, 6, 9, 14),
    "m7-5": (0, 3, 6, 10), "mi": (0, 3, 7), "mi7": (0, 3, 7, 10), "ma7": (0, 4, 7, 11), "Maj7": (0, 4, 7, 11),
    "Δ": (0, 4, 7, 11), "Δ7": (0, 4, 7, 11), "°7": (0, 3, 6, 9), "o": (0, 3, 6), "o7": (0, 3, 6, 9), "ø7": (0, 3, 6, 10),
    "maj9": (0, 4, 7, 11, 14), "M9": (0, 4, 7, 11, 14), "7(b9)": (0, 4, 7, 10, 13), "7(#9)": (0, 4, 7, 10, 15),
    "sus2sus4": (0, 2, 5, 7), "dim(maj7)": (0, 3, 6, 11), "aug(maj7)": (0, 4, 8, 11), "maj7#5": (0, 4, 8, 11),
}
QUALITIES = {**CHORD_QUALITIES, **EXTRA_QUALITIES}

TUNINGS = {
    "guitar": (40, 45, 50, 55, 59, 64),            # E2 A2 D3 G3 B3 E4
    "ukulele": (67, 60, 64, 69),                   # G4 C4 E4 A4 (re-entrant)
    "baritone ukulele": (50, 55, 59, 64),          # D3 G3 B3 E4
    "bass": (28, 33, 38, 43),                      # E1 A1 D2 G2
    "mandolin": (55, 62, 69, 76),                  # G3 D4 A4 E5
    "banjo": (62, 55, 59, 62, 50),                 # open G, 5th string first (re-entrant)
}

# The open shapes of the method books (frets from the lowest string; -1 = muted)
GUITAR_SHAPES = {
    "C": (-1, 3, 2, 0, 1, 0), "C7": (-1, 3, 2, 3, 1, 0), "Cmaj7": (-1, 3, 2, 0, 0, 0), "Cadd9": (-1, 3, 2, 0, 3, 0),
    "D": (-1, -1, 0, 2, 3, 2), "Dm": (-1, -1, 0, 2, 3, 1), "D7": (-1, -1, 0, 2, 1, 2), "Dm7": (-1, -1, 0, 2, 1, 1),
    "Dmaj7": (-1, -1, 0, 2, 2, 2), "Dsus2": (-1, -1, 0, 2, 3, 0), "Dsus4": (-1, -1, 0, 2, 3, 3),
    "E": (0, 2, 2, 1, 0, 0), "Em": (0, 2, 2, 0, 0, 0), "E7": (0, 2, 0, 1, 0, 0), "Em7": (0, 2, 2, 0, 3, 0),
    "Esus4": (0, 2, 2, 2, 0, 0), "Emaj7": (0, 2, 1, 1, 0, 0),
    "F": (1, 3, 3, 2, 1, 1), "Fm": (1, 3, 3, 1, 1, 1), "Fmaj7": (-1, -1, 3, 2, 1, 0), "F7": (1, 3, 1, 2, 1, 1),
    "G": (3, 2, 0, 0, 0, 3), "G7": (3, 2, 0, 0, 0, 1), "Gmaj7": (3, 2, 0, 0, 0, 2), "Gm": (3, 5, 5, 3, 3, 3),
    "A": (-1, 0, 2, 2, 2, 0), "Am": (-1, 0, 2, 2, 1, 0), "A7": (-1, 0, 2, 0, 2, 0), "Am7": (-1, 0, 2, 0, 1, 0),
    "Amaj7": (-1, 0, 2, 1, 2, 0), "Asus2": (-1, 0, 2, 2, 0, 0), "Asus4": (-1, 0, 2, 2, 3, 0),
    "B": (-1, 2, 4, 4, 4, 2), "Bm": (-1, 2, 4, 4, 3, 2), "B7": (-1, 2, 1, 2, 0, 2), "Bm7": (-1, 2, 0, 2, 0, 2),
    "Bb": (-1, 1, 3, 3, 3, 1), "Cm": (-1, 3, 5, 5, 4, 3), "F#m": (2, 4, 4, 2, 2, 2), "C#m": (-1, 4, 6, 6, 5, 4),
}
UKULELE_SHAPES = {
    "C": (0, 0, 0, 3), "C7": (0, 0, 0, 1), "Cmaj7": (0, 0, 0, 2), "Cm": (0, 3, 3, 3), "D": (2, 2, 2, 0),
    "Dm": (2, 2, 1, 0), "D7": (2, 2, 2, 3), "Dm7": (2, 2, 1, 3), "E": (4, 4, 4, 2), "Em": (0, 4, 3, 2),
    "E7": (1, 2, 0, 2), "Em7": (0, 2, 0, 2), "F": (2, 0, 1, 0), "Fm": (1, 0, 1, 3), "Fmaj7": (2, 4, 1, 3),
    "G": (0, 2, 3, 2), "G7": (0, 2, 1, 2), "Gm": (0, 2, 3, 1), "A": (2, 1, 0, 0), "Am": (2, 0, 0, 0),
    "A7": (0, 1, 0, 0), "Am7": (0, 0, 0, 0), "Bb": (3, 2, 1, 1), "B": (4, 3, 2, 2), "Bm": (4, 2, 2, 2),
    "B7": (2, 3, 2, 2),
}
SHAPE_TABLES = {"guitar": GUITAR_SHAPES, "ukulele": UKULELE_SHAPES}
MAX_FINGERS = 4
WINDOW = 4                                         # frets one hand position covers
MAX_POSITION = 12


@dataclass(frozen=True)
class Chord:
    root: int                                      # pitch class 0-11
    suffix: str                                    # the quality as written ("m7", "sus4", "")
    bass: int | None = None                        # pitch class of a slash bass
    root_text: str = ""
    bass_text: str = ""

    @property
    def intervals(self) -> tuple[int, ...]:
        return quality_intervals(self.suffix)

    @property
    def pitch_classes(self) -> tuple[int, ...]:
        pcs = [(self.root + i) % 12 for i in self.intervals]
        if self.bass is not None and self.bass not in pcs:
            pcs.insert(0, self.bass)
        return tuple(dict.fromkeys(pcs))

    @property
    def minor(self) -> bool:
        intervals = self.intervals
        return 3 in intervals and 4 not in intervals

    def name(self) -> str:
        return self.root_text + self.suffix + (f"/{self.bass_text}" if self.bass_text else "")


def _pc(letter: str, accidental: str | None) -> int:
    return (LETTERS[letter] + ACCIDENTALS.get(accidental or "", 0)) % 12


def _ascii(accidental: str | None) -> str:
    return {"♯": "#", "♭": "b"}.get(accidental or "", accidental or "")


def quality_intervals(suffix: str) -> tuple[int, ...]:
    """Semitones above the root of a quality suffix; an unknown suffix gets its triad from its first letters."""
    text = suffix.strip()
    if text in QUALITIES:
        return QUALITIES[text]
    bare = text.replace("(", "").replace(")", "")
    if bare in QUALITIES:
        return QUALITIES[bare]
    if bare.startswith(("maj", "M", "Δ")):
        return (0, 4, 7, 11)
    if bare.startswith(("m", "min", "-")) and not bare.startswith("maj"):
        return (0, 3, 7, 10) if "7" in bare else (0, 3, 7)
    if bare.startswith(("dim", "°", "o")):
        return (0, 3, 6)
    if bare.startswith(("aug", "+")):
        return (0, 4, 8)
    if bare.startswith("sus"):
        return (0, 5, 7)
    if bare[:1].isdigit():
        return (0, 4, 7, 10)
    return (0, 4, 7)


def parse_chord(text: str) -> Chord | None:
    """A Chord, or None when the text is not a chord symbol (N.C., %, a word)."""
    raw = str(text or "").strip()
    match = CHORD_RE.match(raw)
    if not match:
        return None
    letter, accidental, suffix, bass_letter, bass_accidental = match.groups()
    if suffix and not re.fullmatch(r"[a-zA-Z0-9#b+\-°øΔ()/♯♭]*", suffix):
        return None
    if suffix and suffix not in QUALITIES and suffix.replace("(", "").replace(")", "") not in QUALITIES \
            and not re.match(r"^(maj|min|mi|ma|m|M|dim|aug|sus|add|\d|\+|-|°|ø|Δ|o|\()", suffix):
        return None
    bass = _pc(bass_letter, bass_accidental) if bass_letter else None
    return Chord(_pc(letter, accidental), suffix or "", bass, letter + _ascii(accidental),
                 (bass_letter + _ascii(bass_accidental)) if bass_letter else "")


def key_spelling(pc: int, minor: bool) -> tuple[str, bool]:
    """(tonic name, written with flats) of the key on a pitch class with the fewest accidentals (Db, not C#)."""
    from engine.formats.midi.theory import MAJOR_KEYS, MINOR_KEYS

    best: tuple[str, int] | None = None
    for name, fifths in (MINOR_KEYS if minor else MAJOR_KEYS).items():
        if _pc(name[0], name[1:] or None) == pc % 12 and (best is None or abs(fifths) < abs(best[1])):
            best = (name, fifths)
    assert best is not None
    return best[0], best[1] < 0


def flat_key(key: str | None) -> bool | None:
    """True for a key written with flats, False with sharps, None when unknown (or C major / A minor)."""
    chord = parse_chord(key or "")
    if chord is None:
        return None
    from engine.formats.midi.theory import MAJOR_KEYS, MINOR_KEYS

    fifths = (MINOR_KEYS if chord.minor else MAJOR_KEYS).get(chord.root_text)
    if fifths is None:                               # A# major and the like: the enharmonic key decides
        return key_spelling(chord.root, chord.minor)[1]
    return None if fifths == 0 else fifths < 0


def pc_name(pc: int, flats: bool | None = None, minor: bool = False) -> str:
    table = (COMMON_MINOR_ROOTS if minor else COMMON_ROOTS) if flats is None else (FLAT_ROOTS if flats else SHARP_ROOTS)
    return table[pc % 12]


def transpose_chord(text: str, semitones: int, flats: bool | None = None) -> str:
    """The chord moved by semitones (its suffix kept); a text that is not a chord comes back unchanged."""
    chord = parse_chord(text)
    if chord is None or (semitones % 12 == 0 and flats is None):
        return text
    root = pc_name(chord.root + semitones, flats, chord.minor)
    bass_flats = flats if flats is not None or len(root) == 1 else root.endswith("b")    # spelled like the root
    bass = f"/{pc_name(chord.bass + semitones, bass_flats)}" if chord.bass is not None else ""
    return root + chord.suffix + bass


def transpose_key(key: str, semitones: int) -> tuple[str, bool | None]:
    """(the key moved by semitones, spelled with the fewest accidentals; whether its chords take flats)."""
    chord = parse_chord(key)
    if chord is None:
        return key, None
    name, flats = key_spelling(chord.root + semitones, chord.minor)
    target = name + chord.suffix
    return target, flat_key(target)


def interval_between(key_from: str, key_to: str) -> int:
    """Semitones from one key (or chord) to another, in -5..6 (the shorter way)."""
    a, b = parse_chord(key_from), parse_chord(key_to)
    if a is None or b is None:
        raise ValueError(f"'{key_from if a is None else key_to}' is not a key")
    step = (b.root - a.root) % 12
    return step - 12 if step > 6 else step


# ---------------------------------------------------------------------------
# Fingerings
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Fingering:
    frets: tuple[int, ...]                         # lowest string first; -1 = muted, 0 = open
    base_fret: int = 1                             # the fret of the diagram's first row
    barre: int = 0                                 # fret of a barre (0 = none)
    source: str = "searched"                       # table | defined | searched

    def text(self) -> str:
        return " ".join("x" if f < 0 else str(f) for f in self.frets)


def _essential(chord: Chord) -> set[int]:
    intervals = list(chord.intervals)
    if len(intervals) >= 4 and 7 in intervals:
        intervals.remove(7)                       # the fifth is the first tone guitarists leave out
    if len(intervals) >= 5:
        top = max(intervals)
        intervals = [i for i in intervals if i not in (14, 17) or i == top]
    required = {(chord.root + i) % 12 for i in intervals}
    if chord.bass is not None:
        required.add(chord.bass)
    return required


def _fingers(frets: tuple[int, ...]) -> tuple[int, int]:
    """
    (fingers needed, barre fret): the lowest fretted fret is barred only when one finger per note is not enough
    and that fret appears on two strings or more with nothing open above the first of them.
    """
    fretted = [f for f in frets if f > 0]
    if len(fretted) <= MAX_FINGERS:
        return len(fretted), 0
    lowest = min(fretted)
    at_lowest = [i for i, f in enumerate(frets) if f == lowest]
    if len(at_lowest) >= 2:
        first = at_lowest[0]
        if all(f == -1 or f >= lowest for f in frets[first:]) and all(f != 0 for f in frets[first:]):
            return 1 + sum(1 for f in fretted if f != lowest), lowest
    return len(fretted), 0


def _score(frets: tuple[int, ...], tuning: tuple[int, ...], chord: Chord, reentrant: bool) -> float | None:
    sounding = [(i, tuning[i] + f) for i, f in enumerate(frets) if f >= 0]
    if len(sounding) < min(3, len(tuning)):
        return None
    pcs = {p % 12 for _, p in sounding}
    if not _essential(chord) <= pcs or not pcs <= set(chord.pitch_classes):
        return None
    if not reentrant:
        lowest = min(p for _, p in sounding)
        if lowest % 12 != (chord.bass if chord.bass is not None else chord.root):
            return None
    fingers, _ = _fingers(frets)
    if fingers > MAX_FINGERS:
        return None
    fretted = [f for f in frets if f > 0]
    span = (max(fretted) - min(fretted)) if fretted else 0
    if span >= WINDOW:
        return None
    first = next(i for i, f in enumerate(frets) if f >= 0)
    inner_mutes = sum(1 for f in frets[first:] if f < 0)
    outer_mutes = first
    position = min(fretted) if fretted else 0
    opens = sum(1 for f in frets if f == 0)
    return (position * 2.0 + outer_mutes * (4.0 if reentrant else 1.5) + inner_mutes * 6.0 + span * 1.0 + fingers * 0.5
            - len(sounding) * 1.0 - (opens * 0.3 if position <= 3 else 0.0))


@functools.lru_cache(maxsize=512)                  # the search tries up to ~50,000 shapes: songs repeat chords
def find_fingering(chord: Chord, tuning: tuple[int, ...] = TUNINGS["guitar"]) -> Fingering | None:
    """The most playable fingering of the chord on the tuning (None when nothing within reach plays it)."""
    reentrant = list(tuning) != sorted(tuning)
    allowed = set(chord.pitch_classes)
    best: tuple[float, tuple[int, ...]] | None = None
    for position in range(0, MAX_POSITION + 1):
        low, high = max(1, position), max(1, position) + WINDOW - 1
        options = []
        for open_pitch in tuning:
            choice = [-1]
            if open_pitch % 12 in allowed and position <= 5:
                choice.append(0)
            choice += [f for f in range(low, high + 1) if (open_pitch + f) % 12 in allowed]
            options.append(choice)
        for frets in itertools.product(*options):
            score = _score(frets, tuning, chord, reentrant)
            if score is not None and (best is None or score < best[0]):
                best = (score, frets)
        if best is not None and position >= 5 and best[0] < position * 2:
            break                                  # nothing higher up the neck can beat what was found
    if best is None:
        return None
    return make_fingering(best[1], "searched")


def make_fingering(frets: tuple[int, ...], source: str) -> Fingering:
    fretted = [f for f in frets if f > 0]
    top = max(fretted) if fretted else 0
    base = 1 if top <= WINDOW + 1 else min(fretted)
    _, barre = _fingers(frets)
    return Fingering(tuple(frets), base, barre, source)


def fingering_for(name: str, instrument: str = "guitar", defined: dict[str, Fingering] | None = None,
                  tuning: tuple[int, ...] | None = None) -> Fingering | None:
    """A song's own {define}, then the method-book shape, then a searched one."""
    if defined and name in defined:
        return defined[name]
    chord = parse_chord(name)
    if chord is None:
        return None
    strings = tuning or TUNINGS.get(instrument, TUNINGS["guitar"])
    table = SHAPE_TABLES.get(instrument) if tuning is None else None
    if table:
        for key in (chord.name(), pc_name(chord.root, False) + chord.suffix, pc_name(chord.root, True) + chord.suffix):
            if key in table and chord.bass is None:
                return make_fingering(table[key], "table")
    return find_fingering(chord, strings)
