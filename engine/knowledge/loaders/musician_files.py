"""
Musicians' files for search and the knowledge index (engine/formats/musician_files): ChordPro chord sheets (.cho, .chopro,
.chordpro, .crd) and the textual DAW projects (Reaper .rpp, Ardour .ardour, LMMS .mmp, Hydrogen .h2song).

A chord sheet becomes one section per song: its description (title, artist, key, capo, sections, chords) and its
lyrics with the chords over them, so "the song in G with capo 2" or a line of the lyrics finds it. A DAW project
becomes one section with its description (tracks, tempo, markers, plugins, media files).
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import LoadedDocument, Section


def load_chordpro_document(path: Path) -> LoadedDocument:
    from engine.formats.musician_files.chordpro import describe_song, parse_songbook, to_text

    songs = parse_songbook(path.read_text(encoding="utf-8", errors="replace"))
    sections = [Section(describe_song(song) + "\n\n" + to_text(song), song.title or f"song {number}")
                for number, song in enumerate(songs, 1)]
    return LoadedDocument(sections, title=songs[0].title, extractor="chordpro")


def load_daw_document(path: Path) -> LoadedDocument:
    from engine.formats.musician_files.daw import describe_project, read_project

    project = read_project(path)
    return LoadedDocument([Section(describe_project(project, path.name), "project")], title=project.title,
                          extractor="daw")
