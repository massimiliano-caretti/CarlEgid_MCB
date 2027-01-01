"""
Musicians' files that are not sheet music or MIDI: chord sheets, tablatures and DAW projects (I48-I50).

  chords.py          chord symbols: parsing, transposition, key spelling, fingerings (method-book shapes + search)
  chordpro.py        ChordPro read / write, plain "chords over lyrics" text both ways, transposition, capo
  chord_diagrams.py  chord diagram PNGs (Pillow)
  songbook.py        the songbook PDF (LuaLaTeX through the document machinery; a Pillow PDF when it is missing)
  tabfile.py         what the tablature readers produce (a notation Score with strings / frets + file details)
  guitarpro.py       Guitar Pro 3 / 4 / 5 (binary)
  gpif.py            Guitar Pro 6 (.gpx, BCFZ / BCFS container) and 7+ (.gp zip): the GPIF XML
  tab.py             ASCII tabs read and written, the JSON tablature, frets assigned to any score
  daw/               DAW projects: Reaper, Ardour, Audacity, LMMS, Hydrogen, Ableton Live (read); Reaper, LMMS,
                     Hydrogen written from a JSON description

The tool layer is engine/tools/media/musician_files/ (create_chord_sheet, convert_tablature, create_daw_project, and
the reading used by inspect_file, summarize_document, the uploads' description and the knowledge index).
kind_of() recognises a file by its extension and, where an extension is shared (.gpx is also a GPS track, .als,
.mmpz...), by its first bytes.
"""

from __future__ import annotations

from pathlib import Path

CHORDPRO_SUFFIXES = (".cho", ".chopro", ".chordpro", ".crd")
TAB_SUFFIXES = (".gp3", ".gp4", ".gp5", ".gpx", ".gp", ".tab", ".btab")
DAW_SUFFIXES = (".rpp", ".ardour", ".aup3", ".mmp", ".mmpz", ".h2song", ".als")
SNIFF_BYTES = 64


def _head(path: Path) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(SNIFF_BYTES)
    except OSError:
        return b""


def kind_of(path: Path | str) -> str | None:
    """"chordpro", "tab", "daw" or None."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in CHORDPRO_SUFFIXES:
        return "chordpro"
    if suffix == ".gpx":                       # Guitar Pro 6 only with its container header (else a GPS track)
        return "tab" if _head(path)[:4] in (b"BCFZ", b"BCFS") else None
    if suffix in (".gp3", ".gp4", ".gp5"):
        from engine.formats.musician_files.guitarpro import is_gp_bytes
        return "tab" if is_gp_bytes(_head(path)) else None
    if suffix == ".gp":
        return "tab" if _head(path)[:2] == b"PK" else None
    if suffix in (".tab", ".btab"):
        return "tab"
    if suffix in DAW_SUFFIXES:
        return "daw"
    return None


def is_music_file(path: Path | str) -> bool:
    return kind_of(path) is not None


__all__ = ["CHORDPRO_SUFFIXES", "DAW_SUFFIXES", "TAB_SUFFIXES", "is_music_file", "kind_of"]
