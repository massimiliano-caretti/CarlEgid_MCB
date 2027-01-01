"""
The infographic kind's data: its simple line source and the forgiving reader of its JSON (kinds/infographic.py draws
the page).

  infographic.md   '# Title', a plain line under it (the subtitle), then one line per piece, grouped into blocks
                   while the same type follows:
                     'stat: 72% | of people use it | a short note'        a big number with its label
                     'bar: Italy | 42'                                     one bar of a bar chart ('unit: %' sets it)
                     'share: Mobile | 61'                                  one part of a 100% bar
                     'pie: Mobile | 61' / 'donut: Mobile | 61'             one slice of a pie / a ring chart
                     'point: 2020 | 42' ('line:' too)                      one point of a line chart (may be < 0)
                     'icons: 7 | 10 | of every 10 cups | drop'             a pictogram: 7 icons lit out of 10 ('7/10'
                                                                           and '7 of 10' too; icon: ICONS, else person)
                     'step: Plan | what happens first'                     one numbered step of a timeline
                     'quote: The words | who said them'                    a large quotation
                     'fact: a short sentence'                              one point of a list of facts
                     '## Heading'                                          the title of the next block; plain lines
                                                                           under it are a text block
                     'source: where the numbers come from'                 the footer
                     'accent: blue' (green, orange, violet, pink, teal, red, amber or #hex)
  normalize(value)   {"title", "subtitle", "accent", "source", "blocks": [{"type", "title", "unit", "items" | "text",
                     "by"}]} (pictogram items {"value", "total", "label", "icon"}) from what a model writes ("sections" for "blocks", "label" / "name", "value" / "number",
                     a bare {label: value} for bars)
  parse(text)        the same from infographic.md
  to_text(data)      the data written back as infographic.md
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.kinds import lenient

TYPES = ("stats", "bars", "share", "pie", "donut", "line", "pictogram", "steps", "quote", "facts", "text")
LINE_TYPES = {"stat": "stats", "bar": "bars", "share": "share", "step": "steps", "quote": "quote", "fact": "facts",
              "pie": "pie", "donut": "donut", "point": "line", "line": "line", "icons": "pictogram",
              "pictogram": "pictogram"}
PARTS = ("bars", "share", "pie", "donut")          # label | value >= 0
ICONS = ("person", "drop", "leaf", "house", "car", "heart", "star", "circle")
MAX_ICONS = 100
MAX_BLOCKS = 40
MAX_ITEMS = 24
MAX_TEXT = 1200
MAX_SHORT = 160
ACCENTS = ("blue", "green", "orange", "violet", "pink", "teal", "red", "amber")
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_LINE = re.compile(r"^\s*(stat|bar|share|pie|donut|point|line|icons|pictogram|step|quote|fact|source|accent|unit|"
                   r"subtitle)\s*:\s*(.*?)\s*$", re.I)
_OUT_OF = re.compile(r"^\s*(-?[\d.,]+)\s*(?:/|of|out of|su|de|sur|von|van|z|из)\s*([\d.,]+)\s*$", re.I)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _text(value, limit: int = MAX_SHORT) -> str:
    if value in (None, "") or isinstance(value, (dict, list)):
        return ""
    return " ".join(str(value).split())[:limit]


def number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    found = lenient.number(_text(value, 40))
    return found[0] if found else None


def accent(value) -> str:
    text = _text(value, 20).lower()
    return text if text in ACCENTS or _HEX.match(text) else "blue"


def _items(kind: str, given) -> list[dict]:
    if isinstance(given, dict):
        given = [{"label": label, "value": value} for label, value in given.items()]
    found = []
    for raw in given if isinstance(given, list) else []:
        raw = {"label": raw} if isinstance(raw, str) else raw
        if not isinstance(raw, dict):
            continue
        label = _text(raw.get("label", raw.get("name", raw.get("title"))))
        if kind == "stats":
            value = _text(raw.get("value", raw.get("number")), 24)
            if value or label:
                found.append({"value": value, "label": label, "note": _text(raw.get("note", raw.get("text")))})
        elif kind in PARTS:
            value = number(raw.get("value", raw.get("number")))
            if label and value is not None and value >= 0:
                found.append({"label": label, "value": value})
        elif kind == "line":
            value = number(raw.get("value", raw.get("number", raw.get("y"))))
            label = label or _text(raw.get("x"), 40)
            if label and value is not None:
                found.append({"label": label, "value": value})
        elif kind == "pictogram":
            item = pictogram(raw.get("value", raw.get("number")), raw.get("total", raw.get("of")),
                             label or _text(raw.get("text")), raw.get("icon"))
            if item:
                found.append(item)
        elif kind == "steps":
            text = _text(raw.get("text", raw.get("description")), MAX_TEXT)
            if label or text:
                found.append({"title": label, "text": text})
        elif kind == "facts":
            text = _text(raw.get("text", raw.get("label")), MAX_TEXT)
            if text:
                found.append({"text": text})
    return found[:MAX_ITEMS]


def pictogram(value, total, label, icon) -> dict | None:
    """{"value", "total", "label", "icon"}: 'value' lit out of 'total' icons (10 when not given, at most MAX_ICONS)."""
    shown = _OUT_OF.match(str(value)) if isinstance(value, str) else None
    if shown:
        value, total = shown.group(1), total or shown.group(2)
    lit, whole = number(value), number(total) if total not in (None, "") else 10.0
    if lit is None or whole is None or whole <= 0:
        return None
    whole = float(min(MAX_ICONS, round(whole)))
    name = _text(icon, 20).lower()
    return {"value": min(max(lit, 0.0), whole), "total": whole, "label": _text(label),
            "icon": name if name in ICONS else "person"}


def _block(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("type", "")).lower().strip()
    kind = LINE_TYPES.get(kind, kind)
    if kind not in TYPES:
        kind = "text" if raw.get("text") else ""
    if not kind:
        return None
    block = {"type": kind, "title": _text(raw.get("title"))}
    if kind in ("quote", "text"):
        text = _text(raw.get("text"), MAX_TEXT)
        if not text:
            return None
        block.update(text=text, by=_text(raw.get("by", raw.get("author"))))
        return block
    items = _items(kind, raw.get("items", raw.get("data")))
    if not items:
        return None
    block.update(items=items, unit=_text(raw.get("unit"), 12))
    return block


def normalize(value) -> dict:
    value = value if isinstance(value, dict) else {"blocks": value} if isinstance(value, list) else {}
    given = value.get("blocks", value.get("sections"))
    blocks = [found for found in map(_block, given if isinstance(given, list) else []) if found][:MAX_BLOCKS]
    return {"title": _text(value.get("title")), "subtitle": _text(value.get("subtitle"), MAX_TEXT),
            "accent": accent(value.get("accent")), "source": _text(value.get("source"), MAX_TEXT), "blocks": blocks}


def parse(text: str) -> dict:
    """infographic.md read into the data (module docstring); unknown lines become text."""
    data: dict = {"title": "", "subtitle": "", "accent": "", "source": "", "blocks": []}
    current: dict | None = None
    heading, unit = "", ""

    def start(kind: str) -> dict:
        nonlocal current, heading, unit
        current = {"type": kind, "title": heading, "items": [], "unit": unit} if kind not in ("quote", "text") else \
            {"type": kind, "title": heading, "text": "", "by": ""}
        data["blocks"].append(current)
        heading, unit = "", ""
        return current

    for line in str(text or "").splitlines():
        if not line.strip():
            continue
        found_heading = _HEADING.match(line)
        if found_heading:
            if len(found_heading.group(1)) == 1 and not data["title"]:
                data["title"] = found_heading.group(2)
            else:
                heading, current = found_heading.group(2), None
            continue
        found = _LINE.match(line)
        key = found.group(1).lower() if found else ""
        parts = [part.strip() for part in found.group(2).split("|")] if found else []
        if key in ("source", "accent", "subtitle"):
            data[key] = found.group(2)
        elif key == "unit":
            unit = found.group(2)
            if current is not None and "unit" in current:
                current["unit"] = unit
        elif key == "quote":
            block = start("quote")
            block.update(text=parts[0], by=parts[1] if len(parts) > 1 else "")
            current = None
        elif key:
            kind = LINE_TYPES[key]
            block = current if current is not None and current["type"] == kind else start(kind)
            if kind == "stats":
                block["items"].append({"value": parts[0], "label": parts[1] if len(parts) > 1 else "",
                                       "note": parts[2] if len(parts) > 2 else ""})
            elif kind == "facts":
                block["items"].append({"text": found.group(2)})
            elif kind == "steps":
                block["items"].append({"title": parts[0], "text": " | ".join(parts[1:])})
            elif kind == "pictogram":
                if len(parts) > 1 and _OUT_OF.match(parts[0]):          # 'icons: 7/10 | label': no total part
                    parts.insert(1, "")
                block["items"].append({"value": parts[0], "total": parts[1] if len(parts) > 1 else "",
                                       "label": parts[2] if len(parts) > 2 else "",
                                       "icon": parts[3] if len(parts) > 3 else ""})
            else:
                block["items"].append({"label": parts[0], "value": parts[1] if len(parts) > 1 else ""})
        elif not data["blocks"] and not heading and not data["subtitle"] and data["title"]:
            data["subtitle"] = line.strip()
        else:
            block = current if current is not None and current["type"] == "text" else start("text")
            block["text"] = (block["text"] + " " + line.strip()).strip()
    return normalize(data)


def to_text(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    if data.get("subtitle"):
        lines.append(data["subtitle"])
    if data.get("accent") and data["accent"] != "blue":
        lines.append(f"accent: {data['accent']}")
    for block in data.get("blocks", []):
        lines.append("")
        if block.get("title"):
            lines.append(f"## {block['title']}")
        kind = block["type"]
        if kind == "text":
            lines.append(block["text"])
        elif kind == "quote":
            lines.append(f"quote: {block['text']}" + (f" | {block['by']}" if block.get("by") else ""))
        else:
            if block.get("unit"):
                lines.append(f"unit: {block['unit']}")
            for item in block["items"]:
                if kind == "stats":
                    lines.append(" | ".join(filter(None, [f"stat: {item['value']}", item["label"], item["note"]])))
                elif kind == "facts":
                    lines.append(f"fact: {item['text']}")
                elif kind == "steps":
                    lines.append(f"step: {item['title']}" + (f" | {item['text']}" if item["text"] else ""))
                elif kind == "pictogram":
                    icon = f" | {item['icon']}" if item["icon"] != "person" else ""
                    label = f" | {item['label']}" if item["label"] or icon else ""
                    lines.append(f"icons: {item['value']:g} | {item['total']:g}{label}{icon}")
                else:
                    key = {"bars": "bar", "share": "share", "pie": "pie", "donut": "donut", "line": "point"}[kind]
                    lines.append(f"{key}: {item['label']} | {item['value']:g}")
    if data.get("source"):
        lines += ["", f"source: {data['source']}"]
    return "\n".join(lines).strip() + "\n"
