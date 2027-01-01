"""
The live workout of the Garmin agent reaching Presence (engine/domains/everyday/garmin/live.py publishes every heart-rate sample,
zone cue and the end of a live session to its listeners; this module is the Presence listener):

  - the state of the running session is CACHED here (heart rate, zone, minutes, last cue) and offered to the
    "here and now" note as a provider (here_now.register_provider): a conversation during a run knows the user is
    running, in which zone, for how long — only when the note is on (presence.here_and_now) and only while a live
    session runs;
  - the zone cues ("You're in zone 4 (162 bpm)") become notifications for the owner (the web interface shows them
    and, in a voice conversation, speaks them) only when the session was started with announce_cues: the user asked
    for spoken / shown cues for THIS session; nothing is announced otherwise.

No model, no network: the numbers are the ones the live session computed. connect() is idempotent (the Garmin
live tool calls it at every start).
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from engine.core.service_views import Presence

PROVIDER = "garmin_live_workout"

_lock = threading.Lock()
_state: dict[str, Any] = {}
_connected: dict[str, Any] = {}


def _on_event(event: dict) -> None:
    kind = event.get("type")
    with _lock:
        if kind == "sample":
            if not _state:
                _state.update(started=event.get("t") or time.time())
            if event.get("heart_rate"):
                _state["heart_rate"] = event["heart_rate"]
            _state["updated"] = event.get("t") or time.time()
        elif kind == "cue":
            _state.update(last_cue=event.get("text", ""), zone=event.get("zone"), updated=event.get("t") or time.time())
            announce = _connected.get("announce")
            services = _connected.get("services")
        elif kind == "stopped":
            _state.clear()
            _connected["announce"] = False
            return
        else:
            return
    if kind == "cue" and announce and services is not None:     # set in the "cue" branch above
        tasks = getattr(getattr(services, "scheduler", None), "tasks", None)
        if tasks is not None:
            from engine.core.i18n import msg

            # interface only (push=False): a cue every half minute must not reach the phone channels
            tasks.notify(None, msg("Workout"), str(event.get("text") or ""), None, push=False)


def provider(services: Presence, user_id: str | None, now: datetime) -> list[str]:
    """The here-and-now line of a running live session (owner only; nothing when no session runs)."""
    if user_id is not None:
        return []
    with _lock:
        state = dict(_state)
    if not state or time.time() - float(state.get("updated") or 0) > 120:      # no broadcast for 2 min: stale
        return []
    minutes = int((time.time() - float(state.get("started") or time.time())) // 60)
    parts = [f"{state['heart_rate']} bpm" if state.get("heart_rate") else "",
             f"zone {state['zone']}" if state.get("zone") else "", f"{minutes} min so far"]
    line = "- Live workout (Garmin): " + ", ".join(p for p in parts if p)
    if state.get("last_cue"):
        line += f"; last cue: {state['last_cue']}"
    return [line + " — keep answers short; the user is exercising."]


def connect(services: Presence, announce_cues: bool = False) -> None:
    """Listens to the live session (once) and registers the here-and-now provider; announce_cues for this session."""
    from engine.domains.everyday.garmin import live
    from engine.domains.everyday.presence import here_now

    with _lock:
        _connected["services"] = services
        _connected["announce"] = bool(announce_cues)
        _state.clear()
    live.add_listener(_on_event)
    here_now.register_provider(PROVIDER, provider)


def disconnect() -> None:
    from engine.domains.everyday.garmin import live
    from engine.domains.everyday.presence import here_now

    live.remove_listener(_on_event)
    here_now.unregister_provider(PROVIDER)
    with _lock:
        _state.clear()
        _connected.clear()
