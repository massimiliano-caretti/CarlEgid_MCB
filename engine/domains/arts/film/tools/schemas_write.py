"""
The model-facing definitions of film_paperwork and film_timeline (they write NEW files in the chat's outputs
folder): descriptions, input schemas, flat operation catalogues and annotations. Every statement is checked against
engine/domains/arts/film/tools/{paperwork,timeline}.py and the modules they call (screenplay, production, timeline,
roughcut).
"""

from __future__ import annotations

from engine.domains.arts.film.tools.schemas_read import (
    SCRIPT_PROPERTIES, TIME_TEXT, object_schema, operation, pick,
)
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

# New files under names that replace nothing (unique_output); no network.
WRITE_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                    open_world_hint=False)
TEXT = {"type": "string"}
NUMBER_OR_TEXT = {"anyOf": [{"type": "number"}, {"type": "string"}]}

# --------------------------------------------------------------------------- film_paperwork
SHOT = object_schema({
    "scene": {**TEXT, "description": "Scene number"},
    "shot": {**TEXT, "description": "Shot name (when omitted: 1A, 1B... within the scene)"},
    "size": {**TEXT, "description": "Shot size, e.g. WS, MS, MCU, CU, ECU, OTS, POV, INSERT (others are kept with a "
                                    "warning)"},
    "angle": {**TEXT, "description": "Camera angle, free text"},
    "lens_mm": {**NUMBER_OR_TEXT, "description": "Focal length in mm"},
    "movement": {**TEXT, "default": "STATIC", "description": "Camera move, e.g. STATIC, PAN, TILT, DOLLY, "
                                                             "HANDHELD, STEADICAM, CRANE (others kept with a warning)"},
    "description": {**TEXT, "description": "What the shot shows"},
    "duration_s": {**NUMBER_OR_TEXT, "description": "Duration in seconds, or 'mm:ss'"},
    "setup": {**TEXT, "description": "Camera setup label (shots sharing it count as one setup)"},
    "notes": {**TEXT, "description": "Notes"},
})
INFO = object_schema({
    "production": {**TEXT, "description": "Production title (from the screenplay when given)"},
    "day": {"type": "integer", "description": "Shooting day number"},
    "date": {**TEXT, "description": "Date of the day (from the schedule when start_date is given)"},
    **{key: {**TEXT, "description": text} for key, text in (
        ("crew_call", "Crew call time"), ("shooting_call", "Shooting call time"),
        ("location", "Location(s) (from the schedule day when omitted)"), ("parking", "Parking / base"),
        ("hospital", "Nearest hospital"), ("weather", "Weather"), ("sunrise", "Sunrise time"),
        ("sunset", "Sunset time"), ("director", "Director"), ("contact", "Producer / AD contact"))},
    "cast_calls": {"type": "object", "additionalProperties": {"type": "string"},
                   "description": "Call time per cast member: {name: time}"},
    "crew_calls": {"type": "object", "additionalProperties": {"type": "string"},
                   "description": "Call time per crew role: {role: time}"},
    "notes": {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
              "description": "Notes / safety lines"},
})
BUDGET_LINE = object_schema({
    "category": {**TEXT, "default": "other", "description": "Budget category (lines are subtotalled by it)"},
    "item": {**TEXT, "description": "What it is"},
    "quantity": {"type": "number", "default": 1, "description": "How many"},
    "units": {"type": "number", "default": 1, "description": "How many units each (days, weeks...)"},
    "unit_name": {**TEXT, "description": "The unit's name, e.g. 'day'"},
    "rate": {"type": "number", "default": 0, "description": "Price per unit, in the budget's currency"},
})
TAKE_RECORD = object_schema({
    "scene": {**TEXT, "description": "Scene"},
    "shot": {**TEXT, "description": "Shot"},
    "take": {**TEXT, "description": "Take number"},
    "camera": {**TEXT, "description": "Camera"},
    "tc_in": {**NUMBER_OR_TEXT, "description": "In point: " + TIME_TEXT},
    "tc_out": {**NUMBER_OR_TEXT, "description": "Out point, same notation (with tc_in: the duration)"},
    "circled": {"type": "boolean", "default": False, "description": "A circled (printed) take"},
    "sound_roll": {**TEXT, "description": "Sound roll"},
    "notes": {**TEXT, "description": "Notes"},
})
FRAME = object_schema({
    "image": {**TEXT, "description": "Picture file of the frame (when omitted: an empty box)"},
    "shot": {**TEXT, "description": "Shot name"},
    "size": {**TEXT, "description": "Shot size"},
    "movement": {**TEXT, "description": "Camera move"},
    "duration_s": {"type": "number", "description": "Duration in seconds"},
    "caption": {**TEXT, "description": "Caption under the frame"},
})
PAPERWORK_DESCRIPTION = (
    "Writes film paperwork as NEW files in the chat's outputs folder (names that replace nothing) and returns the "
    "computed data as JSON: write_script (Fountain text -> .fountain + .fdx), convert_script (Fountain <-> Final "
    "Draft .fdx), breakdown (CSV + Markdown), shot_list (CSV + Markdown, durations per scene and total), schedule "
    "(a stripboard from the screenplay: CSV + Markdown), call_sheet (Markdown + PDF; what is not given is written "
    "TBD), budget (CSV + Markdown: quantity x units x rate, subtotals, contingency), take_log (CSV), storyboard (PDF "
    "of the given pictures and shot data; make the pictures first, e.g. with generate_image). Each action's "
    "arguments: find_tools 'film_paperwork <action>'. Every number is computed by CarlEgid's code from the "
    "screenplay and the data given; page lengths are estimates by rule. Offline. To read a screenplay without "
    "writing files: film_screenplay.")
PAPERWORK_PROPERTIES = {
    "action": {"type": "string", "enum": ["write_script", "convert_script", "breakdown", "shot_list", "schedule",
                                          "call_sheet", "budget", "take_log", "storyboard"],
               "description": "What to write (each action's arguments: find_tools 'film_paperwork <action>')"},
    **SCRIPT_PROPERTIES,
    "to": {"type": "string", "enum": ["fountain", "fdx"], "description": "convert_script: the target format (when "
                                                                         "omitted: fountain for a .fdx file, else fdx)"},
    "title": {**TEXT, "description": "File name stem when filename is omitted; storyboard: the page title"},
    "filename": {**TEXT, "description": "Stem of the files written (letters, digits, '-' and '_' kept; a number is "
                                        "added when the name exists)"},
    "shots": {"type": "array", "items": SHOT, "description": "shot_list: the shots (up to 2000)"},
    "max_pages_per_day": {"type": "number", "default": 5,
                          "description": "schedule / call_sheet: pages shot per day at most (a scene is never split; "
                                         "0 counts as 5, at least 1/8 page)"},
    "start_date": {"type": "string", "format": "date", "description": "schedule / call_sheet: first shooting day, "
                                                                      "YYYY-MM-DD (gives a date to every day)"},
    "work_days": {"type": "array", "items": {"type": "integer"}, "default": [0, 1, 2, 3, 4],
                  "description": "schedule / call_sheet: weekdays that are shooting days, 0 = Monday ... 6 = Sunday "
                                 "(values outside 0-6 are ignored; none left: Monday-Friday)"},
    "order": {"type": "string", "enum": ["location", "script"], "default": "location",
              "description": "schedule / call_sheet: location = grouped by location, day before night, exteriors "
                             "first; script = script order"},
    "day": {"type": "integer", "description": "call_sheet: the schedule day to print (0 or omitted: info.day, else "
                                           "1; a day not in the schedule prints the sheet without its scenes)"},
    "info": {**INFO, "description": "call_sheet: the day's data; whatever is missing is written TBD"},
    "lines": {"type": "array", "items": BUDGET_LINE, "description": "budget: the lines (up to 2000)"},
    "contingency_pct": {"type": "number", "default": 10, "description": "budget: contingency in percent of the "
                                                                        "subtotal"},
    "currency": {**TEXT, "default": "EUR", "description": "budget: the currency label (no conversion)"},
    "takes": {"type": "array", "items": TAKE_RECORD, "description": "take_log: the takes (the first 2000 are "
                                                                    "logged)"},
    "fps": {**TEXT, "default": "25", "description": "take_log: frame rate of the timecodes, e.g. 23.976, 25, 29.97"},
    "frames": {"type": "array", "items": FRAME, "description": "storyboard: the frames in order (up to 400)"},
    "columns": {"type": "integer", "default": 2,
                "description": "storyboard: frames per row, clamped to 1-4 (0 counts as 2)"},
    "rows": {"type": "integer", "default": 3, "description": "storyboard: rows per page, clamped to 1-4 (0 counts as "
                                                            "3)"},
}
_NAMES = ("filename", "title")
_SCRIPT = ("path", "text")
_PLAN = ("max_pages_per_day", "start_date", "work_days", "order")
PAPERWORK_OPERATIONS = {
    "write_script": OperationSpec("Fountain text written as .fountain and .fdx, with scene count and stats",
                                  object_schema({"text": {**TEXT, "description": "The screenplay in Fountain"},
                                                 **pick(PAPERWORK_PROPERTIES, *_NAMES)}, ("text",))),
    "convert_script": operation("A screenplay written in the other format (.fountain <-> .fdx)", PAPERWORK_PROPERTIES,
                                (*_SCRIPT, "to", *_NAMES)),
    "breakdown": operation("Breakdown sheets per scene (CSV + Markdown) and the elements with their scenes",
                           PAPERWORK_PROPERTIES, (*_SCRIPT, *_NAMES)),
    "shot_list": operation("Shot list (CSV + Markdown) with size / move warnings, totals per scene, setups",
                           PAPERWORK_PROPERTIES, ("shots", *_NAMES), ("shots",)),
    "schedule": operation("Stripboard: scenes packed into shooting days, cast days, company moves",
                          PAPERWORK_PROPERTIES, (*_SCRIPT, *_PLAN, *_NAMES)),
    "call_sheet": operation("One shooting day as Markdown + PDF (with a screenplay: its schedule day)",
                            PAPERWORK_PROPERTIES, ("info", "day", *_SCRIPT, *_PLAN, *_NAMES)),
    "budget": operation("Budget lines, subtotals per category, contingency, total (CSV + Markdown)",
                        PAPERWORK_PROPERTIES, ("lines", "contingency_pct", "currency", *_NAMES), ("lines",)),
    "take_log": operation("Take log CSV with durations from the timecodes, circled takes per shot",
                          PAPERWORK_PROPERTIES, ("takes", "fps", *_NAMES), ("takes",)),
    "storyboard": operation("Landscape A4 storyboard PDF, columns x rows frames per page", PAPERWORK_PROPERTIES,
                            ("frames", "columns", "rows", *_NAMES), ("frames",)),
}
PAPERWORK_SCHEMA = object_schema(PAPERWORK_PROPERTIES, ("action",))

# --------------------------------------------------------------------------- film_timeline
FORMATS = ["edl", "fcpxml", "xmeml", "otio", "mlt", "aaf"]
CLIP = object_schema({
    "source": {**TEXT, "description": "The media file"},
    "in": {**NUMBER_OR_TEXT, "default": 0, "description": "Source in point: " + TIME_TEXT},
    "out": {**NUMBER_OR_TEXT, "description": "Source out point, same notation (or give duration)"},
    "duration": {**NUMBER_OR_TEXT, "description": "Length instead of out, same notation"},
    "track": {**TEXT, "default": "V1", "description": "Track: V1, V2... or A1, A2..."},
    "record_in": {**NUMBER_OR_TEXT, "description": "Position on the timeline (from its start), same notation; when "
                                                   "omitted: after the previous clip of the track"},
    "name": {**TEXT, "description": "Clip name"},
    "reel": {**TEXT, "description": "Reel / tape name (EDL)"},
    "audio": {"type": "boolean", "default": True, "description": "The clip carries its sound"},
}, ("source",))
TAKE = object_schema({
    "transcript": {**TEXT, "description": "The take's transcript with times: .json from speakers, or .srt / .vtt"},
    "media": {**TEXT, "description": "The take's media file (when omitted: the one the transcript names)"},
    "label": {**TEXT, "description": "Take label (when omitted: the media file name)"},
    "circled": {"type": "boolean", "default": False, "description": "A circled take wins ties"},
}, ("transcript",))
TIMELINE_DESCRIPTION = (
    "Edit timelines as files for the user's editor, written as NEW files in the chat's outputs folder: export (clips "
    "-> timeline files), convert (a timeline file .edl / .otio / .fcpxml / .mlt / .kdenlive -> other formats), "
    "inspect (clips and overlaps of a timeline file; writes nothing), rough_cut (screenplay + transcribed takes -> "
    "the best take per dialogue line, laid out in script order), render (clips or a timeline file -> MP4). Formats: "
    "EDL CMX3600, FCPXML, Premiere XML (xmeml, written only), OTIO, MLT (Shotcut / Kdenlive), AAF (through "
    "OpenTimelineIO and its AAF adapter when installed; availability: see doctor / capability discovery). Each "
    "action's arguments: find_tools 'film_timeline <action>'. Cuts only: transitions, effects and grading are left "
    "to the editor. The rough cut matches words (difflib), so check its choices. Renders use ffmpeg (H.264 CRF 18, "
    "AAC) or MLT melt when installed, in the task sandbox when one is available. Offline. Timecode arithmetic alone: "
    "film_timecode; transcripts: speakers / transcribe_audio.")
TIMELINE_PROPERTIES = {
    "action": {"type": "string", "enum": ["export", "convert", "inspect", "rough_cut", "render"],
               "description": "What to do (each action's arguments: find_tools 'film_timeline <action>')"},
    "clips": {"type": "array", "items": CLIP, "description": "export / render: the clips (up to 5000; clips on one "
                                                             "track may not overlap)"},
    "path": {**TEXT, "description": "convert / inspect / render: a timeline file (.edl, .otio, .fcpxml, .mlt, "
                                    ".kdenlive)"},
    "formats": {"type": "array", "items": {"type": "string", "enum": FORMATS}, "default": ["otio", "fcpxml", "edl"],
                "description": "Timeline formats to write"},
    "fps": {**TEXT, "description": "Frame rate, e.g. 23.976, 25, 29.97, '30000/1001'; needed to read an EDL; when "
                                   "omitted: the first media file's rate, else 25"},
    "drop_frame": {"type": "boolean", "default": False, "description": "export / render: drop-frame timecode "
                                                                       "(29.97 / 59.94 only)"},
    "start": {**TEXT, "default": "01:00:00:00", "description": "export / render: timecode of the timeline's start"},
    "width": {"type": "integer", "minimum": 0, "description": "Frame width in pixels (with height; 0 or omitted: the "
                                                              "first media file's, else 1920)"},
    "height": {"type": "integer", "minimum": 0, "description": "Frame height in pixels (with width; 0 or omitted: the "
                                                               "first media file's, else 1080)"},
    "name": {**TEXT, "description": "Timeline name and stem of the files written"},
    "script": {**TEXT, "description": "rough_cut: the screenplay file (.fountain or .fdx)"},
    "takes": {"type": "array", "items": TAKE, "description": "rough_cut: the takes with their transcripts"},
    "threshold": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.6,
                  "description": "rough_cut: lowest word-match score (0-1) that accepts a take for a line (0 counts "
                                 "as 0.6)"},
    "pre_roll_s": {"type": "number", "minimum": 0, "default": 0.25,
                   "description": "rough_cut: seconds kept before each line"},
    "post_roll_s": {"type": "number", "minimum": 0, "default": 0.4,
                    "description": "rough_cut: seconds kept after each line"},
    "render": {"type": "boolean", "default": False, "description": "export / convert / rough_cut: also render an MP4"},
    "engine": {"type": "string", "enum": ["ffmpeg", "melt"], "default": "ffmpeg",
               "description": "Renderer: ffmpeg, or melt (MLT, when installed)"},
}
_CLIPS = ("clips", "fps", "drop_frame", "start", "width", "height", "name")
_OUT = ("formats", "render", "engine")
TIMELINE_OPERATIONS = {
    "export": operation("Timeline files from clips, with a summary and the editors found here", TIMELINE_PROPERTIES,
                        (*_CLIPS, *_OUT), ("clips",)),
    "convert": operation("A timeline file written in other formats", TIMELINE_PROPERTIES,
                         ("path", "fps", *_OUT), ("path",)),
    "inspect": operation("Summary, clips and overlaps of a timeline file (writes nothing)", TIMELINE_PROPERTIES,
                         ("path", "fps"), ("path",)),
    "rough_cut": operation("Best take per dialogue line in script order, as timeline files; lines not covered are "
                           "listed", TIMELINE_PROPERTIES,
                           ("script", "takes", "threshold", "pre_roll_s", "post_roll_s", "fps", "width", "height",
                            "name", *_OUT), ("script", "takes")),
    "render": operation("An MP4 of a timeline file (path) or of clips", TIMELINE_PROPERTIES,
                        ("path", *_CLIPS, "engine")),
}
TIMELINE_SCHEMA = object_schema(TIMELINE_PROPERTIES, ("action",))
