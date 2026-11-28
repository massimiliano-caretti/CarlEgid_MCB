"""
Response contracts of the user's devices: camera mode, Web Push, Home Assistant, the security cameras, home safety
and the voice commands (engine/api/routes/devices/{camera_mode,push,homeassistant,security_cameras,home_safety,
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


class SpeechModelDownload(Contract):
    ok: bool
    downloaded: bool                     # false: it was already on disk


class SpeechOverride(Contract):
    speech_override: dict[str, Any]      # the chat's voice override after the command ({} after a reset)


class SpeechTempo(Contract):
    tempo: float                         # her pace chosen by this user, 0.5-2.0 (1 = natural; voice_tempo.py)


class HomeSafetyState(Contract):
    """Home safety (engine/assistant/home_safety/monitor.py status): labels only, never a frame or a sound."""

    enabled: bool
    armed: bool
    away: bool                           # armed with the home empty: the intrusion sense reads only then (HS7)
    changed_at: float | None
    senses: list[dict[str, Any]]         # each source: built, switched on, ready, what it still needs
    alert_paths: list[dict[str, Any]]    # each path: its switch and its status (not_configured until HS12 / HS15)
    last_day: dict[str, int]             # decisions of the last 24 h by kind
    last: list[dict[str, Any]]           # the last decisions, newest first


class HomeSafetyAlert(Contract):
    """The test alert (alerts.py: a stub, nothing is sent)."""

    status: str
    sent: list[str]
    message: str
