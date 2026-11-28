"""
Timelines: events with dates from deep time to today, read and written in the formats historians use, and drawn.

Dates (parse_point) are kept as the text the user gave AND as a decimal astronomical year used for ordering and drawing:
  "1492-10-12", "1492-10", "1492"         Gregorian / historical years (the calendar is the one written by the user)
  "44 BC", "44 a.C.", "-43"               BC years (historical "44 BC" = astronomical -43; there is no year 0)
  "10000 BP"                              years before present (1950, the radiocarbon convention)
  "66 Ma", "4.54 Ga", "2.5 Mya", "300 ka" millions / billions / thousands of years ago (from 1950)
  "c. 1450", "ca. 1450", "circa 1450", "~1450"   marked approximate
A date that cannot be read is an ERROR of that event (never guessed).

Formats:
  TimelineJS JSON  {"title": {...}, "events": [{"start_date": {"year", "month", "day", "display_date"}, "end_date",
                   "text": {"headline", "text"}, "group", "media": {"url", "credit", "caption"}}]} (read / write)
  TimelineJS CSV   the columns of the TimelineJS Google Sheet template (Year, Month, Day, ..., Headline, Text, Media,
                   ..., Group) (read / write)
  PNG              one lane per group (countries, themes: the comparison), ranges as bars, single dates as dots; the
                   axis is linear, or logarithmic in "years ago" when the span reaches deep time
  HTML             one self-contained page (inline SVG + the table of events with their sources): no script, no CDN
Every event may carry a `source` (URL or reference): events without one are listed as UNVERIFIED in the report.
"""

from __future__ import annotations

import csv
import html
import io
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

PRESENT = 1950.0                          # "before present" convention (radiocarbon), also used for Ma / Ga
MAX_EVENTS = 2000
DEEP_TIME_SPAN = 100_000                  # years: beyond this the axis is logarithmic in years ago
TIMELINEJS_COLUMNS = ("Year", "Month", "Day", "Time", "End Year", "End Month", "End Day", "End Time", "Display Date",
                      "Headline", "Text", "Media", "Media Credit", "Media Caption", "Media Thumbnail", "Type", "Group",
                      "Background")


class TimelineError(ValueError):
    """The timeline cannot be built or read (the text says why)."""


@dataclass
class Point:
    text: str                             # as given
    year: float                           # decimal astronomical year (ordering and drawing)
    month: int | None = None
    day: int | None = None
    approximate: bool = False
    deep: bool = False                    # given as years ago (BP / ka / Ma / Ga)

    @property
    def whole_year(self) -> int:
        return math.floor(self.year)


@dataclass
class Event:
    title: str
    start: Point
    end: Point | None = None
    group: str = ""
    text: str = ""
    source: str = ""
    media: str = ""


@dataclass
class Timeline:
    title: str = ""
    events: list[Event] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def groups(self) -> list[str]:
        return list(dict.fromkeys(event.group for event in self.events))

    @property
    def unverified(self) -> list[Event]:
        return [event for event in self.events if not event.source.strip()]


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #

APPROX = re.compile(r"^\s*(?:c\.|ca\.?|circa|about|~)\s*", re.IGNORECASE)
AGO = re.compile(r"^\s*([\d.,]+)\s*(ga|gya|byr|ma|mya|myr|ka|kya|bp|years ago|anni fa)\s*$", re.IGNORECASE)
AGO_FACTOR = {"ga": 1e9, "gya": 1e9, "byr": 1e9, "ma": 1e6, "mya": 1e6, "myr": 1e6, "ka": 1e3, "kya": 1e3, "bp": 1.0,
              "years ago": 1.0, "anni fa": 1.0}
BC = re.compile(r"\s*(?:b\.?\s?c\.?(?:\s?e\.?)?|a\.?\s?c\.?(?:\s?n\.?)?|avanti cristo)\s*$", re.IGNORECASE)
AD = re.compile(r"^\s*(?:a\.?d\.?|d\.?c\.?)\s*|\s*(?:a\.?d\.?|c\.?e\.?|d\.?c\.?)\s*$", re.IGNORECASE)
YMD = re.compile(r"^\s*(-?\d{1,9})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s*$")


def _number(text: str) -> float:
    text = text.strip()
    # "10,000 BP" / "1,234,567": commas between groups of three digits separate thousands;
    # "4,54 Ga" / "2,5 Ma": any other single comma is the Italian decimal comma
    if "," in text and "." not in text and not re.fullmatch(r"\d{1,3}(?:,\d{3})+", text) \
            and re.fullmatch(r"\d+,\d+", text):
        text = text.replace(",", ".")
    return float(text.replace(",", ""))


def parse_point(value) -> Point:
    """A date of a timeline (see the module docstring); TimelineError when it cannot be read."""
    if isinstance(value, dict):                         # TimelineJS {"year", "month", "day", "display_date"}
        try:
            year = int(str(value["year"]).strip())
        except (KeyError, ValueError) as exc:
            raise TimelineError(f"date without a year: {value!r}") from exc
        month = int(value["month"]) if str(value.get("month", "")).strip() else None
        day = int(value["day"]) if str(value.get("day", "")).strip() else None
        return Point(str(value.get("display_date") or year), _decimal(year, month, day), month, day,
                     deep=year < -DEEP_TIME_SPAN)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return Point(str(value), float(value))
    original = str(value or "").strip()
    if not original:
        raise TimelineError("empty date")
    text = original
    approximate = bool(APPROX.match(text))
    text = APPROX.sub("", text)
    match = AGO.match(text)
    if match:
        try:
            ago = _number(match.group(1)) * AGO_FACTOR[match.group(2).lower()]
        except ValueError as exc:
            raise TimelineError(f"date not readable: {original!r}") from exc
        return Point(original, PRESENT - ago, approximate=approximate, deep=True)
    bc = bool(BC.search(text))
    text = AD.sub("", BC.sub("", text))
    match = YMD.match(text)
    if not match:
        raise TimelineError(f"date not readable: {original!r} (e.g. 1492-10-12, 44 BC, 10000 BP, 66 Ma)")
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) else None
    day = int(match.group(3)) if match.group(3) else None
    if bc:
        if year <= 0:
            raise TimelineError(f"{original!r}: a BC year starts from 1 (there is no year 0)")
        year = 1 - year
    if month is not None and not 1 <= month <= 12:
        raise TimelineError(f"{original!r}: month {month} does not exist")
    if day is not None and not 1 <= day <= 31:
        raise TimelineError(f"{original!r}: day {day} does not exist")
    return Point(original, _decimal(year, month, day), month, day, approximate)


def _decimal(year: int, month: int | None, day: int | None) -> float:
    return year + ((month or 1) - 1) / 12 + ((day or 1) - 1) / 365.25


def display(point: Point) -> str:
    """The date as a reader expects it ("44 BC", "66 million years ago", "c. 1450")."""
    prefix = "c. " if point.approximate else ""
    if point.deep:
        ago = PRESENT - point.year
        for factor, unit in ((1e9, "billion years ago"), (1e6, "million years ago"), (1e3, "thousand years ago")):
            if ago >= factor:
                return f"{prefix}{ago / factor:g} {unit}"
        return f"{prefix}{ago:g} years ago"
    year = point.whole_year
    text = f"{1 - year} BC" if year <= 0 else str(year)
    if point.month and year > 0:
        text = f"{year}-{point.month:02d}" + (f"-{point.day:02d}" if point.day else "")
    elif point.month:
        text += f" ({point.month:02d}" + (f"-{point.day:02d}" if point.day else "") + ")"
    return prefix + text


# --------------------------------------------------------------------------- #
# Building
# --------------------------------------------------------------------------- #

def from_spec(spec) -> Timeline:
    """{"title", "events": [{"title"/"headline", "start"/"date", "end", "group", "text", "source", "media"}]}."""
    if isinstance(spec, list):
        spec = {"events": spec}
    if not isinstance(spec, dict):
        raise TimelineError("give {\"title\", \"events\": [...]}")
    if "events" in spec and spec["events"] and isinstance(spec["events"][0], dict) and "start_date" in spec["events"][0]:
        return from_timelinejs(spec)
    timeline = Timeline(str(spec.get("title") or ""))
    for number, item in enumerate(list(spec.get("events") or [])[:MAX_EVENTS], 1):
        if not isinstance(item, dict):
            timeline.errors.append(f"event {number}: not an object")
            continue
        title = str(item.get("title") or item.get("headline") or "").strip()
        try:
            start = parse_point(item.get("start", item.get("date", item.get("year"))))
            end = parse_point(item["end"]) if str(item.get("end") or "").strip() else None
        except TimelineError as exc:
            timeline.errors.append(f"event {number} ({title or 'untitled'}): {exc}")
            continue
        if end is not None and end.year < start.year:
            timeline.errors.append(f"event {number} ({title}): it ends before it starts")
            continue
        timeline.events.append(Event(title or f"event {number}", start, end, str(item.get("group") or "").strip(),
                                     str(item.get("text") or "").strip(), str(item.get("source") or "").strip(),
                                     str(item.get("media") or "").strip()))
    if len(spec.get("events") or []) > MAX_EVENTS:
        timeline.errors.append(f"only the first {MAX_EVENTS} events were read")
    timeline.events.sort(key=lambda e: e.start.year)
    return timeline


def from_timelinejs(data: dict) -> Timeline:
    title = data.get("title") or {}
    heading = str((title.get("text") or {}).get("headline") or "") if isinstance(title, dict) else ""
    events = []
    for item in data.get("events") or []:
        text = item.get("text") or {}
        media = item.get("media") or {}
        events.append({"title": _strip_tags(text.get("headline", "")), "start": item.get("start_date"),
                       "end": item.get("end_date") or "", "group": item.get("group", ""),
                       "text": _strip_tags(text.get("text", "")), "media": media.get("url", ""),
                       "source": media.get("credit", "") or item.get("source", "")})
    timeline = Timeline(_strip_tags(heading))
    built = from_spec({"title": heading, "events": [e for e in events if e["start"]]})
    timeline.events, timeline.errors = built.events, built.errors
    return timeline


def _strip_tags(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).split())


def read_file(path: Path) -> Timeline:
    """A TimelineJS JSON or CSV file (or CarlEgid's own {"events": [...]})."""
    data = path.read_bytes()[:20 * 1024 * 1024]
    text = data.decode("utf-8-sig", errors="replace")
    if path.suffix.lower() == ".csv":
        return read_csv(text)
    try:
        return from_spec(json.loads(text))
    except ValueError as exc:
        raise TimelineError(f"not a timeline JSON: {exc}") from exc


def read_csv(text: str) -> Timeline:
    try:
        rows = list(csv.DictReader(io.StringIO(text)))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise TimelineError(f"unreadable CSV: {exc}") from None
    events = []
    for row in rows:
        row = {str(k or "").strip(): str(v or "").strip() for k, v in row.items()}
        if not row.get("Year"):
            continue
        start = {"year": row["Year"], "month": row.get("Month", ""), "day": row.get("Day", ""),
                 "display_date": row.get("Display Date", "")}
        end = ({"year": row["End Year"], "month": row.get("End Month", ""), "day": row.get("End Day", "")}
               if row.get("End Year") else "")
        events.append({"title": row.get("Headline", ""), "start": start, "end": end, "group": row.get("Group", ""),
                       "text": _strip_tags(row.get("Text", "")), "media": row.get("Media", ""),
                       "source": row.get("Media Credit", "")})
    return from_spec({"events": events})


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _tjs_date(point: Point) -> dict:
    date = {"year": point.whole_year}
    if point.month:
        date["month"] = point.month
    if point.day:
        date["day"] = point.day
    date["display_date"] = display(point)
    return date


def to_timelinejs(timeline: Timeline) -> dict:
    events = []
    for event in timeline.events:
        item = {"start_date": _tjs_date(event.start),
                "text": {"headline": html.escape(event.title), "text": html.escape(event.text)}}
        if event.end is not None:
            item["end_date"] = _tjs_date(event.end)
        if event.group:
            item["group"] = event.group
        if event.media or event.source:
            item["media"] = {"url": event.media, "credit": html.escape(event.source)}
        events.append(item)
    data = {"events": events}
    if timeline.title:
        data["title"] = {"text": {"headline": html.escape(timeline.title), "text": ""}}
    return data


def to_csv(timeline: Timeline) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=TIMELINEJS_COLUMNS)
    writer.writeheader()
    for event in timeline.events:
        row = {"Year": event.start.whole_year, "Month": event.start.month or "", "Day": event.start.day or "",
               "Display Date": display(event.start), "Headline": event.title, "Text": event.text,
               "Media": event.media, "Media Credit": event.source, "Group": event.group}
        if event.end is not None:
            row.update({"End Year": event.end.whole_year, "End Month": event.end.month or "",
                        "End Day": event.end.day or ""})
        writer.writerow(row)
    return out.getvalue()


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #

class Axis:
    """Year -> x. Linear, or logarithmic in years before the latest date when the span reaches deep time."""

    def __init__(self, timeline: Timeline, left: float, right: float):
        values = [e.start.year for e in timeline.events] + [e.end.year for e in timeline.events if e.end]
        self.low, self.high = min(values), max(values)
        self.log = self.high - self.low >= DEEP_TIME_SPAN
        self.reference = self.high + max(1.0, (self.high - self.low) * 1e-6)     # "now" of the log axis
        if not self.log and self.high - self.low < 1:
            self.low, self.high = self.low - 0.5, self.high + 0.5
        pad = (self.high - self.low) * 0.03
        if not self.log:
            self.low, self.high = self.low - pad, self.high + pad
        self.left, self.right = left, right

    def _t(self, year: float) -> float:
        if self.log:
            return -math.log10(max(self.reference - year, 1e-9))
        return year

    def x(self, year: float) -> float:
        lo, hi = self._t(self.low), self._t(self.high)
        span = (hi - lo) or 1.0
        return self.left + (self._t(year) - lo) / span * (self.right - self.left)

    def ticks(self) -> list[tuple[float, str]]:
        if self.log:
            ago_max = self.reference - self.low
            result = []
            exponent = 0
            while 10 ** exponent <= ago_max * 1.0001:
                ago = 10 ** exponent
                if self.low <= self.reference - ago <= self.high:
                    result.append((self.reference - ago, _ago_label(ago)))
                exponent += 1
            return result
        span = self.high - self.low
        step = 10 ** math.floor(math.log10(span / 6)) if span > 0 else 1
        for factor in (1, 2, 5, 10):
            if span / (step * factor) <= 8:
                step *= factor
                break
        step = max(step, 1)
        first = math.ceil(self.low / step) * step
        result = []
        value = first
        while value <= self.high:
            year = int(value)
            result.append((value, f"{1 - year} BC" if year <= 0 else str(year)))
            value += step
        return result


def _ago_label(ago: float) -> str:
    for factor, unit in ((1e9, "Ga"), (1e6, "Ma"), (1e3, "ka")):
        if ago >= factor:
            return f"{ago / factor:g} {unit}"
    return f"{ago:g} y ago"


PALETTE = ((0, 121, 140), (209, 73, 91), (48, 99, 142), (237, 174, 73), (102, 161, 130), (141, 106, 159),
           (224, 122, 95), (61, 64, 91))


def render_png(timeline: Timeline, target: Path, width: int = 1400) -> Path:
    """One lane per group, ranges as bars, single dates as dots, titles next to them."""
    from PIL import Image, ImageDraw, ImageFont

    if not timeline.events:
        raise TimelineError("no events to draw")
    scale = 2
    groups = timeline.groups or [""]
    rows_per_group = {g: [] for g in groups}
    for event in timeline.events:
        rows_per_group[event.group].append(event)
    row_h, header, margin, lane_gap = 26, 70, 40, 16
    lane_heights = {g: max(1, len(events)) * row_h + lane_gap for g, events in rows_per_group.items()}
    height = header + sum(lane_heights.values()) + 60
    image = Image.new("RGB", (width * scale, height * scale), (248, 249, 251))
    draw = ImageDraw.Draw(image)

    def font(size):
        try:
            return ImageFont.load_default(size=size * scale)
        except TypeError:
            return ImageFont.load_default()

    small, normal, big = font(11), font(13), font(18)
    label_w = 150 if any(groups) else 0
    axis = Axis(timeline, (margin + label_w) * scale, (width - margin) * scale)
    draw.text((margin * scale, 18 * scale), timeline.title or "Timeline", fill=(30, 30, 30), font=big)
    if axis.log:
        draw.text((margin * scale, 42 * scale), "logarithmic axis: years before the latest date", fill=(90, 90, 90),
                  font=small)
    bottom = (height - 40) * scale
    for value, label in axis.ticks():
        x = axis.x(value)
        draw.line([(x, header * scale), (x, bottom)], fill=(222, 225, 230), width=scale)
        draw.text((x + 3 * scale, bottom + 6 * scale), label, fill=(80, 80, 80), font=small)
    y = header
    for index, group in enumerate(groups):
        colour = PALETTE[index % len(PALETTE)]
        if group:
            draw.text((margin * scale, (y + 4) * scale), group[:22], fill=colour, font=normal)
        for row, event in enumerate(rows_per_group[group]):
            cy = (y + row * row_h + row_h / 2) * scale
            x0 = axis.x(event.start.year)
            if event.end is not None:
                x1 = max(axis.x(event.end.year), x0 + 3 * scale)
                draw.rounded_rectangle([x0, cy - 6 * scale, x1, cy + 6 * scale], radius=3 * scale, fill=colour)
            else:
                x1 = x0
                draw.ellipse([x0 - 5 * scale, cy - 5 * scale, x0 + 5 * scale, cy + 5 * scale], fill=colour)
            label = f"{event.title} ({display(event.start)}" + (f" - {display(event.end)})" if event.end else ")")
            if not event.source:
                label += " *"
            text_w = draw.textlength(label, font=small)
            tx = x1 + 6 * scale if x1 + 6 * scale + text_w < axis.right else max(axis.left, x0 - 6 * scale - text_w)
            draw.text((tx, cy - 7 * scale), label, fill=(40, 40, 40), font=small)
        y += lane_heights[group]
        draw.line([(margin * scale, (y - lane_gap / 2) * scale), ((width - margin) * scale, (y - lane_gap / 2) * scale)],
                  fill=(205, 208, 214), width=scale)
    if timeline.unverified:
        draw.text((margin * scale, (height - 18) * scale), "* no source given: unverified", fill=(150, 60, 60),
                  font=small)
    image = image.resize((width, height), Image.LANCZOS)
    image.save(target, "PNG")
    return target


def render_html(timeline: Timeline, width: int = 1200) -> str:
    """A self-contained page: inline SVG (hover titles) + the table of events with their sources."""
    if not timeline.events:
        raise TimelineError("no events to draw")
    groups = timeline.groups or [""]
    row_h, header, margin = 24, 40, 30
    label_w = 150 if any(groups) else 0
    axis = Axis(timeline, margin + label_w, width - margin - 220)
    rows = []
    y = header
    parts = []
    for index, group in enumerate(groups):
        colour = "#%02x%02x%02x" % PALETTE[index % len(PALETTE)]
        events = [e for e in timeline.events if e.group == group]
        if group:
            parts.append(f'<text x="{margin}" y="{y + 16}" fill="{colour}" font-weight="bold">'
                         f'{html.escape(group[:24])}</text>')
        for row, event in enumerate(events):
            cy = y + row * row_h + row_h / 2
            x0 = axis.x(event.start.year)
            when = display(event.start) + (f" - {display(event.end)}" if event.end else "")
            tip = html.escape(f"{event.title} ({when})" + (f"\n{event.text}" if event.text else ""))
            if event.end is not None:
                x1 = max(axis.x(event.end.year), x0 + 3)
                shape = f'<rect x="{x0:.1f}" y="{cy - 6:.1f}" width="{x1 - x0:.1f}" height="12" rx="3" fill="{colour}">'
            else:
                x1 = x0
                shape = f'<circle cx="{x0:.1f}" cy="{cy:.1f}" r="5" fill="{colour}">'
            parts.append(f"<g>{shape}<title>{tip}</title></{shape.split()[0][1:]}>"
                         f'<text x="{x1 + 7:.1f}" y="{cy + 4:.1f}" font-size="12">{html.escape(event.title)}'
                         f"{'' if event.source else ' *'}</text></g>")
            source = (f'<a href="{html.escape(event.source)}">{html.escape(event.source)}</a>'
                      if event.source.startswith(("http://", "https://")) else html.escape(event.source))
            rows.append(f"<tr><td>{html.escape(when)}</td><td>{html.escape(group)}</td><td>{html.escape(event.title)}"
                        f"</td><td>{html.escape(event.text)}</td><td>{source or '<em>unverified</em>'}</td></tr>")
        y += max(1, len(events)) * row_h + 14
    height = y + 30
    for value, label in axis.ticks():
        x = axis.x(value)
        parts.insert(0, f'<line x1="{x:.1f}" y1="{header}" x2="{x:.1f}" y2="{height - 24}" stroke="#dde1e6"/>'
                        f'<text x="{x + 3:.1f}" y="{height - 8}" font-size="11" fill="#555">{html.escape(label)}</text>')
    title = html.escape(timeline.title or "Timeline")
    note = "<p>Logarithmic axis: years before the latest date.</p>" if axis.log else ""
    return (f"<!doctype html><html><head><meta charset=\"utf-8\"><title>{title}</title><style>"
            "body{font-family:sans-serif;margin:16px;background:#f8f9fb;color:#222}table{border-collapse:collapse;"
            "margin-top:16px}td,th{border:1px solid #ccd;padding:4px 8px;vertical-align:top;font-size:13px}"
            "svg{background:#fff;border:1px solid #dde;max-width:100%}</style></head><body>"
            f"<h1>{title}</h1>{note}<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{width}\" height=\"{height}\" "
            f"viewBox=\"0 0 {width} {height}\" font-family=\"sans-serif\">{''.join(parts)}</svg>"
            "<p>* no source given: unverified.</p><table><tr><th>Date</th><th>Group</th><th>Event</th><th>Notes</th>"
            f"<th>Source</th></tr>{''.join(rows)}</table></body></html>")


def summary(timeline: Timeline) -> str:
    lines = [f"Timeline {timeline.title!r}: {len(timeline.events)} events"
             + (f" in {len(timeline.groups)} groups ({', '.join(g or '-' for g in timeline.groups)})"
                if any(timeline.groups) else "")]
    if timeline.events:
        first, last = timeline.events[0], max(timeline.events, key=lambda e: (e.end or e.start).year)
        lines.append(f"From {display(first.start)} ({first.title}) to {display((last.end or last.start))} ({last.title}).")
    if timeline.unverified:
        lines.append("UNVERIFIED (no source given): " + "; ".join(e.title for e in timeline.unverified[:20]))
    lines += [f"Not included: {error}" for error in timeline.errors[:20]]
    return "\n".join(lines)
