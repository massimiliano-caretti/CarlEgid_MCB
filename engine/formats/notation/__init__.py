"""
Sheet music files: MusicXML (.musicxml, .xml, compressed .mxl), ABC notation (.abc), MuseScore (.mscz, .mscx), MEI
(.mei), Humdrum **kern (.krn), Capella (.capx) and NoteWorthy text (.nwctxt), read and written with the standard
library (LilyPond or MuseScore only for an engraved PDF, Audiveris only to recognise a scanned page, when installed).

  model.py      the neutral score (measures shared by the parts, notes as exact quarter-note fractions, verses of
                lyrics, chord symbols, staff groups), the builder the readers fill, repeats unrolled for listening
  lyrics.py     verses, syllables (hyphens, extenders, elisions) and the w: syntax of a verse
  layout.py     voices, rests and tied pieces per measure, staves and clefs, for the writers
  choir.py      voice roles, ranges and tessitura; choir layouts (SATB on 2 or 4 staves, piano reduction)
  musicxml.py   MusicXML reader (partwise and timewise, .mxl) and writer (partwise 4.0)
  abc.py        ABC reader (every tune of a file) and writer
  musescore.py  MuseScore 2 / 3 / 4 reader (.mscx, .mscz)
  mei.py        MEI reader and writer (common Western notation, lyrics)
  kern.py       Humdrum **kern reader and writer (**text / **silbe spines for the lyrics)
  capella.py    Capella .capx reader (a zip with score.xml)
  noteworthy.py NoteWorthy Composer text (.nwctxt) reader and writer
  lilypond.py   LilyPond source (.ly) writer
  convert.py    create_midi's JSON score -> notation; notation <-> MIDI (engine/formats/midi)
  describe.py   the readable description and the one-line summary of a score file
  engrave.py    an engraved PDF through LilyPond (musicxml2ly + lilypond) or MuseScore, when one is installed
  omr.py        optical music recognition of a scanned / photographed page through Audiveris, when installed

The tool layer is engine/tools/media/notation.py (create_score, and the reading used by inspect_file,
summarize_document and the uploads' description).
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.notation.model import NotationError, Score

SCORE_SUFFIXES = (".musicxml", ".mxl", ".abc", ".mscz", ".mscx", ".mei", ".krn", ".capx", ".nwctxt")
SNIFF_BYTES = 4096


def is_score_file(path: Path) -> bool:
    """A sheet-music file: by extension, and a .xml only when it is a MusicXML or MEI score (its root element)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in SCORE_SUFFIXES:
        return True
    if suffix == ".xml":
        from engine.formats.notation.mei import is_mei_bytes
        from engine.formats.notation.musicxml import is_musicxml_bytes

        try:
            with open(path, "rb") as handle:
                head = handle.read(SNIFF_BYTES)
        except OSError:
            return False
        return is_musicxml_bytes(head) or is_mei_bytes(head)
    return False


def read_scores(path: Path, max_notes: int = 200_000) -> list[Score]:
    """Every score of the file (an ABC file can hold many tunes; the other formats one). NotationError otherwise."""
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if suffix == ".abc":
            from engine.formats.notation.abc import read_abc
            return read_abc(path, max_notes)
        if suffix in (".mscz", ".mscx"):
            from engine.formats.notation.musescore import read_musescore
            return [read_musescore(path, max_notes)]
        if suffix == ".krn":
            from engine.formats.notation.kern import read_kern
            return [read_kern(path, max_notes)]
        if suffix == ".capx":
            from engine.formats.notation.capella import read_capella
            return [read_capella(path, max_notes)]
        if suffix == ".nwctxt":
            from engine.formats.notation.noteworthy import read_nwctxt
            return [read_nwctxt(path, max_notes)]
        if suffix == ".mei" or (suffix == ".xml" and _is_mei(path)):
            from engine.formats.notation.mei import read_mei
            return [read_mei(path, max_notes)]
        from engine.formats.notation.musicxml import read_musicxml
        return [read_musicxml(path, max_notes)]
    except NotationError:
        raise
    except (OSError, ValueError, RecursionError, MemoryError) as exc:
        raise NotationError(f"{type(exc).__name__}: {exc}") from exc


def _is_mei(path: Path) -> bool:
    from engine.formats.notation.mei import is_mei_bytes

    with open(path, "rb") as handle:
        return is_mei_bytes(handle.read(SNIFF_BYTES))


__all__ = ["NotationError", "SCORE_SUFFIXES", "Score", "is_score_file", "read_scores"]
