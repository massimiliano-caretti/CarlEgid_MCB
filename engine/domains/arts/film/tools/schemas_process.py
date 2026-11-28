"""
The model-facing definition of film_process (post-production on NEW files in the chat's outputs folder):
description, input schema, flat operation catalogue and annotations. Every statement is checked against
engine/domains/arts/film/tools/process.py and the modules it calls (processing, color, music.practice).
"""

from __future__ import annotations

from engine.domains.arts.film.processing import PRESETS, PROXIES
from engine.domains.arts.film.tools.schemas_read import object_schema, operation
from engine.domains.arts.film.tools.schemas_write import WRITE_ANNOTATIONS

PROCESS_ANNOTATIONS = WRITE_ANNOTATIONS
TEXT = {"type": "string"}

PROCESS_DESCRIPTION = (
    "Post-production that writes NEW files in the chat's outputs folder (the source is kept; names replace "
    "nothing): stabilise, chroma_key, apply_lut, convert_lut, match_colour, grade_lut, slow_motion, proxy, deliver "
    "(platform / broadcast / master presets with loudness to the preset's target), titles (overlay or rolling "
    "credits), dialogue_cleanup, duck_music, loudness (two-pass EBU R128 normalisation), dcp. Each action's "
    "arguments: find_tools 'film_process <action>'. Uses ffmpeg, in the task sandbox without network when one is "
    "available; some actions need optional programs when installed (ffmpeg with vid.stab, RIFE, MediaPipe, "
    "DCP-o-matic; availability: see doctor / capability discovery). Renders can take a long time. Colour matching "
    "and grades are approximations computed by CarlEgid's code (per-channel mean / spread transfer, simple grade "
    "curves): check them by eye. To measure without writing: film_media; timelines: film_timeline.")

PROCESS_PROPERTIES = {
    "action": {"type": "string", "enum": ["stabilise", "chroma_key", "apply_lut", "convert_lut", "match_colour",
                                          "grade_lut", "slow_motion", "proxy", "deliver", "titles",
                                          "dialogue_cleanup", "duck_music", "loudness", "dcp"],
               "description": "What to do (each action's arguments: find_tools 'film_process <action>')"},
    "path": {**TEXT, "description": "The source video (dialogue_cleanup / loudness / duck_music: also audio; "
                                    "convert_lut: the LUT when lut is omitted)"},
    "paths": {"type": "array", "items": TEXT, "description": "proxy: several sources (up to 200)"},
    "shakiness": {"type": "integer", "default": 5, "description": "stabilise: how shaky the footage is, 1-10 "
                                                                  "(clamped)"},
    "smoothing": {"type": "integer", "default": 30, "description": "stabilise: frames used to smooth the motion, "
                                                                   "1-200 (clamped)"},
    "zoom": {"type": "number", "default": 0, "description": "stabilise: zoom in percent; 0 = vid.stab's optimal "
                                                            "zoom against black borders"},
    "background": {**TEXT, "description": "chroma_key: the background picture or video"},
    "colour": {**TEXT, "default": "green", "description": "chroma_key: green, blue, or a hex colour like 0x00FF00"},
    "similarity": {"type": "number", "default": 0.12, "description": "chroma_key: colour similarity, 0.01-0.5 "
                                                                     "(clamped)"},
    "blend": {"type": "number", "default": 0.08, "description": "chroma_key: edge blend, up to 0.5 (clamped)"},
    "lut": {**TEXT, "description": "apply_lut / convert_lut: a 3D LUT file, .cube or .3dl"},
    "to": {"type": "string", "enum": ["cube", "3dl"], "description": "convert_lut: target format (when omitted: the "
                                                                     "other one)"},
    "time_s": {"type": "number", "default": 0,
               "description": "match_colour: time of the source frame, in seconds (a negative time counts as 0)"},
    "reference": {**TEXT, "description": "match_colour: the reference video or picture"},
    "reference_time_s": {"type": "number", "default": 0,
                         "description": "match_colour: time of the reference frame, in seconds (a negative time "
                                        "counts as 0)"},
    "apply": {"type": "boolean", "default": True, "description": "match_colour / grade_lut: also render the video "
                                                                 "through the new LUT (not for pictures)"},
    "exposure_stops": {"type": "number", "minimum": -4, "maximum": 4, "default": 0,
                       "description": "grade_lut: exposure change in stops"},
    "contrast": {"type": "number", "minimum": 0, "maximum": 3, "default": 1,
                 "description": "grade_lut: contrast factor around mid grey, 0.2-3 (0 counts as 1; a value between "
                                "0 and 0.2 is refused)"},
    "saturation": {"type": "number", "minimum": 0, "maximum": 3, "default": 1,
                   "description": "grade_lut: saturation factor (Rec.709 luma kept)"},
    "warmth": {"type": "number", "minimum": -1, "maximum": 1, "default": 0,
               "description": "grade_lut: -1 cooler ... +1 warmer"},
    "tint": {"type": "number", "minimum": -1, "maximum": 1, "default": 0,
             "description": "grade_lut: -1 greener ... +1 more magenta"},
    "name": {**TEXT, "description": "grade_lut without path: the LUT's file stem ('grade' when omitted); dcp: the "
                                    "DCP's name (the source file's stem when omitted)"},
    "speed": {"type": "number", "minimum": 0, "exclusiveMaximum": 1, "default": 0.5,
              "description": "slow_motion: playback speed from 0.05 to below 1, 0.5 = half speed (0 counts as 0.5; "
                             "a value between 0 and 0.05 is refused)"},
    "method": {"type": "string", "enum": ["interpolate", "repeat", "rife"], "default": "interpolate",
               "description": "slow_motion: interpolate = ffmpeg motion-compensated frames, repeat = repeated "
                              "frames, rife = RIFE neural interpolation (when installed; may ask for "
                              "confirmation when no sandbox is available; no sound)"},
    "keep_audio": {"type": "boolean", "default": False,
                   "description": "slow_motion (interpolate / repeat): keep the sound, time-stretched"},
    "kind": {"type": "string", "enum": list(PROXIES), "default": "h264_540p", "description": "proxy: the proxy "
                                                                                          "format"},
    "preset": {"type": "string", "enum": list(PRESETS), "default": "youtube_1080p",
               "description": "deliver: web presets normalise to -14 LUFS, tv_ebu_prores to -23, tv_atsc_prores to "
                              "-24; the master_* presets keep size and loudness"},
    "reframe": {"type": "string", "enum": ["centre", "face"], "default": "centre",
                "description": "deliver vertical_9x16 / square_1x1 / portrait_4x5 from wider footage: centre crop, "
                               "or face = a crop position per shot following the faces (MediaPipe when installed, "
                               "else centre)"},
    "text": {**TEXT, "description": "titles: the text (several lines allowed; cut at 20000 characters)"},
    "mode": {"type": "string", "enum": ["overlay", "roll"], "default": "overlay",
             "description": "titles: overlay = text between start_s and end_s; roll = credits rolling up from start_s"},
    "start_s": {"type": "number", "default": 0, "description": "titles: start time in seconds"},
    "end_s": {"type": "number", "minimum": 0, "description": "titles overlay: end time in seconds (when omitted: "
                                                           "to the end)"},
    "position": {"type": "string", "enum": ["lower_third", "centre", "center", "top"], "default": "lower_third",
                 "description": "titles overlay: where the text sits"},
    "font_size": {"type": "integer", "minimum": 0, "default": 0,
                  "description": "titles: font size in pixels; 0 = one eighteenth of the frame height"},
    "denoise": {"type": "string", "enum": ["off", "light", "medium", "strong"], "default": "medium",
                "description": "dialogue_cleanup: FFT noise reduction strength (an 80 Hz high-pass is applied too)"},
    "deess": {"type": "boolean", "default": False, "description": "dialogue_cleanup: add a de-esser"},
    "music": {**TEXT, "description": "duck_music: the music file (looped to the source's length)"},
    "music_db": {"type": "number", "default": -6, "description": "duck_music: music level change in dB before "
                                                                 "ducking"},
    "duck_db": {"type": "number", "default": 12,
                "description": "duck_music: ducking strength in dB (sets the compressor ratio duck_db / 1.5, "
                               "clamped to 2-20; 0 counts as 12)"},
    "target_lufs": {"type": "number", "default": -23, "description": "loudness: integrated loudness target in LUFS"},
    "true_peak": {"type": "number", "default": -1, "description": "loudness: true-peak ceiling in dBTP"},
}
PROCESS_OPERATIONS = {
    "stabilise": operation("Two-pass vid.stab stabilisation -> <name>_stabilised.mp4 (needs ffmpeg with vid.stab)",
                           PROCESS_PROPERTIES, ("path", "shakiness", "smoothing", "zoom"), ("path",)),
    "chroma_key": operation("Green / blue screen keyed over a background -> <name>_keyed.mp4", PROCESS_PROPERTIES,
                            ("path", "background", "colour", "similarity", "blend"), ("path", "background")),
    "apply_lut": operation("A LUT applied (tetrahedral) -> <name>_lut.mp4", PROCESS_PROPERTIES, ("path", "lut"),
                           ("path", "lut")),
    "convert_lut": operation("A .cube LUT written as .3dl or the reverse, with sample values", PROCESS_PROPERTIES,
                             ("lut", "path", "to")),
    "match_colour": operation("A .cube LUT moving the source frame's colours towards the reference frame's; "
                              "optionally rendered", PROCESS_PROPERTIES,
                              ("path", "reference", "time_s", "reference_time_s", "apply"), ("path", "reference")),
    "grade_lut": operation("A basic grade as a .cube LUT; with path (a video) also rendered", PROCESS_PROPERTIES,
                           ("path", "exposure_stops", "contrast", "saturation", "warmth", "tint", "apply", "name")),
    "slow_motion": operation("Slowed-down video at the source frame rate", PROCESS_PROPERTIES,
                             ("path", "speed", "method", "keep_audio"), ("path",)),
    "proxy": operation("Small edit-friendly copies (relink to the originals before the final export)",
                       PROCESS_PROPERTIES, ("path", "paths", "kind")),
    "deliver": operation("A delivery file for a preset, loudness measured before and after", PROCESS_PROPERTIES,
                         ("path", "preset", "reframe"), ("path",)),
    "titles": operation("Titles or rolling credits drawn over the video (ffmpeg drawtext)", PROCESS_PROPERTIES,
                        ("path", "text", "mode", "start_s", "end_s", "position", "font_size"), ("path", "text")),
    "dialogue_cleanup": operation("High-pass, noise reduction, optional de-esser; video copied", PROCESS_PROPERTIES,
                                  ("path", "denoise", "deess"), ("path",)),
    "duck_music": operation("Music mixed under the source's sound, lowered while it plays", PROCESS_PROPERTIES,
                            ("path", "music", "music_db", "duck_db"), ("path", "music")),
    "loudness": operation("Two-pass loudnorm to the target, loudness measured before and after", PROCESS_PROPERTIES,
                          ("path", "target_lufs", "true_peak"), ("path",)),
    "dcp": operation("A Digital Cinema Package folder made by DCP-o-matic (when installed)", PROCESS_PROPERTIES,
                     ("path", "name"), ("path",)),
}
PROCESS_SCHEMA = object_schema(PROCESS_PROPERTIES, ("action",))
