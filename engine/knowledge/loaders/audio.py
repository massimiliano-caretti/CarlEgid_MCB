"""
Playlists and cue sheets for search and the knowledge index (engine/formats/audio/playlists.py): .m3u / .m3u8 / .pls and
.cue files become one section with their entries in words (titles, artists, locations, track times), so "which
playlist has that song" finds them.
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import LoadedDocument, Section


def load_playlist_document(path: Path) -> LoadedDocument:
    from engine.formats.audio.describe import describe_playlist
    from engine.formats.audio.playlists import read_playlist

    playlist = read_playlist(path)
    text = describe_playlist(playlist, path, max_listed=5000)
    return LoadedDocument([Section(text, "playlist")], title=playlist.title, extractor="playlist")
