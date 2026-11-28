"""The musician-file tools' settings, names and file readers."""

from __future__ import annotations

from pathlib import Path

from engine.storage.output_names import clean_stem   # free_stem: <stem>, or <stem>_2..., never overwriting
from engine.tools.framework.definition import ToolAnnotations


WRITES_NEW_FILES = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


def musicfiles_settings(settings):
    from engine.core.settings import MusicFilesSettings

    return getattr(settings, "musicfiles", None) or MusicFilesSettings()


def _stem(text: str, fallback: str) -> str:
    return clean_stem(text, fallback, limit=80, dots=False)


def _check_size(path: Path, settings) -> None:
    limit = max(1, int(musicfiles_settings(settings).max_file_mb)) * 1024 * 1024
    size = path.stat().st_size
    if size > limit:
        raise ValueError(f"file too large ({size:,} bytes, limit {limit:,}: musicfiles.max_file_mb)")


# ---------------------------------------------------------------------------
# Reading (inspect_file, summarize_document, uploads)
# ---------------------------------------------------------------------------

def read_chordpro_file(path: Path, settings):
    from engine.formats.musician_files.chordpro import ChordProError, from_chords_over_lyrics, looks_like_chordpro, parse_songbook

    _check_size(path, settings)
    text = path.read_text(encoding="utf-8", errors="replace")
    if looks_like_chordpro(text) or path.suffix.lower() in (".cho", ".chopro", ".chordpro", ".crd"):
        try:
            return parse_songbook(text)
        except ChordProError:
            if not looks_like_chordpro(text):
                return [from_chords_over_lyrics(text, path.stem)]
            raise
    return [from_chords_over_lyrics(text, path.stem)]


def read_tab_file(path: Path, settings):
    """A TabFile from a Guitar Pro 3-7 file or an ASCII tab (TabError / ValueError otherwise)."""
    from engine.formats.musician_files.gpif import read_gp7, read_gpx
    from engine.formats.musician_files.guitarpro import read_gp
    from engine.formats.musician_files.tab import read_ascii_tab

    _check_size(path, settings)
    limit = max(1, int(musicfiles_settings(settings).max_notes))
    suffix = path.suffix.lower()
    if suffix in (".gp3", ".gp4", ".gp5"):
        return read_gp(path.read_bytes(), limit)
    if suffix == ".gpx":
        return read_gpx(path, limit)
    if suffix == ".gp":
        return read_gp7(path, limit)
    return read_ascii_tab(path.read_text(encoding="utf-8", errors="replace"), path.stem, max_notes=limit)
