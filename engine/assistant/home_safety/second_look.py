"""
The optional second look (HS9): ONE frame of an alarm shown to the LOCAL vision model (the cameras' own check,
engine/domains/everyday/cameras/vision.py local_vision_model: a cloud model or any non-Ollama model is refused, so
the frame never leaves this computer). OFF by default (home_safety.second_look).

What it answers, in categories only (no face, no identity, words that would identify a person dropped):
  person_down   somebody lying on the floor or slumped
  fight         people fighting, one striking another
  person_ok     people standing, sitting or moving normally
  nothing       nobody in the frame
Its verdict is a Signal of the source "vision_check" (a suspicion: it corroborates a fall from the skeleton, HS2,
signals.CORROBORATING) for person_down / fight; for the other verdicts a row "second_look" is logged with the
latency only. It never cancels an alarm already raised: the evaluation (HS16-HS18) decides what it is worth.

THE LATENCY is measured on every look (latency_ms in the row) and given up after home_safety.second_look_timeout_s;
the pipeline's own cost without the model is measured by bench/engine_micro (safety_second_look_mock).

Who calls it: a skeleton stream's alarm (pose_watch.PoseStream -> of_stream): the pose helper never hands a frame
to the engine, so ONE frame is grabbed again from that camera by ffmpeg (grab) into memory, looked at and dropped.
The webcam is held by its own stream: its alarms are logged "no_frame". after_alarm(services, settings, data_dir,
rows, frame) is the entry for any caller that already holds a frame.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable

from engine.assistant.home_safety import monitor
from engine.assistant.home_safety.signals import ALARM, Signal, switched_on
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

SOURCE = "vision_check"
VERDICTS = ("person_down", "fight", "person_ok", "nothing")
GRAB_S = 15.0                         # the camera's one frame within this time
ALARMING = ("person_down", "fight")
PROMPT = (
    "You take a second look at ONE frame of a home camera, at the moment a home-safety alarm was raised. NEVER "
    "recognise, identify or name a person and never describe faces. Say which ONE of these fits the frame best: "
    "person_down (somebody lying on the floor or slumped), fight (people fighting, one striking another), person_ok "
    "(people standing, sitting or moving normally), nothing (nobody in the frame). Answer ONLY with JSON: "
    "{\"verdict\": one of [person_down, fight, person_ok, nothing], \"confidence\": a number from 0 to 1}."
)


def active(settings: Any) -> bool:
    return monitor.enabled(settings) and switched_on(monitor.section(settings), SOURCE)


def parse(text: str) -> tuple[str, float]:
    """The verdict and its confidence ("" and 0 when the answer is not the JSON asked)."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else {}
    except ValueError:
        data = {}
    verdict = str(data.get("verdict") or "").strip().lower() if isinstance(data, dict) else ""
    if verdict not in VERDICTS:
        return "", 0.0
    try:
        confidence = min(1.0, max(0.0, float(data.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5
    return verdict, confidence


async def look(services: ModelAccess, frame: bytes, timeout_s: float) -> dict:
    """Asks the local vision model about one frame: {"verdict", "confidence", "model", "latency_ms"} or
    {"error", "latency_ms"} (no local model, a timeout, a failure)."""
    from engine.domains.everyday.cameras.vision import LocalVisionUnavailable, local_vision_model

    started = time.perf_counter()

    def took() -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    try:
        model = await local_vision_model(services)
        encoded = base64.b64encode(frame).decode("ascii")
        reply = await asyncio.wait_for(services.ollama.chat(
            model, [{"role": "user", "content": PROMPT, "images": [encoded]}], think=False), timeout_s)
    except LocalVisionUnavailable as exc:
        return {"error": "no_local_model", "detail": str(exc)[:200], "latency_ms": took()}
    except asyncio.TimeoutError:
        return {"error": "timeout", "latency_ms": took()}
    except Exception as exc:                           # a model failure never breaks the safety path
        return {"error": "failed", "detail": type(exc).__name__, "latency_ms": took()}
    verdict, confidence = parse((reply or {}).get("content") or "")
    return {"verdict": verdict or "unclear", "confidence": confidence, "model": model, "latency_ms": took()}


async def after_alarm(services: ModelAccess, settings: Any, data_dir: Any, rows: list[dict], frame: bytes | None,
                      now: float | None = None) -> list[dict]:
    """The second look of the alarm among the rows (one look, the frame of the first alarm); the decisions of its
    verdict, [] when off, no alarm, no frame. Never raises."""
    if frame is None or data_dir is None or not active(settings) \
            or not any(row.get("decision") == ALARM for row in rows):
        return []
    hs = monitor.section(settings)
    alarm = next(row for row in rows if row.get("decision") == ALARM)
    try:
        found = await look(services, frame, float(getattr(hs, "second_look_timeout_s", 90.0)))
        at = time.time() if now is None else now
        target = monitor.monitor_for(data_dir)
        target.note(settings, {"decision": "second_look", "of": alarm.get("at"), **found}, at)
        if found.get("verdict") in ALARMING:
            signal = Signal(SOURCE, f"vision.{found['verdict']}", float(found["confidence"]), at,
                            labels={"latency_ms": found["latency_ms"]})
            return target.observe(settings, [signal], at)
        return []
    except Exception as exc:
        logger.warning("Home safety: the second look failed: %s", exc)
        return []


async def grab(inputs: list[str], timeout_s: float = GRAB_S) -> bytes:
    """ONE JPEG frame of a camera (ffmpeg's input arguments), in memory only."""
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras.tool_helpers import _ffmpeg

    args = [_ffmpeg(), *ff.BASE, *inputs, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
    return await ff.run(args, timeout_s)


async def of_stream(services: ModelAccess, settings: Any, inputs: Callable[[int], Awaitable[list[str]]] | None,
                    rows: list[dict], grabber: Callable[[list[str]], Awaitable[bytes]] | None = None) -> list[dict]:
    """The second look of a skeleton stream's alarm (pose_watch.py): a frame grabbed from the camera, then
    after_alarm. No inputs (the webcam, held by the stream) or a failed grab: logged "no_frame". Never raises."""
    if not active(settings):
        return []
    data_dir = settings.paths.data_dir
    frame = None
    if inputs is not None:
        try:
            frame = await (grabber or grab)(await inputs(0))
        except Exception as exc:                       # the camera off line now: the alarm stands, logged
            logger.warning("Home safety: no frame for the second look: %s", exc)
    if not frame:
        at = time.time()
        await asyncio.to_thread(monitor.monitor_for(data_dir).note, settings,
                                {"decision": "second_look", "error": "no_frame", "latency_ms": 0.0}, at)
        return []
    return await after_alarm(services, settings, data_dir, rows, frame)


__all__ = ["ALARMING", "GRAB_S", "PROMPT", "SOURCE", "VERDICTS", "active", "after_alarm", "grab", "look", "of_stream",
           "parse"]
