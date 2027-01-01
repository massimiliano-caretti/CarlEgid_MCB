"""
The timeline kind's data: its simple source and the forgiving reader of a JSON one (kinds/timeline.py draws it).

  timeline.md   '# Title', an optional line under it (the subtitle), then one event per line:
                  'date | title | text'      a moment: 1969-07-20, 07/1969, 1969, 44 BC, 20 luglio 1969
                                             (timeline_dates.when reads them)
                  'from–to | title | text'   a period: 1914–1918, 1914-18, dal 1914 al 1918, XV secolo, anni '60
                  '## Category'              the events under it belong to it (coloured and filtered by it)
                  '#tag' in a line           a tag to filter by (several allowed)
                  '![alt](picture)' under an event   its picture: an asset of the AppliCE (/a/<id>/_assets/<asset>)
                                             or a small data: PNG / JPEG / GIF / WebP (image_refs.py), the alt text
                                             saying what it shows
                  '<https://...>' under an event      its link (an http(s) address; '[label](https://...)' and a
                                             bare address are read too)
                Forgiven: '-', '*', numbers before the line, **bold**, ':' / ' – ' / ' - ' instead of '|'
                ('1969: Moon landing'), a date with no separator ('1969 Moon landing'), the title and the date the
                other way round, the text missing, a line with no date under an event (more of its text).
  normalize(value)  the same data from JSON: {"title", "events" | "items" | "timeline": [{"date" | "start" | "year" |
                    "when", "end" | "to", "title" | "event" | "name", "text" | "description", "category", "tags",
                    "image" | "picture" (an address or {"src", "alt"}), "alt", "link" | "url"}]}
  parse(text)       {"title", "subtitle", "categories": [names], "events": [{"when", "start", "end", "approx",
                    "title", "text", "category", "tags"} and "image", "alt", "link" when it has them]}, the events in
                    time order
  to_markdown(data) the data written back as timeline.md
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.kinds.image_refs import clean_src
from engine.assistant.artifacts.kinds.timeline_dates import key, when

MAX_EVENTS = 600
MAX_TITLE = 160
MAX_TEXT = 1200
MAX_ALT = 300
MAX_LINK = 2000
_BULLET = re.compile(r"^\s*(?:[-*+•·▪–—]|\d{1,3}[.)](?=\s))\s*")
_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_TAG = re.compile(r"(?:^|\s)#([^\s#,;|]{1,32})")
_MARKS = re.compile(r"\*\*|__|`")
_SPLIT = re.compile(r"\s*(?::(?!\d)|\s[–—-]\s|\s[–—]|[–—]\s)\s*")
_PICTURE = re.compile(r"^!\[(.*)\]\(([^()\s]+)\)$")
_ADDRESS = re.compile(r"^https?://[^\s<>\"'`]+$", re.IGNORECASE)
_LINK = re.compile(r"^(?:<(\S+)>|\[[^\]]*\]\((\S+)\)|(https?://\S+))$", re.IGNORECASE)


def _clean(text, limit: int) -> str:
    if text is None or isinstance(text, (dict, list)):
        return ""
    return " ".join(_MARKS.sub("", str(text)).split())[:limit]


def _tags(text: str) -> tuple[str, list[str]]:
    tags = [tag.lower() for tag in _TAG.findall(text)]
    return _TAG.sub(" ", text).strip(), list(dict.fromkeys(tags))


def _event(date_text: str, title: str, text: str, category: str, tags: list[str]) -> dict | None:
    found = when(date_text)
    if found is None:
        return None
    start, end, approx = found
    title, text = _clean(title, MAX_TITLE), _clean(text, MAX_TEXT)
    if not title and text:
        title, text = text[:MAX_TITLE], text[MAX_TITLE:]
    return {"when": _clean(date_text, 60).strip(" :–—-"), "start": start, "end": end, "approx": approx,
            "title": title, "text": text, "category": category, "tags": tags}


def link_of(value) -> str:
    """An http(s) address, or "" (a page links only to the web, never to javascript: or a file)."""
    text = value.strip() if isinstance(value, str) else ""
    return text if len(text) <= MAX_LINK and _ADDRESS.match(text) else ""


def media_line(line: str) -> dict | None:
    """{"image", "alt"} or {"link"} from a line under an event ('![alt](picture)', '<https://...>'), or None; a
    picture from anywhere else than the AppliCE or a data: one is {} (the line is dropped)."""
    text = _BULLET.sub("", line.strip()) if line.strip().startswith(("- ", "* ")) else line.strip()
    picture = _PICTURE.match(text)
    if picture:
        src = clean_src(picture.group(2))
        return {"image": src, "alt": _clean(picture.group(1), MAX_ALT)} if src else {}
    found = _LINK.match(text)
    if found:
        address = link_of(next(group for group in found.groups() if group))
        return {"link": address} if address else None
    return None


def _media(event: dict, image, alt, link) -> dict:
    if isinstance(image, dict):
        image, alt = image.get("src", image.get("url")), image.get("alt", alt)
    src, address = clean_src(image), link_of(link)
    if src:
        event.update(image=src, alt=_clean(alt, MAX_ALT))
    if address:
        event["link"] = address
    return event


def _datey(text: str) -> bool:
    """A date, and not a bare one- or two-digit number (a line of text that starts with "3 missions")."""
    return not re.fullmatch(r"\s*\d{1,2}\s*", text) and when(text) is not None


def _leading_date(line: str) -> tuple[str, str] | None:
    """(the date, the rest) of a line that starts with a date and has no separator: '1969 Moon landing'."""
    words = line.split()
    for size in range(min(6, len(words) - 1), 0, -1):
        head = " ".join(words[:size])
        if _datey(head):
            return head, " ".join(words[size:])
    return None


def read_line(line: str, category: str) -> dict | None:
    """One event from one line, or None when the line holds no date."""
    body, tags = _tags(_BULLET.sub("", _MARKS.sub("", line)).strip())
    if "|" in body:
        parts = [part.strip() for part in body.split("|")]
        if when(parts[0]) is None and len(parts) > 1 and when(parts[1]) is not None:
            parts[0], parts[1] = parts[1], parts[0]                  # 'title | date | text'
        return _event(parts[0], parts[1] if len(parts) > 1 else "", " | ".join(parts[2:]), category, tags)
    pieces = _SPLIT.split(body, maxsplit=2)
    if len(pieces) > 1 and _datey(pieces[0]):
        return _event(pieces[0], pieces[1], pieces[2] if len(pieces) > 2 else "", category, tags)
    if _datey(body):
        return _event(body, "", "", category, tags)
    found = _leading_date(body)
    if found is not None:
        rest = _SPLIT.split(found[1], maxsplit=1)
        return _event(found[0], rest[0], rest[1] if len(rest) > 1 else "", category, tags)
    return None


def _ordered(events: list[dict]) -> list[dict]:
    return sorted(events, key=lambda event: (key(event["start"]), key(event["end"] or event["start"]),
                                             event["title"]))[:MAX_EVENTS]


def _categories(events: list[dict]) -> list[str]:
    return list(dict.fromkeys(event["category"] for event in events if event["category"]))


def parse(text: str) -> dict:
    title, subtitle, category, events = "", "", "", []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith(("<!--", "```")) or len(events) >= MAX_EVENTS * 2:
            continue
        heading = _HEADING.match(line)
        if heading and len(heading.group(1)) == 1 and not title and not events:
            title = _clean(heading.group(2), MAX_TITLE)
            continue
        if heading and when(heading.group(2)) is None:
            category = _clean(heading.group(2), 60).rstrip(":")
            continue
        media = None if heading or not events else media_line(line)
        if media is not None:                                         # a picture or a link of the event above
            events[-1].update(media)
            continue
        event = read_line(heading.group(2) if heading else line, category)
        if event is not None:
            events.append(event)
        elif events:                                                  # a line under an event: more of its text
            more = _clean(_BULLET.sub("", line), MAX_TEXT)
            events[-1]["text"] = (events[-1]["text"] + " " + more).strip()[:MAX_TEXT]
        elif not subtitle and not line.startswith("#"):
            subtitle = _clean(line, MAX_TITLE)
    ordered = _ordered(events)
    return {"title": title, "subtitle": subtitle, "categories": _categories(ordered), "events": ordered}


def _stamp(given) -> str:
    """A date given as text, a number or a point {"y", "m", "d"} (this kind's own JSON) as text."""
    if isinstance(given, dict) and isinstance(given.get("y"), int):
        year = given["y"]
        parts = [f"{abs(year)}"] + [f"{given[name]:02d}" for name in ("m", "d") if isinstance(given.get(name), int)]
        return "-".join(parts) + (" BC" if year < 0 else "")
    return "" if isinstance(given, (dict, list)) else str(given)


def normalize(value) -> dict:
    if isinstance(value, list):
        value = {"events": value}
    if not isinstance(value, dict):
        value = {}
    raw = next((value[name] for name in ("events", "items", "timeline", "entries") if isinstance(value.get(name), list)),
               [])
    events = []
    for item in raw[:MAX_EVENTS * 2]:
        if not isinstance(item, dict):
            found = read_line(str(item), "") if isinstance(item, str) else None
        else:
            date = next((_stamp(item[name]) for name in ("when", "date", "start", "year", "from") if item.get(name)), "")
            end = "" if item.get("when") else next((_stamp(item[name]) for name in ("end", "to", "until")
                                                    if item.get(name)), "")
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            found = _event(f"{date} – {end}" if end else date,
                           next((item[name] for name in ("title", "event", "name", "label") if item.get(name)), ""),
                           next((item[name] for name in ("text", "description", "details") if item.get(name)), ""),
                           _clean(item.get("category") or item.get("group"), 60),
                           [_clean(tag, 32).lower().lstrip("#") for tag in tags if _clean(tag, 32)])
            if found is not None:
                _media(found, next((item[name] for name in ("image", "picture", "img", "media") if item.get(name)), ""),
                       item.get("alt") or item.get("caption") or "", item.get("link") or item.get("url") or "")
        if found is not None:
            events.append(found)
    ordered = _ordered(events)
    return {"title": _clean(value.get("title"), MAX_TITLE), "subtitle": _clean(value.get("subtitle"), MAX_TITLE),
            "categories": _categories(ordered), "events": ordered}


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    if data.get("subtitle"):
        lines.append(data["subtitle"])
    groups = [""] + list(data.get("categories", []))
    for group in groups:
        chosen = [event for event in data["events"] if event["category"] == group]
        if not chosen:
            continue
        if group:
            lines += ["", f"## {group}"]
        for event in chosen:
            tags = "".join(f" #{tag}" for tag in event["tags"])
            text = f" | {event['text']}" if event["text"] else ""
            lines.append(f"{event['when']} | {event['title']}{text}{tags}")
            if event.get("image"):
                lines.append(f"![{event.get('alt', '')}]({event['image']})")
            if event.get("link"):
                lines.append(f"<{event['link']}>")
    return "\n".join(lines).strip() + "\n"
