"""
The model-facing definitions of the film tools that only read (film_timecode, film_screenplay, film_media):
descriptions, input schemas, operation catalogues (engine/tools/framework/operations.py; the tools are FLAT: each
action's arguments are first-level properties, the spec names the ones that action needs) and annotations. Every
statement here is checked against the tools (engine/domains/arts/film/tools/) and the modules they call (timecode,
screenplay, production, analysis, color).
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

READ_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def object_schema(properties: dict | None = None, required: tuple[str, ...] = ()) -> dict:
    """An object schema with the given properties (shared by the film schema modules)."""
    schema: dict = {"type": "object", "properties": dict(properties or {})}
    if required:
        schema["required"] = list(required)
    return schema


def pick(properties: dict, *names: str) -> dict:
    """The named properties of a tool's property table (an operation's own shape)."""
    return {name: properties[name] for name in names}


def operation(summary: str, properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> OperationSpec:
    """One flat operation: its summary, the properties it reads and the ones it needs."""
    return OperationSpec(summary, object_schema(pick(properties, *names), required))


TIME_TEXT = ("timecode HH:MM:SS:FF ('HH:MM:SS;FF' = drop-frame), frames as '120f', or seconds (12.5 or '12.5s')")

# --------------------------------------------------------------------------- film_timecode
TIMECODE_DESCRIPTION = (
    "SMPTE timecode arithmetic computed by CarlEgid's code on frame counts with rational frame rates (23.976 = "
    "24000/1001): convert times to timecode / frames / seconds, add, subtract, duration between an in and an out "
    "point (out exclusive), convert_rate (the same real time at to_fps). Times are " + TIME_TEXT + "; seconds and "
    "rate conversions are rounded to the nearest frame. Drop-frame timecode exists only at 29.97 and 59.94 fps. "
    "Returns JSON (timecode, frames, seconds, fps for each result). Offline, changes nothing. Timelines and editors' "
    "files: film_timeline.")
TIMECODE_PROPERTIES = {
    "action": {"type": "string", "enum": ["convert", "add", "subtract", "duration", "convert_rate"],
               "default": "convert", "description": "What to compute (each action's arguments: find_tools "
                                                    "'film_timecode <action>')"},
    "fps": {"type": "string", "default": "25", "description": "Frame rate: 23.976, 24, 25, 29.97, 30, 50, 59.94, "
                                                              "60... or a fraction such as '30000/1001' (1-1000 fps)"},
    "values": {"type": "array", "items": {"type": "string"}, "minItems": 1,
               "description": "The times, each a " + TIME_TEXT},
    "drop_frame": {"type": "boolean", "default": False,
                   "description": "Write the results as drop-frame timecode (';' separator); only at 29.97 / 59.94 "
                                  "fps. An input timecode written with ';' is read as drop-frame in any case"},
    "to_fps": {"type": "string", "description": "convert_rate: the target frame rate, same notation as fps (when "
                                                "omitted: fps)"},
}
TIMECODE_OPERATIONS = {
    "convert": operation("Each time as timecode, frames and seconds", TIMECODE_PROPERTIES,
                         ("fps", "values", "drop_frame"), ("values",)),
    "add": operation("The sum of the times", TIMECODE_PROPERTIES, ("fps", "values", "drop_frame"), ("values",)),
    "subtract": operation("The first time minus all the others", TIMECODE_PROPERTIES,
                          ("fps", "values", "drop_frame"), ("values",)),
    "duration": operation("Out minus in (values = [in, out], out exclusive)", TIMECODE_PROPERTIES,
                          ("fps", "values", "drop_frame"), ("values",)),
    "convert_rate": operation("The same real time at another frame rate, rounded to the nearest frame",
                              TIMECODE_PROPERTIES, ("fps", "values", "drop_frame", "to_fps"), ("values",)),
}
TIMECODE_SCHEMA = object_schema(TIMECODE_PROPERTIES, ("values",))

# --------------------------------------------------------------------------- film_screenplay
SCRIPT_PROPERTIES = {
    "path": {"type": "string", "description": "Screenplay file: .fdx (Final Draft) or Fountain (.fountain or any "
                                              "other plain-text file), up to 8 MB"},
    "text": {"type": "string", "description": "The screenplay as text (Fountain, or Final Draft XML), instead of "
                                              "path"},
}
SCREENPLAY_DESCRIPTION = (
    "Reads a screenplay (Fountain or Final Draft .fdx, a file or the text) and returns JSON computed by CarlEgid's "
    "code: outline (per scene: number, heading, INT/EXT, location, time of day, length in eighths of a page, "
    "speaking characters, first line), stats (page and runtime estimates, speeches and dialogue words per character, "
    "INT/EXT and day/night counts, locations by length), breakdown (speaking cast, characters named in the action, "
    "elements tagged in notes such as [[prop: knife; costume: red coat]], CAPITALISED words to check), dialogue "
    "(every speech in order), scene (the Fountain text of one scene). Page length is an estimate by rule (55 lines "
    "of 12-point Courier per page); the runtime uses the one page = one minute convention. Reads only: to write "
    "files (Fountain / FDX, breakdown sheets, schedule, call sheet) use film_paperwork.")
SCREENPLAY_PROPERTIES = {
    "action": {"type": "string", "enum": ["outline", "stats", "breakdown", "dialogue", "scene"],
               "default": "outline", "description": "What to read (each action's arguments: find_tools "
                                                    "'film_screenplay <action>')"},
    **SCRIPT_PROPERTIES,
    "scene": {"type": "string", "description": "scene: the scene number as written in the script (e.g. '12A'), or "
                                               "its position from 1"},
}
_SCRIPT = ("path", "text")
SCREENPLAY_OPERATIONS = {
    "outline": operation("One row per scene", SCREENPLAY_PROPERTIES, _SCRIPT),
    "stats": operation("Page / runtime estimates, characters, INT/EXT, day/night, locations", SCREENPLAY_PROPERTIES,
                       _SCRIPT),
    "breakdown": operation("Per-scene breakdown and the elements with their scenes", SCREENPLAY_PROPERTIES, _SCRIPT),
    "dialogue": operation("Every speech in order: scene, character, text", SCREENPLAY_PROPERTIES, _SCRIPT),
    "scene": operation("The Fountain text of one scene", SCREENPLAY_PROPERTIES, (*_SCRIPT, "scene"), ("scene",)),
}
SCREENPLAY_SCHEMA = object_schema(SCREENPLAY_PROPERTIES)

# --------------------------------------------------------------------------- film_media
MEDIA_DESCRIPTION = (
    "Measures footage and sound with ffmpeg / ffprobe and CarlEgid's analysis code and returns JSON: probe (size, "
    "fps, duration, codecs, embedded timecode), cuts (shot boundaries), cut_stats (average shot length, median, cuts "
    "per minute, rhythm minute by minute), loudness (EBU R128 integrated LUFS, true peak, range), beats (tempo, beat "
    "and downbeat times, cuts snapped to beats), sync (multicam offsets from the sound), frame_stats (colour "
    "statistics of a frame or an image). Each action's arguments: find_tools 'film_media <action>'. The results are "
    "estimates of their method: cuts depend on the threshold (PySceneDetect when installed, else ffmpeg scdet; "
    "availability: see doctor / capability discovery), the tempo comes from an onset envelope with autocorrelation, "
    "sync from cross-correlated sound envelopes (with a confidence). Reads only: temporary frames go to the chat's "
    "scratch folder; ffmpeg runs in the task sandbox without network when one is available. To change a file: "
    "film_process; timelines: film_timeline.")
MEDIA_PROPERTIES = {
    "action": {"type": "string", "enum": ["probe", "cuts", "cut_stats", "loudness", "beats", "sync", "frame_stats"],
               "default": "probe", "description": "What to measure (each action's arguments: find_tools "
                                                  "'film_media <action>')"},
    "path": {"type": "string", "description": "The video or audio file (frame_stats: also an image .png, .jpg, "
                                              ".tif, .webp, .bmp; sync: the reference recording)"},
    "threshold": {"type": "number", "minimum": 0,
                  "description": "cuts / cut_stats: detection threshold; PySceneDetect ContentDetector score (0 or "
                                 "omitted: 27) or ffmpeg scdet percent (0 or omitted: 10): lower finds more cuts"},
    "target_lufs": {"type": "number", "description": "loudness: a target in LUFS (e.g. -23 EBU R128, -24 ATSC, -14 "
                                                     "web): the result adds the gain needed to reach it"},
    "music": {"type": "string", "description": "beats: the music file (when omitted: path)"},
    "cuts": {"type": "array", "items": {"type": "number"},
             "description": "Cut times in seconds; cut_stats: used instead of detecting the cuts; beats: snapped to "
                            "the nearest beat"},
    "every_beats": {"type": "integer", "description": "beats: also list a cut point every N beats (0 or omitted: "
                                                       "none; a negative N counts as 1)"},
    "beats_per_bar": {"type": "integer", "default": 4,
                      "description": "beats: beats per bar, for the downbeats (0 counts as 4, a negative value as "
                                     "1)"},
    "others": {"type": "array", "items": {"type": "string"}, "description": "sync: the other recordings of the same "
                                                                            "event (up to 16 are read)"},
    "max_offset_s": {"type": "number", "minimum": 0, "default": 600,
                     "description": "sync: the largest offset searched, in seconds (0 counts as 600)"},
    "time_s": {"type": "number", "default": 0,
               "description": "frame_stats: the time of the frame in a video, in seconds (a negative time counts "
                              "as 0)"},
}
MEDIA_OPERATIONS = {
    "probe": operation("Container, duration, size, streams, fps, codecs, colour tags, timecode (ffprobe)",
                       MEDIA_PROPERTIES, ("path",), ("path",)),
    "cuts": operation("Cut times (up to 2000 listed) and the method used", MEDIA_PROPERTIES, ("path", "threshold"),
                      ("path",)),
    "cut_stats": operation("Shot lengths statistics from the given or detected cuts", MEDIA_PROPERTIES,
                           ("path", "cuts", "threshold"), ("path",)),
    "loudness": operation("Integrated loudness, true peak, loudness range (ffmpeg loudnorm measurement)",
                          MEDIA_PROPERTIES, ("path", "target_lufs"), ("path",)),
    "beats": operation("Tempo, beats and downbeats of the music (path or music); optional snapped cuts and cut "
                       "points; tracks are decoded up to 30 minutes ('complete' says whether all was read)",
                       MEDIA_PROPERTIES, ("path", "music", "cuts", "every_beats", "beats_per_bar")),
    "sync": operation("Offset of each other recording against path: delay it by offset_s to line it up",
                      MEDIA_PROPERTIES, ("path", "others", "max_offset_s"), ("path", "others")),
    "frame_stats": operation("Mean / spread / percentiles of RGB, luma, clipped and crushed share, colour cast",
                             MEDIA_PROPERTIES, ("path", "time_s"), ("path",)),
}
MEDIA_SCHEMA = object_schema(MEDIA_PROPERTIES)
