"""
Model-facing definition of the audio_file tool (engine/tools/media/audio.py): description, input schema and the flat
operation catalogue of its `action` argument (engine/tools/framework/operations.py). Kept apart from the tool's code so
audio.py stays within its length limit. Every statement here is checked against audio.py and engine/formats/audio
(ffmpeg.py: formats, bounds; tags.py: tag keys; playlists.py: playlist writers): change them together.
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

ACTIONS = ("info", "edit_tags", "waveform", "spectrogram", "convert", "playlist", "split_cue")
TAG_KEYS = ("title", "artist", "album", "albumartist", "date", "genre", "tracknumber", "discnumber", "composer",
            "comment", "lyrics")
# engine/formats/audio/ffmpeg.py TARGETS + FORMAT_ALIASES (normal_format accepts both)
AUDIO_FORMATS = ("mp3", "ogg", "opus", "flac", "wav", "aiff", "m4a", "alac", "aif", "aac", "mp4", "oga", "vorbis",
                 "wave")
PLAYLIST_FORMATS = ("m3u8", "m3u", "pls", "cue")

DESCRIPTION = (
    "Audio files (MP3, FLAC, OGG/Opus, M4A, WAV, AIFF), playlists (.m3u/.m3u8/.pls), cue sheets, tracker modules "
    "(.mod/.xm/.it/.s3m) and SoundFont / SFZ instruments. action: info (properties, tags, cover, entries; text), "
    "edit_tags, waveform / spectrogram (PNG), convert (also a video's audio), playlist (write or convert), split_cue "
    "(one file per track). Arguments: find_tools 'audio_file <action>'. Results are NEW files in the outputs folder; "
    "edit_tags in_place=true changes the user's file only if the user named it this turn (backup first). convert / "
    "split_cue need ffmpeg. Not for speech-to-text (transcribe_audio)."
)

_PATH = {"type": "string", "description": "The audio file / playlist / cue sheet / tracker module / instrument "
                                          "(relative paths: the working folder; over audio.max_file_mb: refused)"}
_FILENAME = {"type": "string", "description": "Output file name without extension (omitted: from the source name); "
                                              "a free variant is chosen when the name exists"}
_TIME = {"type": ["string", "number"], "description": "Seconds (83.5) or mm:ss / hh:mm:ss"}
_TAG_VALUE = {"type": ["string", "array"], "items": {"type": "string"},
              "description": "New value (a list = several values); \"\" removes the tag"}
_TRACK_VALUE = {"type": ["string", "array"], "items": {"type": "string"},
                "description": "A number or number/total, e.g. \"3/12\"; \"\" removes the tag"}

TAGS = {
    "type": "object",
    "description": "edit_tags: tag -> new value. Also accepted: year (date), track (tracknumber), disc (discnumber), "
                   "album_artist (albumartist); other keys are refused",
    "properties": {key: (_TRACK_VALUE if key in ("tracknumber", "discnumber") else
                         {**_TAG_VALUE, "description": f"{key}: " + _TAG_VALUE["description"]})
                   for key in TAG_KEYS},
}
ENTRY = {
    "anyOf": [
        {"type": "string", "description": "A local path or a URL"},
        {"type": "object", "description": "One playlist entry",
         "properties": {
             "location": {"type": "string", "description": "Local path or URL (path / url are accepted too)"},
             "title": {"type": "string", "description": "Title (omitted: read from the file's tags)"},
             "artist": {"type": "string", "description": "Artist (omitted: read from the file's tags)"},
             "duration": {"type": ["number", "string"], "description": "Length: seconds or mm:ss (omitted: read "
                                                                        "from the local file)"},
             "start": {"type": ["number", "string"], "description": "cue: start of the track in the file, seconds "
                                                                     "or mm:ss"},
         }},
    ],
}

PROPERTIES: dict[str, Any] = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "path": _PATH,
    "tags": TAGS,
    "cover": {"type": "string", "description": "edit_tags: image file (JPEG / PNG / GIF / WebP, at most 16 MB) "
                                               "embedded as the front cover"},
    "remove_cover": {"type": "boolean", "default": False, "description": "edit_tags: remove the pictures"},
    "in_place": {"type": "boolean", "default": False,
                 "description": "edit_tags: change the user's own file (only when the user named it in this turn "
                                "and asked to change it); false = a tagged copy in the outputs folder"},
    "format": {"type": "string", "description": "convert / split_cue: audio format (mp3 ogg opus flac wav aiff "
                                                "m4a alac); playlist: m3u8 m3u pls cue"},
    "bitrate_kbps": {"type": "integer",
                     "description": "convert: bit rate in kbit/s for lossy formats, 8-512 (omitted or 0: 192 for mp3 / m4a, "
                                    "128 for opus, VBR quality 5 for ogg; ignored by lossless formats)"},
    "sample_rate": {"type": "integer", "maximum": 192000,
                    "description": "convert: sample rate in Hz, 8000-192000 (omitted or 0: the source's)"},
    "channels": {"type": "integer", "enum": [0, 1, 2], "description": "convert: 1 = mono, 2 = stereo (omitted "
                                                                      "or 0: the source's)"},
    "bit_depth": {"type": "integer",
                  "description": "convert: bits per sample, wav / aiff 16, 24 or 32 (other values refused); "
                                 "flac: 16, or 32 above 16; ignored by the other formats"},
    "start": {**_TIME, "description": "convert: start of the cut, seconds or mm:ss"},
    "end": {**_TIME, "description": "convert: end of the cut, seconds or mm:ss"},
    "normalize": {"type": "boolean", "default": False,
                  "description": "convert: EBU R128 loudness normalisation (ffmpeg loudnorm, single pass, "
                                 "-16 LUFS)"},
    "entries": {"type": "array", "items": ENTRY,
                "description": "playlist: the entries of a new playlist (at most 5000)"},
    "title": {"type": "string", "description": "playlist: title of a new playlist"},
    "filename": _FILENAME,
}

# The model-facing schema: short descriptions, the free-form shapes of tags / entries; the catalogue below keeps the
# detailed properties (find_tools 'audio_file <action>'), which validation merges back for the action called.
INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **brief_properties({key: PROPERTIES[key] for key in ("action", "path", "cover", "remove_cover", "in_place")},
                           {"action": "Action", "path": "Source file", "cover": "edit_tags: cover image",
                            "remove_cover": "edit_tags: drop pictures", "in_place": "edit_tags: change the file itself"}),
        "tags": {"type": "object", "description": "edit_tags: tag -> value (\"\" removes)",
                 "additionalProperties": {"type": ["string", "array"]}},
        "format": {"type": "string", "description": "Audio or playlist format"},
        **{key: {"type": PROPERTIES[key]["type"], "description": text} for key, text in (
            ("bitrate_kbps", "convert: kbit/s"), ("sample_rate", "convert: Hz"), ("channels", "convert: 1 or 2"),
            ("bit_depth", "convert: bits"), ("start", "convert: from (s or mm:ss)"), ("end", "convert: to"),
            ("normalize", "convert: EBU R128"))},
        "entries": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "object"}]},
                    "description": "playlist: paths / URLs or {location, title, artist, duration}"},
        "title": {"type": "string", "description": "playlist: title"},
        "filename": {"type": "string", "description": "Output name, no extension"},
    },
    "required": ["action"],
}


def _flat(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    """The argument schema of one action (flat: its arguments are first-level properties)."""
    return {"type": "object", "properties": properties, "required": list(required)}


_P = PROPERTIES
OPERATIONS = {
    "info": OperationSpec("Describe the file: stream properties, tags, lyrics, cover; playlist / cue entries and "
                          "missing files; tracker channels, patterns, samples; instrument presets",
                          _flat({"path": _P["path"]}, ("path",))),
    "edit_tags": OperationSpec(
        "Write tags / cover into a tagged copy in the outputs folder (MP3, FLAC, OGG, Opus, M4A, WAV, AIFF), or "
        "into the file itself with in_place",
        _flat({key: _P[key] for key in ("path", "tags", "cover", "remove_cover", "in_place", "filename")},
              ("path",))),
    "waveform": OperationSpec("Waveform PNG with peak / RMS level (only the first part of a long file; without "
                              "ffmpeg only WAV / AIFF)",
                              _flat({"path": _P["path"]}, ("path",))),
    "spectrogram": OperationSpec("Spectrogram PNG with the dominant frequency (only the first part of a long "
                                 "file; without ffmpeg only WAV / AIFF)",
                                 _flat({"path": _P["path"]}, ("path",))),
    "convert": OperationSpec(
        "Convert through ffmpeg into a new file (tags kept; the cover too for mp3 / flac / m4a / alac)",
        _flat({**{key: _P[key] for key in ("path", "bitrate_kbps", "sample_rate", "channels", "bit_depth", "start",
                                           "end", "normalize", "filename")},
               "format": {"type": "string", "enum": list(AUDIO_FORMATS), "default": "mp3",
                          "description": "Target format (aliases: aif, aac / mp4 = m4a, oga / vorbis = ogg, wave)"}},
              ("path",))),
    "playlist": OperationSpec(
        "Write a playlist from entries, or convert the playlist / cue sheet in path to another format",
        _flat({**{key: _P[key] for key in ("path", "entries", "title", "filename")},
               "format": {"type": "string", "enum": list(PLAYLIST_FORMATS), "default": "m3u8",
                          "description": "Playlist format"}})),
    "split_cue": OperationSpec(
        "Cut the tracks of a .cue sheet out of its audio file through ffmpeg, one tagged file per track, into a new "
        "folder",
        _flat({"path": {"type": "string", "description": "The .cue sheet (its audio file next to it)"},
               "filename": {"type": "string", "description": "Name of the output folder (omitted: the cue's name)"},
               "format": {"type": "string", "enum": list(AUDIO_FORMATS), "default": "flac",
                          "description": "Format of the tracks"}}, ("path",))),
}

# Results are new files (in_place keeps a backup copy first); ffmpeg runs with the network off
ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
