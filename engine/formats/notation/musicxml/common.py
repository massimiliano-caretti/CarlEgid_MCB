"""MusicXML limits, beat units, steps and harmony kinds shared by the reader and the writer."""

from __future__ import annotations

from fractions import Fraction



MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_DIVISIONS = 1_000_000
BEAT_UNITS = {"breve": Fraction(8), "whole": Fraction(4), "half": Fraction(2), "quarter": Fraction(1),
              "eighth": Fraction(1, 2), "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16)}


STEPS = ("C", "D", "E", "F", "G", "A", "B")


HARMONY_KINDS = {
    "major": "", "minor": "m", "augmented": "aug", "diminished": "dim", "dominant": "7", "major-seventh": "maj7",
    "minor-seventh": "m7", "diminished-seventh": "dim7", "augmented-seventh": "aug7", "half-diminished": "m7b5",
    "major-minor": "m(maj7)", "major-sixth": "6", "minor-sixth": "m6", "dominant-ninth": "9", "major-ninth": "maj9",
    "minor-ninth": "m9", "dominant-11th": "11", "major-11th": "maj11", "minor-11th": "m11", "dominant-13th": "13",
    "major-13th": "maj13", "minor-13th": "m13", "suspended-second": "sus2", "suspended-fourth": "sus4", "power": "5",
}
KIND_OF_SUFFIX = {suffix: kind for kind, suffix in HARMONY_KINDS.items()}
KIND_OF_SUFFIX.update({"+": "augmented", "min": "minor", "mi": "minor", "-": "minor", "maj": "major", "M7": "major-seventh",
                       "ma7": "major-seventh", "min7": "minor-seventh", "-7": "minor-seventh", "o": "diminished",
                       "°": "diminished", "o7": "diminished-seventh", "°7": "diminished-seventh", "ø": "half-diminished",
                       "ø7": "half-diminished", "m7-5": "half-diminished", "sus": "suspended-fourth", "7+": "augmented-seventh"})
