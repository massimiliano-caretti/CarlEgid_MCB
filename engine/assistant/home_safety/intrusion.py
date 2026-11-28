"""
Intrusion while the home is empty (HS7): a person in a motion snapshot of a camera watch (camera_watch,
engine/domains/everyday/cameras/watch.py) while home safety is armed with the home empty ("away": the owner says
nobody should be home when arming). The snapshot is looked at by the LOCAL vision model only, in categories
(engine/domains/everyday/cameras/vision.py analyse: "a person", never who; a cloud model refused).

    after_motion(services, settings, data_dir, camera, item, path)   the watch's hook after each motion snapshot:
                       returns at once (no task, nothing read) unless home safety is on, sense_intrusion on, armed
                       and away; otherwise one background look at THAT snapshot
    signal_of(verdict, camera, item, at)   a person seen -> a Signal of the source "intrusion" (an alarm alone)

THE ALERT carries one snapshot: the archive item id of the watch's own snapshot (labels "snapshot", "camera"),
never the picture itself in the log; whether the photo goes with the alert to the phone is the owner's choice HS15
(alerts.py is a stub until then). A false alarm of the camera (leaves, a shadow, rain) is "relevant: false" and
dismissed; an unclear answer (relevant unknown) with a person in it is a weaker signal under the threshold.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from engine.assistant.home_safety import monitor
from engine.assistant.home_safety.signals import Signal, switched_on
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

SOURCE = "intrusion"
PEOPLE = ("person", "courier", "delivery")
UNCLEAR_SCORE = 0.4                   # a person named in an answer that did not say "relevant": under the threshold
FOCUS = "Nobody should be inside this home now: is there a person?"


def active(settings: Any, data_dir: Path | str | None) -> bool:
    """On, the intrusion sense on, armed and the home empty (away)."""
    if data_dir is None or not monitor.enabled(settings) or not switched_on(monitor.section(settings), SOURCE):
        return False
    return monitor.monitor_for(data_dir).away()


def signal_of(verdict: Any, camera: str, item: str, at: float) -> Signal | None:
    """A person in the verdict of the local vision model (vision.Verdict) -> the intrusion signal, else None."""
    subjects = [s for s in getattr(verdict, "subjects", []) or [] if s in PEOPLE]
    relevant = getattr(verdict, "relevant", None)
    if not subjects or relevant is False:
        return None
    labels = {"camera": str(camera)[:60], "snapshot": str(item)[:60], "subjects": subjects,
              "model": str(getattr(verdict, "model", ""))[:60]}
    return Signal(SOURCE, "intrusion.person", 1.0 if relevant is True else UNCLEAR_SCORE, at, labels=labels)


async def look(services: ModelAccess, settings: Any, data_dir: Path | str, camera: str, item: str, path: Path,
               at: float) -> list[dict]:
    """The look at one snapshot and its decisions (logged by the monitor). Never raises."""
    from engine.domains.everyday.cameras import vision

    target = monitor.monitor_for(data_dir)
    try:
        data = await asyncio.to_thread(Path(path).read_bytes)
        verdict = await vision.analyse(services, [data], FOCUS)
    except vision.LocalVisionUnavailable as exc:
        target.note(settings, {"decision": "look_failed", "source": SOURCE, "reason": "no_local_model",
                               "camera": str(camera)[:60]}, at)
        logger.warning("Home safety: intrusion look skipped: %s", exc)
        return []
    except Exception as exc:
        target.note(settings, {"decision": "look_failed", "source": SOURCE, "reason": type(exc).__name__,
                               "camera": str(camera)[:60]}, at)
        logger.warning("Home safety: intrusion look failed: %s", exc)
        return []
    signal = signal_of(verdict, camera, item, at)
    return target.observe(settings, [signal], at) if signal is not None else []


def after_motion(services: ModelAccess, settings: Any, data_dir: Path | str | None, camera: str, item: str,
                 path: Path | str, at: float) -> asyncio.Task | None:
    """The camera watch's hook: one tracked background look when active, None (nothing done) otherwise."""
    if not active(settings, data_dir):
        return None
    from engine.core.background_tasks import background

    return background.spawn(look(services, settings, data_dir, camera, item, Path(path), at),
                            name=f"home-safety-intrusion-{camera}")


__all__ = ["FOCUS", "PEOPLE", "SOURCE", "UNCLEAR_SCORE", "active", "after_motion", "look", "signal_of"]
