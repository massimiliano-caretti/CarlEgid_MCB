"""
One look at what the turn made for the eye (engine/agents/loop/visual_check.py decides when; visual_kinds.py the kinds
and their questions; visual_sheet.py the one picture of each: the image, a video's contact sheet, a page's screenshot,
a document's first pages): the judge, the verdict.

  encoded(path, side)       base64 PNG, at most `side` pixels a side (an svg drawn by the built-in rasterizer)
  judge(loop)               (model, "turn" | "vision"): the turn's own model when it sees images (the look EXTENDS the
                            turn's last request: same messages, tools and options, so the prompt cache serves it), else
                            the configured vision model only when it is loaded or fits beside the loaded ones (the chat
                            model is never evicted); None when neither, or while a generation holds the GPU
  verdict(text, path, kind) the JSON verdict: a short factual DESCRIPTION of what is visible, a score 1-5, whether it
                            shows the request, defects, a fix; a video also the SUBJECT asked, the frames it is
                            clearly visible in, and what happens across them (a verdict without them is no verdict)
  look(loop, path, made, item)  (Look | None, why not): bounded in time and tokens, a side call that yields to a chat
                            turn; an answer that is not a verdict is asked once more, then there is no look

The rubric asks for the description FIRST and plainly (live 2026-11-25: an almost blank picture was told as "moon,
stars, snowfall and two ranges": the reply must have what was really seen to say).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.loop.visual_kinds import IMAGE, NOUNS, STILL_SCHEMA, VIDEO, Made, rubric, schema

logger = logging.getLogger(__name__)

REQUEST_CHARS = 400
DESCRIPTION_CHARS = 400
VERDICT_SCHEMA = STILL_SCHEMA
NO_ROOM = "no vision model with room on this machine now"


@dataclass
class Look:
    path: str
    score: int
    shows: bool
    defects: list[str] = field(default_factory=list)
    fix: str = ""
    description: str = ""
    kind: str = IMAGE
    frames: list[float] = field(default_factory=list)      # a video: the time of each frame of the sheet (s)
    subject: str = ""                                      # a video: the subject the look searched for
    subject_frames: list[int] = field(default_factory=list)   # ... and the frames (1-based) it saw it in
    happens: str = ""                                      # a video: what happens across the frames
    duration: float = 0.0


def setting(loop: Any, name: str, default: Any) -> Any:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, name, default)


# --------------------------------------------------------------------------- #
# The image, as a vision model reads it
# --------------------------------------------------------------------------- #

def _raster_png(path: Path, side: int) -> bytes | None:
    """PNG bytes of a raster image, at most `side` pixels a side (blocking: run in a thread)."""
    from PIL import Image

    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((side, side))
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()


async def encoded(path: Path, side: int) -> str | None:
    """Base64 PNG of the image (an svg drawn by the built-in rasterizer); None when it cannot be read."""
    try:
        if path.suffix.lower() == ".svg":
            import tempfile

            from engine.formats.graphics.svg import render_png
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "look.png"
                await render_png(path.read_bytes(), target, renderer="builtin", max_px=side, background="white")
                data = await asyncio.to_thread(_raster_png, target, side)
        else:
            data = await asyncio.to_thread(_raster_png, path, side)
    except Exception as exc:                          # an unreadable picture: no look
        logger.info("Visual check: %s not read (%s)", path.name, type(exc).__name__)
        return None
    return base64.b64encode(data).decode("ascii") if data else None


# --------------------------------------------------------------------------- #
# The judge and its verdict
# --------------------------------------------------------------------------- #

async def judge(loop: Any) -> tuple[str, str] | None:
    """(model, "turn" | "vision"), or None (see the module docstring)."""
    services = loop._services
    if getattr(getattr(getattr(services, "ollama", None), "gpu", None), "generation_busy", False):
        return None
    model = loop._config.model
    if getattr(model, "has_vision", False) and getattr(loop, "_last_request", None) is not None:
        return model.name, "turn"
    vision, residency = getattr(services, "vision", None), getattr(services, "residency", None)
    if vision is None or residency is None or not hasattr(vision, "model_name"):
        return None
    try:
        name = await vision.model_name()
        if name and (await residency.is_resident(name) or await residency.fits_alongside(name)):
            return name, "vision"
    except Exception as exc:                          # no vision model known: no look
        logger.info("Visual check: no vision model (%s)", type(exc).__name__)
    return None


def verdict(text: str, path: Path | str, kind: str = IMAGE, count: int = 0) -> Look | None:
    """The JSON verdict of a look (fences and stray text around it tolerated); None when there is none or, for a
    video, when it lacks the subject's frames (a list: [] when the subject is in none)."""
    match = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
        score = int(data["score"])
        frames = data.get("subject_frames") if kind == VIDEO else []
        if not isinstance(frames, list):
            return None
        frames = sorted({int(number) for number in frames if 1 <= int(number) <= max(count, 1)})
    except (ValueError, TypeError, KeyError):
        return None
    defects = data.get("defects") if isinstance(data.get("defects"), list) else []
    description = " ".join(str(data.get("description") or "").split())[:DESCRIPTION_CHARS]
    found = Look(str(path), max(1, min(5, score)), bool(data.get("shows_request", score >= 3)),
                 [str(item)[:160] for item in defects[:5]], str(data.get("fix") or "")[:300], description, kind)
    if kind == VIDEO:
        found.subject = " ".join(str(data.get("subject") or "").split())[:80]
        found.subject_frames = frames
        found.happens = " ".join(str(data.get("happens") or "").split())[:DESCRIPTION_CHARS]
    return found


def _request(loop: Any) -> str:
    asked = str(getattr(loop, "program_origin", "") or getattr(loop, "echo_request", "") or
                getattr(loop, "_request_text", "") or "")
    return " ".join(asked.split())[:REQUEST_CHARS]                  # a follow-up is judged against the task


async def look(loop: Any, path: Path, made: str = "the script just run", item: Made | None = None
               ) -> tuple[Look | None, str]:
    """One bounded look at what a call made (a picture by default; `item` says the kind): (the verdict, "") or
    (None, why there is none). An answer that is not a verdict is asked once more; then no look."""
    item = item or Made(IMAGE, path.name, path)
    chosen = await judge(loop)
    if chosen is None:
        loop._trace.event("visual_check", f"skipped {item.name}: no vision model with room", problem=False)
        return None, NO_ROOM
    model, mode = chosen
    from engine.agents.loop.visual_sheet import prepared
    await loop._ctx.status(_status(item.kind))
    started = time.monotonic()
    sheet = await prepared(loop, item, int(setting(loop, "visual_check_image_side", 1024)))
    if isinstance(sheet, str):
        loop._trace.event("visual_check", f"no look at {item.name}: {sheet}", problem=False)
        return None, sheet
    prepare_s = round(time.monotonic() - started, 2)
    count = len(sheet.frames)
    message = {"role": "user", "images": [sheet.image],
               "content": rubric(item.kind, detail=sheet.detail, made=made, request=_request(loop), count=count)}
    cap = int(setting(loop, "visual_check_max_tokens", 260)) + (140 if item.kind == VIDEO else 0)
    services = loop._services
    if mode == "turn":                                # the turn's last request, extended: the cache serves it
        messages, options = loop._last_request
        messages, options = [*messages, message], {**(options or {}), "num_predict": cap, "temperature": 0}
        tools = loop._tool_schemas()
        think = False if loop._think_mode() is not None else None
    else:
        messages, options, tools, think = [message], {"num_predict": cap, "temperature": 0}, None, False

    async def job():
        return await services.ollama.chat(model, messages, tools=tools, think=think, options=options,
                                          format=schema(item.kind))
    result = None
    for _attempt in range(2):                         # one retry when the answer is not a verdict
        try:
            side_calls = getattr(getattr(services, "residency", None), "side_calls", None)
            work = side_calls.run(model, job) if side_calls is not None else job()
            answer = await asyncio.wait_for(work, float(setting(loop, "visual_check_timeout_s", 90.0)))
        except asyncio.CancelledError:
            raise
        except Exception as exc:                      # slow, yielded to a chat turn, or failed: skipped
            loop._trace.event("visual_check", f"no look at {item.name}: {type(exc).__name__}", problem=False,
                              mode=mode)
            return None, "the look did not finish in time" if isinstance(exc, asyncio.TimeoutError) else "the look failed"
        result = verdict(str((answer or {}).get("content") or ""), item.path or item.name, item.kind, count)
        if result is not None:
            break
    seconds = round(time.monotonic() - started, 2)
    if result is not None:
        result.frames, result.duration = list(sheet.frames), sheet.duration
        if item.path is None:
            result.path = item.name
    loop._trace.event("visual_check", f"{item.name}: {result.score if result else '?'}/5 ({mode}, {seconds} s)",
                      problem=bool(result and result.score < int(setting(loop, "visual_check_min_score", 4))),
                      score=result.score if result else None, mode=mode, seconds=seconds, prepare_s=prepare_s,
                      output=item.kind)
    return result, "" if result else "the vision model gave no verdict"


def _status(kind: str = IMAGE) -> str:
    from engine.core.i18n import msg
    if kind == VIDEO:
        return msg("Watching the video with the vision model")
    if kind == "page":
        return msg("Looking at the page with the vision model")
    if kind == "document":
        return msg("Looking at the document with the vision model")
    return msg("Analysing the image with the vision model")


__all__ = ["VERDICT_SCHEMA", "NO_ROOM", "NOUNS", "Look", "setting", "encoded", "judge", "verdict", "look"]
