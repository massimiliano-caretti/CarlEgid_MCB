"""
The skeleton hook of the distress gesture (HS6, gestures.py) and the two-skeleton interaction (HS8, interaction.py):
each frame of a skeleton stream (pose_watch.PoseStream, the shared pose helper of HS2) comes here too, as the same
points the falls read (skeleton.py: {index: (x, y, z, visibility)} per person, a list for the people of a frame).

    wanted(settings)                        (gesture?, interaction?): the senses switched on (and the gesture chosen)
    streams_wanted(settings)                a stream is needed for these senses even with sense_pose off
    poses_wanted(settings)                  people per frame to ask of the helper (2 with the interaction on)
    needs(settings, name)                   what the sense still needs ([] = ready)
    frame(settings, data_dir, camera, at, bodies, aspect)   one frame -> the decisions logged (monitor.observe)

Off (home_safety.enabled, or both senses off, or disarmed) frame() returns at once, before any tracker is made.
Never raises: a safety failure never breaks the stream.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from engine.assistant.home_safety import gestures, interaction, monitor
from engine.assistant.home_safety.signals import Signal, switched_on

logger = logging.getLogger(__name__)

GESTURE_SOURCE = "distress_gesture"
TWO_PEOPLE = "home_safety.pose_model_path (two people a frame need the PoseLandmarker model)"

_trackers: dict[tuple[str, str], dict] = {}
_lock = threading.Lock()


def wanted(settings: Any) -> tuple[bool, bool]:
    if not monitor.enabled(settings):
        return False, False
    hs = monitor.section(settings)
    gesture = switched_on(hs, GESTURE_SOURCE) and getattr(hs, "distress_gesture", "") in gestures.RULES
    return gesture, switched_on(hs, interaction.SOURCE)


def streams_wanted(settings: Any) -> bool:
    return any(wanted(settings))


def poses_wanted(settings: Any) -> int:
    return interaction.MULTI_POSES if wanted(settings)[1] else 1


def needs(settings: Any, name: str) -> list[str]:
    from engine.assistant.home_safety import pose_watch

    hs = monitor.section(settings)
    found = list(pose_watch.needs(settings))
    if name == GESTURE_SOURCE and getattr(hs, "distress_gesture", "") not in gestures.RULES:
        found.insert(0, "home_safety.distress_gesture")
    if name == interaction.SOURCE:
        if not switched_on(hs, "sound"):                 # it only confirms an aggression sound (HS8)
            found.insert(0, "home_safety.sense_sounds")
        if not pose_watch.model_of(settings):            # MediaPipe's bundled model sees one person a frame
            found.append(TWO_PEOPLE)
    return found


def _trackers_of(data_dir: Path | str, camera: str, settings: Any, aspect: float) -> dict:
    hs = monitor.section(settings)
    key = (str(data_dir), str(camera))
    found = _trackers.get(key)
    wanted_now = (getattr(hs, "distress_gesture", ""), float(getattr(hs, "gesture_hold_s", 3.0)), aspect)
    if found is None or found["setting"] != wanted_now:
        found = {"setting": wanted_now, "gesture": gestures.GestureTracker(wanted_now[0], wanted_now[1], aspect),
                 "interaction": interaction.InteractionTracker(aspect=aspect)}
        _trackers[key] = found
    return found


def frame(settings: Any, data_dir: Path | str | None, camera: str, at: float, bodies: list[dict],
          aspect: float = 4 / 3) -> list[dict]:
    """The decisions of one frame's skeletons ([] when off, disarmed or nothing was seen)."""
    gesture_on, interaction_on = wanted(settings) if data_dir is not None else (False, False)
    if not (gesture_on or interaction_on) or not monitor.monitor_for(data_dir).armed():
        return []
    try:
        found: list[Signal] = []
        labels = {"camera": str(camera)[:60]} if camera else {}
        with _lock:
            trackers = _trackers_of(data_dir, camera, settings, aspect)
            if gesture_on and trackers["gesture"].step(at, bodies):
                found.append(Signal(GESTURE_SOURCE, "gesture", 1.0, at,
                                    labels={"gesture": trackers["gesture"].gesture, **labels}))
            if interaction_on:
                score, cues = trackers["interaction"].step(at, bodies)
                signal = interaction.signal_of(monitor.section(settings), score, cues, at, camera)
                if signal is not None:
                    found.append(signal)
        return monitor.monitor_for(data_dir).observe(settings, found, at) if found else []
    except Exception as exc:                          # never break the stream
        logger.warning("Home safety: a frame was not observed: %s", exc)
        return []


def forget() -> None:
    """Drops the trackers of this process (tests)."""
    with _lock:
        _trackers.clear()


__all__ = ["GESTURE_SOURCE", "TWO_PEOPLE", "forget", "frame", "needs", "poses_wanted", "streams_wanted", "wanted"]
