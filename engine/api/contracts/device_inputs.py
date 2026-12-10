"""
Response contracts of the user's devices: camera mode, Web Push, Home Assistant, the security cameras, home safety
and the voice commands (engine/api/routes/devices/{camera_mode,push,homeassistant,security_cameras,
speech}.py; the live view and the synthesised audio are streams / files).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class CameraSettings(Contract):
    """interface.camera_* (engine/core/settings/root.py)."""

    keep_frames: bool
    frame_max_px: int
    thumbnail_px: int
    commentary_min_interval_s: int
    commentary_inactivity_s: int
    screen_frame_max_px: int
    highlight_boxes: bool


class HighlightBoxes(Contract):
    boxes: list[dict[str, Any]]          # empty when the model gave nothing valid


class PushKey(Contract):
    key: str | None                      # the VAPID key; null when push is not available
    available: bool
    backend: str | None
    devices: int


class PushSubscribed(Contract):
    ok: bool
    devices: int


class PushUnsubscribed(Contract):
    ok: bool


class PushTested(Contract):
    delivered: int


class HomeAssistantConnection(Contract):
    """The Home Assistant connection, never the token (engine/domains/everyday/homeassistant/config.py)."""

    url: str
    verify_tls: bool
    local: bool | None                   # null without an address
    token_set: bool
    network_users: dict[str, dict[str, Any]]


class SecurityCameras(Contract):
    cameras: list[dict[str, Any]]        # public(): no secret, credentials stored | none
    live: bool                           # FFmpeg found: the live view works
    blink: dict[str, Any]                # ready (blinkpy + a saved login, nothing contacted), allowed (a stored OK)
    sessions: list[dict[str, Any]]       # the live sessions running (CameraLiveSession)


class BlinkCameras(Contract):
    """What Blink answered (engine/domains/everyday/cameras/blink.py status()): never a token."""

    sync_modules: list[dict[str, Any]]
    cameras: list[dict[str, Any]]


class BlinkUsbClips(Contract):
    """The clips on a Sync Module 2's USB drive, newest first (engine/domains/everyday/cameras/blink_usb.py)."""

    clips: list[dict[str, Any]]          # id, camera, time, size, sync_module, archived
    total: int


class BlinkUsbOutcome(Contract):
    done: list[dict[str, Any]]           # {"id"[, "item_id": the archive item]}
    kept: list[int]                      # delete: never downloaded into the archive, so left on the drive
    missing: list[int]                   # not on the USB drive
    problems: list[str]


class CameraLiveSession(Contract):
    """A live session with its HLS output (engine/domains/everyday/cameras/hls.py)."""

    id: str
    camera: str
    source: str                          # rtsp | blink
    seconds_left: int
    ready: bool                          # the first playlist is written
    playlist: str                        # the HLS playlist (owner only)
    mjpeg: str                           # the same session as MJPEG, for a browser without HLS


class CameraLiveStopped(Contract):
    stopped: bool                        # false: no such session (it had already ended)


class SpeechModelDownload(Contract):
    ok: bool
    downloaded: bool                     # false: it was already on disk


class SpeechOverride(Contract):
    speech_override: dict[str, Any]      # the chat's voice override after the command ({} after a reset)


class SpeechTempo(Contract):
    tempo: float                         # the reading pace chosen by this user, 0.5-2.0 (1 = natural; voice_tempo.py)
