"""
The tags and stream properties of an audio file: one entry point for the rest of CarlEgid.

  read_audio_info(path)                       format, codec, duration, sample rate, channels, bit rate, the tags as
                                              common keys (title, artist, album, albumartist, date, genre,
                                              tracknumber, discnumber, composer, comment, lyrics) plus the other
                                              fields by their own name, and the pictures (cover)
  write_tags(path, changes, cover, ...)       changes the tags of THAT file (the tool layer gives it a copy in the
                                              chat's outputs folder, or the user's own file under the write rules)

backend "auto" uses mutagen when it is installed (every format of TAGGED_SUFFIXES, plus what mutagen reads), else
CarlEgid's own readers / writers: ID3v1 / v2 (MP3, and the id3 chunk of WAV / AIFF), FLAC, Ogg Vorbis / Opus;
MP4 / M4A is read without mutagen but written only with it. backend "pure" forces CarlEgid's code (the tests use it,
and a file mutagen refuses is retried with it).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, read, write. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import DAMAGE_ERRORS, AudioError
from engine.formats.audio.id3 import COVER_TYPES
from engine.formats.common.budget import check_size

from engine.formats.audio.tags.common import (
    AudioInfo,
    COMMON_KEYS,
    KEY_ALIASES,
    MAX_COVER_BYTES,
    MAX_PURE_WRITE_BYTES,
    MAX_READ_BYTES,
    image_mime,
    image_size,
    mutagen_available,
    normal_key,
)
from engine.formats.audio.tags.read import (
    _mutagen_id3,
    _mutagen_mp4,
    _mutagen_vorbis,
    _pure_flac,
    _pure_mp4,
    _pure_mpeg,
    _pure_ogg,
    _pure_riff,
    _read_mutagen,
    _read_pure,
    _read_pure_safe,
    _riff_texts,
    _tail,
    read_audio_info,
)
from engine.formats.audio.tags.write import (
    _atomic_write,
    _mutagen_write_id3,
    _mutagen_write_mp4,
    _mutagen_write_vorbis,
    _write_mutagen,
    _write_pure,
    load_cover,
    normal_changes,
    write_tags,
)
