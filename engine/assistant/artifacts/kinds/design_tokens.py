"""
Design tokens: the named colours, fonts, spacing, radii and text sizes a design (or a deck) is built with, and the
design system they can come from (docs/ARTIFACTS.md §5 design).

  tokens          {"colors": {"primary": "#ae5630"}, "fonts": {"heading": "Georgia, serif"}, "spacing": {"md": 16},
                   "radii": {"md": 8}, "sizes": {"title": 48}}: every value checked here (a colour as the design
                   kind's colours, a font a plain family list, a number 0-10000)
  clean(value)    the checked tokens ({} when nothing is usable)
  merge(base, own)   the imported system's tokens with the design's own on top
  reference(text)    (group, name) of a "{colors.primary}" reference, else None
  resolve(value, tokens, kind)   a reference replaced by its token (kind "colour" | "number" | "font"), None when it
                                 is not a reference or names no token of that kind
  wanted_system(kind, source)   the artifact id a design.json / slides.json imports ("system": "<id>"), "" if none
  SYSTEM_FILE     the snapshot of the imported system the version carries ({"id", "title", "tokens"}): written by
                  the core at each publish (rendering.py with design_systems.py's access check), read by the kinds
                  so exports and renders without the store still look the same
"""

from __future__ import annotations

import json
import re

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.base import Source, text_of

SYSTEM_FILE = "_system/tokens.json"
GROUPS = ("colors", "fonts", "spacing", "radii", "sizes")
NUMBER_GROUPS = ("spacing", "radii", "sizes")
MAX_TOKENS = 60                    # per group
MAX_NUMBER = 10000
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_REFERENCE = re.compile(r"^\{\s*(colors|fonts|spacing|radii|sizes)\.([A-Za-z0-9_-]{1,40})\s*\}$")
_COLOUR = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgba?\([\d\s.,%]+\))$")
_FONT = re.compile(r"^[A-Za-z0-9 ,\"'_-]{1,120}$")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ENTRIES = {"design": "design.json", "slides": "slides.json"}


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= number <= MAX_NUMBER:
        return None
    number = round(number, 2)
    return int(number) if number.is_integer() else number


def _value(group: str, value):
    if group == "colors":
        text = str(value).strip() if isinstance(value, str) else ""
        return text if _COLOUR.match(text) else None
    if group == "fonts":
        text = str(value).strip() if isinstance(value, str) else ""
        return text if _FONT.match(text) else None
    return _number(value)


def clean(value) -> dict[str, dict]:
    if not isinstance(value, dict):
        return {}
    found: dict[str, dict] = {}
    for group in GROUPS:
        items = value.get(group)
        if not isinstance(items, dict):
            continue
        kept = {}
        for name, raw in list(items.items())[:MAX_TOKENS]:
            checked = _value(group, raw) if isinstance(name, str) and _NAME.match(name) else None
            if checked is not None:
                kept[name] = checked
        if kept:
            found[group] = kept
    return found


def merge(base: dict, own: dict) -> dict:
    merged = {group: dict(items) for group, items in base.items()}
    for group, items in own.items():
        merged.setdefault(group, {}).update(items)
    return merged


def reference(text) -> tuple[str, str] | None:
    found = _REFERENCE.match(text) if isinstance(text, str) else None
    return (found.group(1), found.group(2)) if found else None


def resolve(value, tokens: dict, kind: str):
    found = reference(value)
    if found is None:
        return None
    group, name = found
    if (kind == "colour" and group != "colors") or (kind == "font" and group != "fonts") or (
            kind == "number" and group not in NUMBER_GROUPS):
        return None
    return tokens.get(group, {}).get(name)


def wanted_system(kind: str, source: Source) -> str:
    entry = ENTRIES.get(kind)
    if not entry or entry not in source:
        return ""
    value, problems = lenient.loads(text_of(source, entry), entry)
    if problems or not isinstance(value, dict):
        return ""
    text = str(value.get("system") or "").strip()
    return text if _ID.match(text) else ""


def snapshot(source: Source) -> dict:
    """The imported system the version carries: {"id", "title", "tokens"} checked, {} when absent or unreadable."""
    if SYSTEM_FILE not in source:
        return {}
    try:
        value = json.loads(text_of(source, SYSTEM_FILE))
    except ValueError:
        return {}
    if not isinstance(value, dict) or not _ID.match(str(value.get("id") or "")):
        return {}
    return {"id": str(value["id"]), "title": str(value.get("title") or "")[:200], "tokens": clean(value.get("tokens"))}


def snapshot_bytes(system_id: str, title: str, tokens: dict) -> bytes:
    return json.dumps({"id": system_id, "title": title[:200], "tokens": clean(tokens)}, ensure_ascii=False,
                      sort_keys=True, indent=1).encode("utf-8")


def imported(source: Source, kind: str) -> dict:
    """The tokens of the system this source imports, when the version's snapshot is of that system."""
    found = snapshot(source)
    return found.get("tokens", {}) if found and found.get("id") == wanted_system(kind, source) else {}
