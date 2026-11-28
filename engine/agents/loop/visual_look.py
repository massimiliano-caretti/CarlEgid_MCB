"""
One look at a picture the turn made (engine/agents/loop/visual_check.py decides when): the image as a vision model
reads it, the judge, the verdict.

  encoded(path, side)       base64 PNG, at most `side` pixels a side (an svg drawn by the built-in rasterizer)
  judge(loop)               (model, "turn" | "vision"): the turn's own model when it sees images (the look EXTENDS the
                            turn's last request: same messages, tools and options, so the prompt cache serves it), else
                            the configured vision model only when it is loaded or fits beside the loaded ones (the chat
                            model is never evicted); None when neither, or while a generation holds the GPU
  verdict(text, path)       the JSON verdict: a short factual DESCRIPTION of what is visible, a score 1-5, whether it
                            shows the request, defects, a fix
  look(loop, path, made)    (Look | None, why not): bounded in time and tokens, a side call that yields to a chat turn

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

logger = logging.getLogger(__name__)

REQUEST_CHARS = 400
DESCRIPTION_CHARS = 400
RUBRIC = (
    "[Visual check by the system, not a message of the person] The image attached is {name}, made by {made} for this "
    "request of the person: \"{request}\".\n"
    "First describe plainly what is REALLY visible, in one or two sentences, in the person's language: the shapes, "
    "subjects, colours and background as they are (\"a flat grey triangle on a white background\"), never what was "
    "meant. Then judge it strictly, as a demanding art director: does it show what was asked (the main subject, the "
    "setting, the style)? Obvious defects: an empty, white or one-colour background where a scene was asked; the main "
    "subject missing, tiny or unrecognisable; garbled, overlapping or meaningless shapes; parts cut off; colours wrong "
    "for the subject.\n"
    "Answer ONLY with one JSON object, no tool call and no other text: {{\"description\": \"...\", \"score\": 1 to 5 "
    "(1 = not what was asked, 3 = recognisable but crude, 5 = clearly and well what was asked), \"shows_request\": "
    "true or false, \"defects\": [\"...\"], \"fix\": \"what to change\"}}")
VERDICT_SCHEMA = {"type": "object", "properties": {
    "description": {"type": "string"}, "score": {"type": "integer"}, "shows_request": {"type": "boolean"},
    "defects": {"type": "array", "items": {"type": "string"}}, "fix": {"type": "string"}},
    "required": ["description", "score", "shows_request", "defects", "fix"]}
NO_ROOM = "no vision model with room on this machine now"


@dataclass
class Look:
    path: str
    score: int
    shows: bool
    defects: list[str] = field(default_factory=list)
    fix: str = ""
    description: str = ""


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


def verdict(text: str, path: Path) -> Look | None:
    """The JSON verdict of a look (fences and stray text around it tolerated); None when there is none."""
    match = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
        score = int(data["score"])
    except (ValueError, TypeError, KeyError):
        return None
    defects = data.get("defects") if isinstance(data.get("defects"), list) else []
    description = " ".join(str(data.get("description") or "").split())[:DESCRIPTION_CHARS]
    return Look(str(path), max(1, min(5, score)), bool(data.get("shows_request", score >= 3)),
                [str(item)[:160] for item in defects[:5]], str(data.get("fix") or "")[:300], description)


def _request(loop: Any) -> str:
    asked = str(getattr(loop, "program_origin", "") or getattr(loop, "echo_request", "") or
                getattr(loop, "_request_text", "") or "")
    return " ".join(asked.split())[:REQUEST_CHARS]                  # a follow-up is judged against the task


async def look(loop: Any, path: Path, made: str = "the script just run") -> tuple[Look | None, str]:
    """One bounded look at the image: (the verdict, "") or (None, why there is none)."""
    chosen = await judge(loop)
    if chosen is None:
        loop._trace.event("visual_check", f"skipped {path.name}: no vision model with room", problem=False)
        return None, NO_ROOM
    model, mode = chosen
    image = await encoded(path, int(setting(loop, "visual_check_image_side", 1024)))
    if image is None:
        return None, "the file could not be read as an image"
    message = {"role": "user", "content": RUBRIC.format(name=path.name, made=made, request=_request(loop)),
               "images": [image]}
    cap = int(setting(loop, "visual_check_max_tokens", 260))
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
                                          format=VERDICT_SCHEMA)
    await loop._ctx.status(_status())
    started = time.monotonic()
    try:
        side_calls = getattr(getattr(services, "residency", None), "side_calls", None)
        work = side_calls.run(model, job) if side_calls is not None else job()
        answer = await asyncio.wait_for(work, float(setting(loop, "visual_check_timeout_s", 90.0)))
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # slow, yielded to a chat turn, or failed: skipped
        loop._trace.event("visual_check", f"no look at {path.name}: {type(exc).__name__}", problem=False, mode=mode)
        return None, "the look did not finish in time" if isinstance(exc, asyncio.TimeoutError) else "the look failed"
    result = verdict(str((answer or {}).get("content") or ""), path)
    seconds = round(time.monotonic() - started, 2)
    loop._trace.event("visual_check", f"{path.name}: {result.score if result else '?'}/5 ({mode}, {seconds} s)",
                      problem=bool(result and result.score < int(setting(loop, "visual_check_min_score", 4))),
                      score=result.score if result else None, mode=mode, seconds=seconds)
    return result, "" if result else "the vision model gave no verdict"


def _status() -> str:
    from engine.core.i18n import msg
    return msg("Analysing the image with the vision model")


__all__ = ["RUBRIC", "VERDICT_SCHEMA", "NO_ROOM", "Look", "setting", "encoded", "judge", "verdict", "look"]
