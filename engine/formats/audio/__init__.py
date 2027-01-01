"""
Audio files, playlists, tracker modules and instruments (numpy + Pillow; mutagen, ffmpeg and FluidSynth only when
installed: CarlEgid never installs them).

  binary.py      bounded reads shared by the parsers (a hostile file never makes them read past the end)
  id3.py         ID3v1 / ID3v2.2 / 2.3 / 2.4 tags: reader and writer (text frames, comments, lyrics, cover)
  flac.py        FLAC metadata blocks: STREAMINFO, Vorbis comments, pictures; reader and writer
  ogg.py         Ogg pages (CRC), Vorbis / Opus headers and comments; reader and writer (headers re-paginated)
  mp4.py         MP4 / M4A atoms: duration, sample rate, iTunes tags (ilst), cover; reader only
  riff.py        WAV (RIFF / RF64 / Wave64-less) and AIFF / AIFC: format, duration, INFO list, id3 chunk; writer
  tags.py        the one entry point: read_audio_info() / write_tags() through mutagen when installed, the pure
                 readers / writers above otherwise (or when asked: backend="pure")
  decode.py      samples as a float32 mono signal: WAV / AIFF read directly, every other format through ffmpeg
  images.py      waveform and spectrogram PNG (numpy STFT, Pillow drawing)
  ffmpeg.py      conversions between audio formats, trimming, loudness normalisation, cue-sheet splitting
  playlists.py   .m3u / .m3u8 / .pls read and written, .cue sheets read (tracks, indexes, times) and written
  tracker.py     .mod / .xm / .it / .s3m modules: title, channels, orders, patterns, samples / instruments,
                 message, estimated playing time (speed / tempo / jumps / breaks followed)
  soundfont.py   SoundFont 2 (.sf2) and .sf3 (Ogg-compressed samples): presets, instruments, samples, zones
  sfz.py         SFZ instruments (text): headers, regions, samples referenced, key / velocity ranges
  audition.py    a short audition WAV of a SoundFont preset (FluidSynth when installed, else CarlEgid's own sample
                 player) or of an SFZ instrument (the sample player)
  describe.py    the readable descriptions and one-line summaries used by inspect_file, summarize_document and the
                 uploads

Every reader treats the file as hostile: offsets and lengths are bounds-checked, element counts are limited,
nothing in a file is executed. The tool layer is engine/tools/media/audio.py.
"""

from __future__ import annotations

import struct
from pathlib import Path

AUDIO_SUFFIXES = frozenset({".mp3", ".mp2", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".mp4a", ".aac",
                            ".alac", ".wav", ".wave", ".aif", ".aiff", ".aifc", ".wma", ".ape", ".wv", ".mka",
                            ".spx"})
PLAYLIST_SUFFIXES = frozenset({".m3u", ".m3u8", ".pls", ".cue"})
TRACKER_SUFFIXES = frozenset({".mod", ".xm", ".it", ".s3m"})
INSTRUMENT_SUFFIXES = frozenset({".sf2", ".sf3", ".sfz"})
# Formats whose tags CarlEgid reads and writes (the others are only described / converted through ffmpeg)
TAGGED_SUFFIXES = frozenset({".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".wav", ".wave", ".aif",
                             ".aiff", ".aifc"})


class AudioError(ValueError):
    """An audio-related file that cannot be read or written (damaged, unsupported, too large): the message says why."""


# What a damaged or hostile file can make a parser raise beyond AudioError: turned into AudioError at the entry points
DAMAGE_ERRORS = (struct.error, IndexError, KeyError, TypeError, ValueError, EOFError, OverflowError, UnicodeError)


def is_audio_file(path: Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_SUFFIXES


def is_playlist_file(path: Path) -> bool:
    return Path(path).suffix.lower() in PLAYLIST_SUFFIXES


def is_tracker_file(path: Path) -> bool:
    """A tracker module: .xm / .it / .s3m by extension and signature, .mod by extension and a plausible header."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in TRACKER_SUFFIXES:
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(1084)
    except OSError:
        return False
    if suffix == ".xm":
        return head.startswith(b"Extended Module:")
    if suffix == ".it":
        return head.startswith(b"IMPM")
    if suffix == ".s3m":
        return head[44:48] == b"SCRM"
    from engine.formats.audio.tracker import looks_like_mod

    return looks_like_mod(head)                  # .mod: a 31-sample signature or a plausible 15-sample header (go.mod is text)


def is_instrument_file(path: Path) -> bool:
    """A SoundFont (.sf2 / .sf3: RIFF sfbk) or an SFZ instrument (.sfz, text)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".sfz":
        return True
    if suffix in (".sf2", ".sf3"):
        try:
            with open(path, "rb") as handle:
                head = handle.read(12)
        except OSError:
            return False
        return head[:4] == b"RIFF" and head[8:12] == b"sfbk"
    return False


def audio_family(path: Path) -> str | None:
    """'audio', 'playlist', 'tracker', 'instrument' or None (the file is not one of ours)."""
    if is_audio_file(path):
        return "audio"
    if is_playlist_file(path):
        return "playlist"
    if is_tracker_file(path):
        return "tracker"
    if is_instrument_file(path):
        return "instrument"
    return None


__all__ = ["AUDIO_SUFFIXES", "AudioError", "DAMAGE_ERRORS", "INSTRUMENT_SUFFIXES", "PLAYLIST_SUFFIXES",
           "TAGGED_SUFFIXES", "TRACKER_SUFFIXES", "audio_family", "is_audio_file", "is_instrument_file",
           "is_playlist_file", "is_tracker_file"]
