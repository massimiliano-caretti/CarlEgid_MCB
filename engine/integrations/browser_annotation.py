"""
An annotation from the browser extension (A63-18, off by default: integrations.browser_extension.annotations): the
user picked one element of the page in their tab (integrations/browser-carlegid/annotate_page.js) and wrote a comment
on it. The comment is the user's own words (the message's instruction, outside the fence); the element's locator and
the text around it come from the page, so they are bounded here and travel inside the injection guard's fence with the
rest of the page material (browser_extension.build_browser_message).

  bounded_element(raw)   the snapshot as the extension sent it, cut to fixed sizes and fixed keys (anything else is
                         dropped); None when it carries no usable locator
  element_lines(element) the snapshot as text for the fenced material
"""

from __future__ import annotations

import re
from typing import Any

MAX_STEPS = 24
MAX_TAG = 32
MAX_ID = 100
MAX_CSS = 600
MAX_TEXT = 200
MAX_CONTAINER = 400
MAX_ATTR = 200
ATTRIBUTES = ("name", "role", "aria-label", "type", "href", "title", "alt", "placeholder")
_TAG = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _path(raw: Any) -> list[list]:
    steps = []
    for step in raw if isinstance(raw, list) else []:
        if not (isinstance(step, (list, tuple)) and len(step) == 2):
            return []
        tag, nth = str(step[0] or "").lower(), step[1]
        if not _TAG.match(tag) or not isinstance(nth, int) or isinstance(nth, bool) or not 1 <= nth <= 10_000:
            return []
        steps.append([tag, nth])
    return steps[-MAX_STEPS:]


def bounded_element(raw: Any) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("locator"), dict):
        return None
    locator = raw["locator"]
    path = _path(locator.get("path"))
    tag = _text(locator.get("tag"), MAX_TAG).lower()
    if not path or not _TAG.match(tag):
        return None
    attributes = raw.get("attributes") if isinstance(raw.get("attributes"), dict) else {}
    context = raw.get("context") if isinstance(raw.get("context"), dict) else {}
    return {
        "locator": {"css": _text(locator.get("css"), MAX_CSS), "anchor": _text(locator.get("anchor"), MAX_ID),
                    "path": path, "tag": tag, "id": _text(locator.get("id"), MAX_ID),
                    "verified": locator.get("verified") is True, "complete": locator.get("complete") is True},
        "text": _text(raw.get("text"), MAX_TEXT), "label": _text(raw.get("label"), MAX_TEXT),
        "attributes": {name: _text(attributes.get(name), MAX_ATTR) for name in ATTRIBUTES if attributes.get(name)},
        "context": {key: _text(context.get(key), MAX_CONTAINER if key == "container" else MAX_TEXT)
                    for key in ("before", "after", "container") if context.get(key)},
    }


def element_lines(element: dict) -> list[str]:
    locator = element["locator"]
    lines = [f"Element picked by the user: <{locator['tag']}>" + (f" id={locator['id']}" if locator["id"] else ""),
             f"Locator (CSS): {locator['css'] or '(none)'}"
             + ("" if locator["verified"] else " (not checked on the page: it may point elsewhere)")]
    if element["text"]:
        lines.append(f"Element text: {element['text']}")
    if element["label"]:
        lines.append(f"Element label: {element['label']}")
    for name, value in element["attributes"].items():
        lines.append(f"Attribute {name}: {value}")
    names = {"before": "Text just before", "after": "Text just after", "container": "Text of its container"}
    for key, value in element["context"].items():
        lines.append(f"{names[key]}: {value}")
    return lines
