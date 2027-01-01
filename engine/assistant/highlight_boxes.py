"""
Highlight boxes on a camera / shared-screen frame ("which one?", "where is it?").

The interface asks for them only when the per-user switch is on (default: interface.camera_highlight_boxes) and the
message looks like a "which one / where" question. The frame comes with the request and is never stored here: it is
re-encoded (no metadata), sent ONCE to the vision model with a prompt that asks for JSON boxes, and the reply is
validated. The chat answer is never touched: when the model returns nothing usable the list is simply empty and the
interface draws nothing.

Coordinates: the prompt asks for [x1, y1, x2, y2] normalised between 0 and 1. Models trained for grounding often use
their own convention instead, so the reply is normalised by its range: all values <= 1 -> already normalised; all
<= 1000 -> per-mille (the Qwen-VL convention); larger -> pixels of the frame that was sent. Boxes outside the frame,
empty or covering almost all of it are dropped.
"""

from __future__ import annotations

import io
import json
import logging
import re
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

MAX_BOXES = 6
MAX_LABEL_CHARS = 60
MIN_AREA = 0.0004            # smaller than ~2% x 2% of the frame: noise
MAX_AREA = 0.9               # a box over the whole frame points at nothing
QUESTION_CHARS = 300
BOX_KEYS = ("box", "bbox", "bbox_2d", "box_2d", "coordinates", "bounding_box")
LABEL_KEYS = ("label", "name", "object", "text")

BOXES_PROMPT = (
    "The user is looking at this image and asks: \"{question}\"\n"
    "Find the object(s) or area(s) the question is about. Answer ONLY with JSON, no other text:\n"
    "{{\"boxes\": [{{\"label\": \"short name\", \"box\": [x1, y1, x2, y2]}}]}}\n"
    "Coordinates normalised between 0 and 1 (0,0 = top-left corner, 1,1 = bottom-right corner). At most "
    f"{MAX_BOXES} boxes, tight around each object. If nothing in the image matches, answer {{{{\"boxes\": []}}}}."
)


def boxes_prompt(question: str) -> str:
    question = " ".join(str(question or "").split())[:QUESTION_CHARS].replace('"', "'")
    return BOXES_PROMPT.format(question=question)


def _json_candidates(text: str) -> list[Any]:
    """JSON values found in a model reply: the whole reply, fenced blocks, then the first {...} / [...] spans."""
    text = (text or "").strip()
    chunks = [text, *re.findall(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)]
    for opening, closing in (("{", "}"), ("[", "]")):
        start, end = text.find(opening), text.rfind(closing)
        if 0 <= start < end:
            chunks.append(text[start:end + 1])
    values = []
    for chunk in chunks:
        try:
            values.append(json.loads(chunk))
        except (TypeError, ValueError):
            continue
    return values


def _raw_items(value: Any) -> list[Any]:
    if isinstance(value, dict):
        for key in ("boxes", "objects", "results", "detections"):
            if isinstance(value.get(key), list):
                return value[key]
        return [value] if any(key in value for key in BOX_KEYS) else []
    return value if isinstance(value, list) else []


def _numbers(item: Any) -> list[float] | None:
    raw = item
    if isinstance(item, dict):
        raw = next((item[key] for key in BOX_KEYS if key in item), None)
        if raw is None and all(key in item for key in ("x1", "y1", "x2", "y2")):
            raw = [item["x1"], item["y1"], item["x2"], item["y2"]]
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        values = [float(v) for v in raw]
    except (TypeError, ValueError):
        return None
    return values if all(v == v and abs(v) != float("inf") for v in values) else None   # no NaN / infinity


def _label(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    label = next((item[key] for key in LABEL_KEYS if isinstance(item.get(key), str)), "")
    return " ".join(label.split())[:MAX_LABEL_CHARS]


def _scale(values: list[list[float]], width: int, height: int) -> tuple[float, float] | None:
    """Divisors (x, y) that bring the reply's coordinates to 0-1, from their range; None when they fit nothing."""
    largest = max(max(v) for v in values)
    if min(min(v) for v in values) < 0:
        return None
    if largest <= 1:
        return 1.0, 1.0
    if largest <= 1000:
        return 1000.0, 1000.0
    if width > 0 and height > 0 and all(v[0] <= width and v[2] <= width and v[1] <= height and v[3] <= height
                                        for v in values):
        return float(width), float(height)
    return None


def parse_boxes(text: str, width: int = 0, height: int = 0) -> list[dict[str, Any]]:
    """Validated boxes {label, x, y, w, h} (normalised 0-1) from a vision model reply; [] when nothing is usable."""
    for value in _json_candidates(text):
        items = [(item, _numbers(item)) for item in _raw_items(value)]
        items = [(item, numbers) for item, numbers in items if numbers is not None]
        if not items:
            continue
        scale = _scale([numbers for _, numbers in items], width, height)
        if scale is None:
            return []
        boxes = []
        for item, (x1, y1, x2, y2) in items:
            x1, x2 = sorted((x1 / scale[0], x2 / scale[0]))
            y1, y2 = sorted((y1 / scale[1], y2 / scale[1]))
            x1, y1, x2, y2 = (min(max(v, 0.0), 1.0) for v in (x1, y1, x2, y2))
            area = (x2 - x1) * (y2 - y1)
            if area < MIN_AREA or area > MAX_AREA:
                continue
            boxes.append({"label": _label(item), "x": round(x1, 4), "y": round(y1, 4),
                          "w": round(x2 - x1, 4), "h": round(y2 - y1, 4)})
            if len(boxes) >= MAX_BOXES:
                break
        return boxes
    return []


def frame_size(jpeg: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(jpeg)) as image:
        return image.size


async def locate(vision, jpeg: bytes, question: str) -> list[dict[str, Any]]:
    """One vision call on the frame; [] when the model is missing, fails or answers without valid boxes."""
    try:
        reply = await vision.describe_bytes(jpeg, boxes_prompt(question))
    except Exception as exc:                  # no vision model, Ollama down...: no boxes, the answer is unaffected
        logger.info("Highlight boxes not available: %s", exc)
        return []
    try:
        width, height = frame_size(jpeg)
    except Exception as exc:                  # an unreadable frame: only normalised / per-mille boxes are usable
        logger.info("Frame size not read: %s", exc)
        width, height = 0, 0
    return parse_boxes(reply, width, height)
