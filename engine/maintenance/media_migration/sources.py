"""
What the media migration looks at. Each Source is one file with the place it comes from:

    comfyui      ComfyUI's input/ or output/ (relative: its path below that folder)
    workspace    <data>/workspace/<chat id>/...      a chat's working folder of before
    files        <data>/files/<chat id>/...          a chat's files of before
    artifacts    <data>/artifacts/<id>/...           an artifact's files of before (its key file stays)
    voices       <data>/voices/<user id or folder>/...
    avatar       <data>/avatar_photo/...             the animated photograph's shared material
    cache        <data>/cache/<photos|midi|sh3d_glb|medimaging|piper_aligned>/...  the routes' previews of the chats'
                 files, the slice viewer's voxels, CarlEgid's patched Piper voices
    places       the features' own folders of before (PLACES: the camera clips, the watches' FIT copies, the meeting
                 recordings, the photo memories, the wallpapers, the bench copies), each to the same feature's folder
                 below a home's media (engine/storage/media_places.py)
    proposals    <data>/proposals/...      CarlEgid's own proposals (their screenshots and drafts: every file)
    test_runs    <data>/test_runs/...      the media of CarlEgid's own measurement runs (their JSON results stay)
    stray        any other file under data/ that may hold media (listed only: its feature still reads it there)

Never looked at: a file in a Trash (in_trash: CarlEgid's data/trash, the desktop's Trash folders), whatever it is.

Already in their home, never looked at: everything under a legacy profile's folder (its identity faces, its works)
and under data/CARLEGID_SYSTEM (CarlEgid's faces, which the settings and the owner's links name where they are).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from engine.core import accounts_folder
from engine.storage import media_home

MEDIA_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".heic", ".exr", ".psd",
    ".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".mid", ".midi",
    ".mp4", ".webm", ".mov", ".mkv", ".avi",
    ".pdf", ".docx", ".odt", ".xlsx", ".pptx", ".ly", ".glb", ".obj", ".stl",
})
ROUTE_CACHES = ("photos", "midi", "sh3d_glb", "medimaging", "piper_aligned")
# a feature's folder of before -> (its kind, its folder below a home's media, how deep its key is: 1 = the first
# folder below names the user or chat, 0 = none); every file is moved, whatever its type (a FIT file, a transcript)
PLACES = {
    "cameras/archive/media": ("cameras", "camera_archive", 0),
    "garmin/files": ("garmin", "garmin", 0),
    "recordings": ("recordings", "meeting_recordings", 1),          # <chat>/<recording>/...
    "memory_photos": ("memory_photos", "memory_photos", 1),         # <user | guest>/<memory id>.jpg / .json
    "appearance/pictures": ("appearance", "appearance", 0),        # <user>.<ext>
    "electronics/projects": ("electronics", "electronics", 1),      # <user>/<project>/v<n>_<file>
    "presence/voice": ("presence", "presence_voice", 0),            # <user | owner>.json voice-tone readings
}
SYSTEM_PLACES = ("proposals", "test_runs")
# never looked at: copies made by hand, downloaded models and reference data, the trash, the temporary chats' own,
# code worktrees and indexes, the measurement areas of the benchmarks
SKIPPED = frozenset({"backups", "models", "history", "trash", "TEMPORARY_CHAT", "worktrees", "repo_index", "cooking",
                     "socialscience", "bench", "eval", "secrets", "tls", "run", "logs"})
SHARED = ("workspace", "files", "artifacts", "voices", "avatar_photo", "cache", "recordings", "memory_photos",
          *SYSTEM_PLACES)


@dataclass(frozen=True)
class Source:
    path: Path
    kind: str
    key: str                      # the chat, artifact or user id; ComfyUI's "input" / "output"; "" otherwise
    relative: Path                # below the key's folder (comfyui: below input/ or output/)


def _walk(root: Path):
    for folder, children, files in os.walk(root):
        children[:] = sorted(name for name in children if not os.path.islink(os.path.join(folder, name)))
        for name in sorted(files):
            path = Path(folder) / name
            if not path.is_symlink() and path.is_file():
                yield path


def comfyui(root: Path) -> list[Source]:
    found = []
    for part in ("input", "output"):
        base = Path(root) / part
        found += [Source(path, "comfyui", part, path.relative_to(base)) for path in _walk(base)] if base.is_dir() else []
    return found


def _keyed(data_dir: Path, folder: str, kind: str) -> list[Source]:
    base = data_dir / folder
    found = []
    for entry in sorted(base.iterdir()) if base.is_dir() else []:
        if entry.is_dir() and not entry.is_symlink():
            found += [Source(path, kind, entry.name, path.relative_to(entry)) for path in _walk(entry)]
    return found


def shared(data_dir: Path) -> list[Source]:
    data_dir = Path(data_dir)
    found = _keyed(data_dir, "workspace", "workspace") + _keyed(data_dir, "files", "files")
    found += _keyed(data_dir, "artifacts", "artifacts") + _keyed(data_dir, "voices", "voices")
    avatar = data_dir / "avatar_photo"
    found += [Source(path, "avatar", "", path.relative_to(avatar)) for path in _walk(avatar)] if avatar.is_dir() else []
    for name in ROUTE_CACHES:
        cache = data_dir / "cache" / name
        found += [Source(path, "cache", name, path.relative_to(cache)) for path in _walk(cache)] if cache.is_dir() else []
    return found


def places(data_dir: Path) -> list[Source]:
    """The features' own folders of before (PLACES), CarlEgid's proposals and the media of its test runs."""
    data_dir = Path(data_dir)
    found = []
    for name, (kind, _below, keyed) in PLACES.items():
        base = data_dir / name
        if not base.is_dir() or base.is_symlink():
            continue
        if keyed:
            found += _keyed(data_dir, name, kind)
        else:
            found += [Source(path, kind, "", path.relative_to(base)) for path in _walk(base)]
    for name in SYSTEM_PLACES:
        base = data_dir / name
        found += [Source(path, name, "", path.relative_to(base)) for path in (_walk(base) if base.is_dir() else ())
                  if name == "proposals" or path.suffix.lower() in MEDIA_SUFFIXES]
    return found


def stray(data_dir: Path) -> list[Source]:
    """Other files under data/ that may hold media, outside the homes and the shared folders above."""
    data_dir = Path(data_dir)
    homes = {accounts_folder.root(data_dir).name, media_home.SYSTEM_ROOT}
    found = []
    for entry in sorted(data_dir.iterdir()) if data_dir.is_dir() else []:
        if entry.name in SKIPPED or entry.name in homes or entry.name in SHARED or not entry.is_dir() \
                or entry.is_symlink():
            continue
        inside = [data_dir / name for name in PLACES if name.split("/")[0] == entry.name]
        found += [Source(path, "stray", entry.name, path.relative_to(data_dir)) for path in _walk(entry)
                  if path.suffix.lower() in MEDIA_SUFFIXES and not any(path.is_relative_to(base) for base in inside)]
    return found


def in_trash(path: Path, data_dir: Path) -> bool:
    """A file in a Trash (CarlEgid's data/trash, the desktop's Trash folders: ~/.local/share/Trash, .Trash,
    .Trash-<uid>): never planned, never restored, never moved (the owner, 2026-11-25: what he trashed stays there).
    A saved voice's own .trash folder is part of the voice, not a Trash."""
    path = Path(os.path.abspath(path))
    if path.is_relative_to(Path(os.path.abspath(Path(data_dir) / "trash"))):
        return True
    return any(part == "Trash" or part.startswith(".Trash") for part in path.parts)


def everything(data_dir: Path, comfy_root: Path | None) -> list[Source]:
    found = (comfyui(comfy_root) if comfy_root else []) + shared(data_dir) + places(data_dir) + stray(data_dir)
    return [source for source in found if not in_trash(source.path, data_dir)]


__all__ = ["MEDIA_SUFFIXES", "PLACES", "in_trash", "ROUTE_CACHES", "SKIPPED", "SYSTEM_PLACES", "Source", "comfyui", "everything",
           "places", "shared", "stray"]
