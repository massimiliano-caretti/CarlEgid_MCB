"""
Input schemas, operation catalogues and MCP annotations of the cameras tools (tools.py): the contract the strict
argument check applies (engine/tools/framework/arguments.py), kept apart so tools.py holds only the behaviour.

Every statement here mirrors what tools.py and the modules it calls do (archive.py, store.py, onvif.py, blink.py,
watch.py); a default here is the value the code applies when the argument is absent.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

# --------------------------------------------------------------------------- #
# Shared properties
# --------------------------------------------------------------------------- #

CAMERA = {"type": "string", "description": "Name or id of a camera added to CarlEgid (see camera_list)"}
SINCE = {"type": "string", "description": "Start of the time range: ISO date (YYYY-MM-DD) or date-time; a time "
                                          "without offset is local time"}
UNTIL = {"type": "string", "description": "End of the time range: ISO date or date-time; a bare date includes that "
                                          "whole day"}
ARCHIVE_CAMERA = {"type": "string", "description": "Only the items of this camera: name or id from camera_list (a name "
                                                   "that is not a configured camera matches the items' camera label "
                                                   "as written, e.g. 'blink')"}
ITEM_ID = {"type": "string", "description": "Id of a camera archive item (shown as [id ...] by camera_events and the "
                                            "capture tools)"}


def _object(properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


# --------------------------------------------------------------------------- #
# Main loop: local reads
# --------------------------------------------------------------------------- #

LIST_SCHEMA = _object({})

EVENTS_SCHEMA = _object({
    "text": {"type": "string", "description": "Words that must all appear (case-insensitive) in the item's "
                                              "description, subjects, camera or kind, e.g. 'courier'"},
    "camera": ARCHIVE_CAMERA,
    "kind": {"type": "string", "enum": ["snapshot", "clip", "motion", "event"],
             "description": "Only items of this kind ('motion' = snapshots taken by camera_watch)"},
    "since": SINCE, "until": UNTIL,
    "relevant_only": {"type": "boolean", "default": False,
                      "description": "Leave out the items the local vision analysis judged a false alarm"},
    "limit": {"type": "integer", "default": 30,
              "description": "Maximum number of items returned (0: 30; a negative value counts as 1)"}})

READ_ONLY_LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

# --------------------------------------------------------------------------- #
# RTSP / ONVIF
# --------------------------------------------------------------------------- #

DISCOVER_SCHEMA = _object({})
DISCOVER_ANNOTATIONS = ToolAnnotations(read_only_hint=True, open_world_hint=True)

_CONFIGURE_NAME = {"type": "string", "description": "Camera name; its id is the name in lower case with dashes "
                                                    "('Front door' -> front-door). An existing name is updated"}
_CONFIGURE_ADD = {
    "rtsp_url": {"type": "string", "description": "Stream URL: rtsp://, rtsps://, http:// or https://. Credentials "
                                                  "written in it (user:pass@) are moved to the secret store"},
    "onvif_url": {"type": "string", "description": "ONVIF device service on the local network, "
                                                   "http://host[:port]/onvif/device_service. Without rtsp_url the "
                                                   "camera is asked for its stream address"},
    "username": {"type": "string", "description": "Camera user name, kept in CarlEgid's secret store"},
    "password": {"type": "string", "description": "Camera password, kept in the secret store with username (saved "
                                                  "only together with a user name)"},
    "ptz": {"type": "boolean", "description": "true: the camera can pan / tilt / zoom (also detected through ONVIF; "
                                              "once set it stays on)"},
    "place": {"type": "string", "description": "Where the camera is, e.g. 'garden'"}}
CONFIGURE_OPERATIONS = {
    "add": OperationSpec("Add a camera or update the one with this name (needs rtsp_url or onvif_url the first time)",
                         _object(_CONFIGURE_ADD)),
    "remove": OperationSpec("Remove the camera from the list and forget its credentials (archived media stay)",
                            _object({})),
}
CONFIGURE_SCHEMA = _object({
    "action": {"type": "string", "enum": list(CONFIGURE_OPERATIONS), "default": "add",
               "description": "add (or update) / remove"},
    "name": _CONFIGURE_NAME, **_CONFIGURE_ADD}, ("name",))
CONFIGURE_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True,
                                        open_world_hint=True)

SNAPSHOT_SCHEMA = _object({
    "camera": {"type": "string", "description": "Name or id of a camera added to CarlEgid, or a camera name of an "
                                                "available camera module (see camera_list)"},
    "format": {"type": "string", "enum": ["jpg", "png"], "default": "jpg", "description": "Image format"}},
    ("camera",))

CLIP_SCHEMA = _object({
    "camera": CAMERA,
    "seconds": {"type": "number", "minimum": 0, "default": 10,
                "description": "Length in seconds (0: 10), at most the cameras.clip_max_seconds setting (60 unless "
                               "changed); a longer clip is refused"},
    "format": {"type": "string", "enum": ["mp4", "mkv"], "default": "mp4", "description": "Container of the clip"}},
    ("camera",))

CAPTURE_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=True)

MOTION_SCHEMA = _object({
    "camera": CAMERA,
    "method": {"type": "string", "enum": ["frames", "onvif"], "default": "frames",
               "description": "frames: local frame difference of the RTSP stream (ffmpeg); onvif: the camera's own "
                              "motion events (needs its ONVIF address)"},
    "seconds": {"type": "number", "default": 3, "description": "How long to watch, in seconds (clamped to 1-30)"}},
    ("camera",))
MOTION_ANNOTATIONS = ToolAnnotations(read_only_hint=True, open_world_hint=True)

ANALYZE_SCHEMA = _object({
    "item_ids": {"type": "array", "items": {"type": "string"},
                 "description": "Archive item ids (the first file of each item is analysed)"},
    "path": {"type": "string", "description": "An image (.jpg, .jpeg, .png) or clip (.mp4, .mkv, .mov) file"},
    "camera": {"type": "string", "description": "With since / until, or alone: analyse that camera's archive items "
                                                "not analysed yet (an unknown name means every camera)"},
    "since": {**SINCE, "description": SINCE["description"] + "; selects the archive items not analysed yet"},
    "until": UNTIL,
    "focus": {"type": "string", "description": "What to look for, e.g. 'the courier', 'did the cat go out'"}})
ANALYZE_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)

PTZ_SCHEMA = _object({
    "camera": CAMERA,
    "pan": {"type": "number", "default": 0, "description": "Pan speed -1 (left) .. 1 (right); clamped to -1..1"},
    "tilt": {"type": "number", "default": 0, "description": "Tilt speed -1 (down) .. 1 (up); clamped to -1..1"},
    "zoom": {"type": "number", "default": 0, "description": "Zoom speed -1 (out) .. 1 (in); clamped to -1..1"},
    "seconds": {"type": "number", "default": 0.5, "description": "Duration of the move in seconds (clamped to "
                                                                 "0.1-5), then the camera is stopped"},
    "preset": {"type": "string", "description": "ONVIF preset token to go to instead of a move"}}, ("camera",))
PTZ_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=True)

READ_EVENTS_SCHEMA = _object({"path": {"type": "string", "description": "An ONVIF event XML file (PullMessages "
                                                                        "answer, notification or saved log)"}},
                             ("path",))

# --------------------------------------------------------------------------- #
# Archive: export, retention, live view, notifications
# --------------------------------------------------------------------------- #

_EXPORT_FILTERS = {
    "camera": ARCHIVE_CAMERA, "since": SINCE, "until": UNTIL,
    "text": {"type": "string", "description": "Words that must all appear in the item's description, subjects, "
                                              "camera or kind"}}
_EXPORT_ITEM = {"item_id": ITEM_ID}
EXPORT_OPERATIONS = {
    "csv": OperationSpec("The archive event log (filtered) as a CSV file", _object(_EXPORT_FILTERS)),
    "json": OperationSpec("The archive event log (filtered) as a JSON file", _object(_EXPORT_FILTERS)),
    "gif": OperationSpec("An animated GIF of an archived clip (ffmpeg)", _object(_EXPORT_ITEM, ("item_id",))),
    "jpeg": OperationSpec("A JPEG frame of an archived clip (at `second`) or snapshot (ffmpeg)", _object({
        **_EXPORT_ITEM, "second": {"type": "number", "default": 0,
                                   "description": "Position of the frame in a clip, in seconds (a negative value "
                                                  "counts as 0)"}}, ("item_id",))),
    "mp4": OperationSpec("A copy of an archived MP4 clip", _object(_EXPORT_ITEM, ("item_id",))),
}
EXPORT_SCHEMA = _object({
    "format": {"type": "string", "enum": list(EXPORT_OPERATIONS), "default": "csv",
               "description": "csv / json: the event log; gif / jpeg / mp4: one archived item (item_id)"},
    **_EXPORT_ITEM, "second": EXPORT_OPERATIONS["jpeg"].args["properties"]["second"], **_EXPORT_FILTERS})
EXPORT_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=False)

CLEANUP_SCHEMA = _object({"apply": {"type": "boolean", "default": False,
                                    "description": "false: only list the expired items; true: move their files to "
                                                   "CarlEgid's trash (after the user agreed)"}})
# apply=true takes the files out of the archive (restorable from the trash until it is purged): flagged destructive
CLEANUP_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True,
                                      open_world_hint=False)

LIVE_SCHEMA = _object({"camera": CAMERA}, ("camera",))

NOTIFY_SCHEMA = _object({
    "text": {"type": "string", "minLength": 1, "description": "The notification sentence (whitespace collapsed, cut "
                                                             "to 300 characters)"},
    "item_id": {**ITEM_ID, "description": "With channel: the archive item whose photo (JPEG / PNG) is sent along, when "
                                          "the channel can send files"},
    "channel": {"type": "string", "description": "A paired messaging channel, e.g. 'telegram'; without it the "
                                                 "notification goes to CarlEgid's notifications and Web Push"}},
    ("text",))
NOTIFY_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=True)

# --------------------------------------------------------------------------- #
# Blink
# --------------------------------------------------------------------------- #

_BLINK_EMAIL = {"type": "string", "description": "Blink account e-mail (when absent: the one saved as a secret)"}
_BLINK_CODE = {"type": "string", "description": "The 2FA code Blink sent by e-mail / SMS"}
BLINK_LOGIN_OPERATIONS = {
    "login": OperationSpec("Log in with the e-mail and the password saved as secrets; Blink may answer with a 2FA "
                           "code to verify", _object({"email": _BLINK_EMAIL})),
    "verify": OperationSpec("Send the 2FA code of the pending login", _object({"code": _BLINK_CODE}, ("code",))),
    "logout": OperationSpec("Forget the saved Blink login tokens on this computer", _object({})),
}
BLINK_LOGIN_SCHEMA = _object({
    "action": {"type": "string", "enum": list(BLINK_LOGIN_OPERATIONS), "default": "login",
               "description": "login, then verify with the code, or logout"},
    "email": _BLINK_EMAIL, "code": _BLINK_CODE})
BLINK_LOGIN_ANNOTATIONS = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)

BLINK_STATUS_SCHEMA = _object({})
BLINK_STATUS_ANNOTATIONS = ToolAnnotations(read_only_hint=True, open_world_hint=True)

BLINK_ARM_SCHEMA = _object({
    "target": {"type": "string", "enum": ["system", "camera"], "default": "system",
               "description": "system: sync modules (arm / disarm); camera: one camera's motion detection"},
    "name": {"type": "string", "description": "system: the sync module name (absent: every sync module); camera: the "
                                              "Blink camera name (needed). Case-insensitive"},
    "armed": {"type": "boolean", "description": "true = arm, false = disarm"}}, ("armed",))
BLINK_ARM_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                        open_world_hint=True)

BLINK_SNAPSHOT_SCHEMA = _object({"camera": {"type": "string", "description": "Blink camera name (case-insensitive; "
                                                                            "names: blink_status)"}}, ("camera",))

BLINK_CLIPS_SCHEMA = _object({
    "since": {"type": "string", "description": "ISO date or date-time of the oldest clip (absent: the last 24 hours)"},
    "camera": {"type": "string", "default": "all", "description": "Blink camera name, or 'all'"},
    "limit": {"type": "integer", "default": 10,
              "description": "Pages of Blink's clip list to read (blinkpy's page limit, about 25 clips per page; 0: "
                             "10, a negative value counts as 1)"}})

# --------------------------------------------------------------------------- #
# Unattended watch
# --------------------------------------------------------------------------- #

_WATCH_START = {
    "cameras": {"type": "array", "items": {"type": "string"},
                "description": "Names or ids of the cameras to watch (absent: every camera with an RTSP URL)"},
    "hours": {"type": "number", "default": 8, "description": "Duration in hours, at most the cameras.watch_max_hours "
                                                             "setting (12 unless changed)"},
    "interval_s": {"type": "number", "default": 30, "description": "Seconds between checks (raised to the "
                                                                   "cameras.watch_min_interval_s setting, 15 unless "
                                                                   "changed)"}}
_WATCH_ID = {"type": "string", "description": "Id of the watch to stop (camera_watch status lists them)"}
WATCH_OPERATIONS = {
    "start": OperationSpec("Start a watch (asks the user's confirmation)", _object(_WATCH_START)),
    "status": OperationSpec("List the watches of this CarlEgid run with their counters", _object({})),
    "stop": OperationSpec("Stop a watch", _object({"id": _WATCH_ID}, ("id",))),
}
WATCH_SCHEMA = _object({
    "action": {"type": "string", "enum": list(WATCH_OPERATIONS), "description": "start / status / stop"},
    **_WATCH_START, "id": _WATCH_ID}, ("action",))
WATCH_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                    open_world_hint=True)
