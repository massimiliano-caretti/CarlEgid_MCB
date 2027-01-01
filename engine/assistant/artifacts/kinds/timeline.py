"""
The timeline kind ("Cronologia"): events on a time axis, moments and periods, coloured and filtered by category or
tag, scrolled and zoomed; a vertical list on a phone.

  timeline.md   the simple source (timeline_text.parse): '# Title', a subtitle line, then 'date | title | text' or
                'from–to | title | text' lines, '## Category' headings, '#tag' words. JSON written as its content is
                read forgivingly (timeline_text.normalize) and kept as timeline.md
  render        {"index.html": the page, the source kept}: every event is drawn here, escaped, as a vertical list
                (dates, titles, texts, categories, a break where years pass with nothing), which is the page without
                the script and on a narrow screen. assets/timeline.js draws the axis on a wide one (assets/
                timeline_axis.js: positions in time with long empty stretches folded, ticks, cards in rows that never
                overlap, periods as bars): scroll or drag along it, zoom (buttons, Ctrl + wheel, pinch, + / -), the
                arrows go from event to event, Enter shows its whole text (with its picture and link); the chips
                filter by category and tag. Story steps through the events one at a time, large, with their picture
                and text (previous / next, the arrows, a swipe on touch; Escape returns), the timeline following
  editor        for the owner or an editor only (kinds/edit_kit.py, assets/timeline_edit.js): add, edit, duplicate and
                delete events (the date checked as it is typed by assets/timeline_dates.js, the same reading as
                timeline_dates.py), the title, text, category and tags, a picture (the asset store, files.add, or a
                small data: one; its alt text required) and a link; the timeline beside it is drawn again as you
                type; saved as timeline.md
  EXPORTS       html (the page), png (the whole timeline as drawn, light) and png-dark (dark), pdf (the list, A4
                landscape, a page never splitting an event), md (timeline.md), json (the data), csv (one row an
                event); the pictures of the asset store ride in the png / pdf / html as data: addresses
"""

from __future__ import annotations

import csv
import io
import json
from functools import cache
from html import escape
from urllib.parse import urlsplit

from engine.assistant.artifacts.kinds import edit_kit, image_refs, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool
from engine.assistant.artifacts.kinds.theme import json_island
from engine.assistant.artifacts.kinds.timeline_dates import value
from engine.assistant.artifacts.kinds.timeline_text import normalize, parse, to_markdown
from engine.core.i18n import mark

ENTRY = "timeline.md"
PALETTE = 8
GAP_FACTOR = 4                       # a stretch this many times the usual one between events gets a break mark
LABELS = (
    mark("Timeline"), mark("Filter"), mark("All"), mark("Zoom in"), mark("Zoom out"), mark("Fit to screen"),
    mark("{shown} of {total} events"), mark("{year} BCE"), mark("This timeline has no events yet."), mark("Keys"),
    mark("previous / next"), mark("zoom"), mark("fit"), mark("show the text"), mark("Story"),
    mark("Previous event"), mark("Next event"), mark("Close the story"), mark("opens in a new tab"),
)
# the editor's labels (assets/timeline_edit.js)
EDIT_LABELS = (
    mark("Subtitle"), mark("Add an event"), mark("Date or period"), mark("Text"), mark("Category"),
    mark("Tags (separated by spaces)"), mark("Write the date"),
    mark("Write a date such as 1969-07-20, 07/1969, 1969 or 44 BC, or a period such as 1914 – 1918"),
    mark("A category cannot be a date"), mark("Timeline"), mark("Filter"), mark("All"),
    mark("This timeline has no events yet."), mark("Picture"), mark("Add a picture"), mark("Change the picture"),
    mark("Remove the picture"), mark("Alt text: what the picture shows"), mark("Describe the picture for those who cannot see it"),
    mark("Link (optional)"), mark("Write a whole address, starting with https://"), mark("Not an image"),
    mark("The image is too large (at most {size} MB)"), mark("Adding the image…"),
)
EDIT_SCRIPTS = ("picture_files.js", "timeline_dates.js", "timeline_edit.js")
EDIT_STYLES = ("timeline_edit.css",)


def read(source: Source) -> tuple[dict, list[str]]:
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"a timeline needs {ENTRY}: lines 'date | title | text' (1969-07-20, 1914–1918, 44 BC)"]
    if lenient.looks_like_json(text):
        found, problems = lenient.loads(text, ENTRY)
        return normalize(found), problems
    data = parse(text)
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "<!--"))]
    problems = [] if data["events"] or len(lines) <= 1 else [
        f"{ENTRY}: no event found (one per line: 'date | title | text', e.g. '1969-07-20 | Moon landing | Apollo 11')"]
    return data, problems


def load(source: Source) -> dict:
    return read(source)[0]


def slot(index: int, count: int) -> int:
    """The colour (1..8) of the index-th of `count` categories: never cycled, past the 7th of more than 8 they share
    the 8th (the "Other" colour); the names keep telling them apart."""
    return min(index, PALETTE - 1) + 1 if count > PALETTE else index + 1


def colour_of(data: dict, event: dict) -> int:
    """0 for an event with no category, else 1..8 by the category's order."""
    if not event["category"]:
        return 0
    return slot(data["categories"].index(event["category"]), len(data["categories"]))


def _gaps(events: list[dict]) -> set[int]:
    """The indices of the events after a long empty stretch (a break mark before them)."""
    times = [value(event["start"]) for event in events]
    steps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    if len(steps) < 3:
        return set()
    usual = steps[len(steps) // 2]
    return {index for index in range(1, len(times)) if times[index] - times[index - 1] > max(GAP_FACTOR * usual, 1)}


def host(link: str) -> str:
    """The site a link goes to, as the page shows it (en.wikipedia.org)."""
    name = urlsplit(link).hostname or ""
    return name[4:] if name.startswith("www.") else name


def _media(event: dict, src: str) -> str:
    picture = (f'<figure class="tl-pic"><img src="{escape(src)}" alt="{escape(event.get("alt") or event["title"])}" '
               'loading="lazy" decoding="async"></figure>') if src else ""
    link = (f'<p class="tl-link"><a href="{escape(event["link"])}" target="_blank" rel="noopener noreferrer">'
            f'{escape(host(event["link"]))} ↗</a></p>') if event.get("link") else ""
    return picture + link


def _event(data: dict, event: dict, index: int, src: str = "") -> str:
    colour = colour_of(data, event)
    tags = "".join(f'<span class="tl-tag">#{escape(tag)}</span>' for tag in event["tags"])
    category = f'<span class="tl-cat">{escape(event["category"])}</span>' if event["category"] else ""
    text = f'<p class="tl-text">{escape(event["text"])}</p>' if event["text"] else ""
    when = ("≈ " if event["approx"] else "") + event["when"]
    period = " tl-period" if event["end"] else ""
    meta = f'<p class="tl-meta">{category}{tags}</p>' if category or tags else ""
    return (f'<li class="tl-ev tl-c{colour}{period}" data-i="{index}"><span class="tl-dot" aria-hidden="true"></span>'
            f'<div class="tl-card"><time>{escape(when)}</time><h2>{escape(event["title"] or when)}</h2>{text}'
            f'{_media(event, src)}{meta}</div></li>')


def _chips(data: dict) -> str:
    tags = list(dict.fromkeys(tag for event in data["events"] for tag in event["tags"]))
    if len(data["categories"]) + len(tags) < 2:
        return ""
    cats = "".join(f'<button type="button" class="tl-chip tl-c{slot(index, len(data["categories"]))}" data-cat="{escape(name)}" '
                   f'aria-pressed="false"><span class="tl-swatch" aria-hidden="true"></span>{escape(name)}</button>'
                   for index, name in enumerate(data["categories"]))
    marks = "".join(f'<button type="button" class="tl-chip tl-chip-tag" data-tag="{escape(tag)}" aria-pressed="false">'
                    f'#{escape(tag)}</button>' for tag in tags)
    return (f'<div class="tl-filters" role="group" data-t-label="Filter" aria-label="Filter" hidden>'
            f'<button type="button" class="tl-chip tl-all" aria-pressed="true">{span("All")}</button>{cats}{marks}</div>')


def _ymd(point: dict) -> list:
    """[year, month or None, day or None]: the page writes a dated moment in the viewer's language."""
    return [point["y"], point["m"], point["d"]]


def _payload(data: dict, name: str) -> str:
    events = [{"i": index, "t0": value(event["start"]), "t1": value(event["end"]) if event["end"] else None,
               "y0": event["start"]["y"], "y1": event["end"]["y"] if event["end"] else None,
               "p0": _ymd(event["start"]), "p1": _ymd(event["end"]) if event["end"] else None,
               "when": ("≈ " if event["approx"] else "") + event["when"], "title": event["title"] or event["when"],
               "text": event["text"], "cat": event["category"], "c": colour_of(data, event), "tags": event["tags"],
               **({"pic": 1, "alt": event.get("alt") or ""} if event.get("image") else {}),
               **({"link": event["link"], "host": host(event["link"])} if event.get("link") else {})}
              for index, event in enumerate(data["events"])]
    return json_island(json.dumps({"title": name, "events": events}, ensure_ascii=False))


def render_page(source: Source, title: str = "", marker: str = "", exported: bool = False, theme: str = "",
                paper: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports. An export (`exported`) carries
    its pictures as data: addresses (the asset store's given as _assets/<id>); `theme` "light" / "dark" fixes it;
    `paper` (the pdf export) sets the page size."""
    data = load(source)
    name = data["title"] or title.strip() or "Timeline"
    breaks = _gaps(data["events"])

    def src(event: dict) -> str:
        found = event.get("image") or ""
        return (image_refs.inline(found, source) if exported else found) if found else ""

    items = "".join(('<li class="tl-gap" aria-hidden="true"></li>' if index in breaks else "")
                    + _event(data, event, index, src(event)) for index, event in enumerate(data["events"]))
    subtitle = f'<p class="tl-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    empty = "" if data["events"] else f'<p class="tl-empty">{span("This timeline has no events yet.")}</p>'
    tool = '<button type="button" class="tl-{0}" data-t-label="{1}" data-t-title="{1}" aria-label="{1}" title="{1}">{2}</button>'
    tools = (f'<div class="tl-tools" hidden>{tool.format("zoom-out", "Zoom out", "−")}'
             f'{tool.format("fit", "Fit to screen", "⤢")}{tool.format("zoom-in", "Zoom in", "+")}</div>')
    keys = (f'<p class="tl-keys" aria-hidden="true" hidden>{span("Keys")}: <kbd>←</kbd><kbd>→</kbd> '
            f'{span("previous / next")} · <kbd>Enter</kbd> {span("show the text")} · <kbd>+</kbd><kbd>−</kbd> '
            f'{span("zoom")} · <kbd>0</kbd> {span("fit")}</p>')
    story = (f'<button type="button" class="tl-story-open" hidden>{span("Story")}</button>'
             if data["events"] and not theme else "")
    shell = "tl tl-export" if theme else "tl"
    body = (marker + f'<div class="{shell}"><header class="tl-head"><div class="tl-titles"><h1>{escape(name)}</h1>{subtitle}</div>'
            f'<div class="tl-actions">{story}{tools}</div></header>{_chips(data)}<p class="tl-count" aria-live="polite"></p>'
            f'<div class="tl-axis" hidden></div><div class="tl-detail" aria-live="polite" hidden></div>'
            f'<ol class="tl-list">{items}</ol>{empty}{keys}</div>'
            f'<script type="application/json" id="tl-data">{_payload(data, name)}</script>')
    paper_css = f"@page {{ size: {paper}; margin: 12mm; }}\n" if paper else ""
    html = kind_code.page(page_code(), name, body, css=paper_css, standalone=not marker)
    return html.replace("<html ", f'<html data-theme="{theme}" ', 1) if theme in ("light", "dark") else html


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every timeline page (kind_code.py): its scripts and labels, its style sheet and
    the editor it loads for the owner; the same bytes for every timeline."""
    script = "\n".join(asset(name) for name in ("applice_kit.js", "asset_address.js", "timeline_axis.js", "timeline.js",
                                                 edit_kit.BOOT))
    return kind_code.build("timeline", script, asset("timeline.css"), LABELS, common=False,
                           parts=(edit_kit.code("timeline", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),))


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    if lenient.looks_like_json(lenient.strip_fences(text_of(source, ENTRY))):
        files[ENTRY] = to_markdown(load(source)).encode("utf-8")
    data = load(source)
    marker, built = edit_kit.editor("timeline", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"timeline": data, "title": data["title"] or title.strip()})
    files.update(built)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Timeline'}\n"}


def _csv(source: Source, title: str) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["when", "start", "end", "title", "text", "category", "tags"])
    for event in load(source)["events"]:
        stamp = (lambda point: "-".join(str(part) for part in (point["y"], point["m"], point["d"]) if part is not None))
        writer.writerow([event["when"], stamp(event["start"]), stamp(event["end"]) if event["end"] else "",
                         event["title"], event["text"], event["category"], " ".join(event["tags"])])
    return out.getvalue().encode("utf-8")


def _png(theme: str):
    def run(source: Source, title: str) -> ExportResult:
        from engine.assistant.artifacts.kinds.page_media import page_png
        html = render_page(source, title, exported=True, theme=theme).encode("utf-8")
        suffix = "-dark" if theme == "dark" else ""
        return page_png({"index.html": html}, f"{slug(title or 'timeline')}{suffix}.png", widen=".tl-axis")
    return run


def _missing_browser() -> str | None:
    from engine.assistant.artifacts.kinds.page_media import missing_browser
    return missing_browser()


def _pdf(source: Source, title: str) -> ExportResult:
    return html_to_pdf(render_page(source, title, exported=True, theme="light", paper="A4 landscape"),
                       f"{slug(title or 'timeline')}.pdf")


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title, exported=True).encode("utf-8")),
    "png": Export("png", "image/png", _png("light"), _missing_browser),
    "png-dark": Export("png", "image/png", _png("dark"), _missing_browser),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, missing_pdf_tool),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "csv": text_export("csv", "text/csv; charset=utf-8", _csv),
}

KIND = Kind("timeline", ENTRY, render, validate, EXPORTS,
            "a timeline: moments and periods on a time axis (BCE too), categories and tags to filter, zoom and "
            "scroll, a vertical list on a phone (timeline.md)", blank=blank)
