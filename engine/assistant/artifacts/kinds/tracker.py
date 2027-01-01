"""
The tracker kind ("Lista"): a long numbered list shown as a page to scan and filter — a to-do list, a release board,
a reading list, a checklist of hundreds of lines.

  tracker.json  {"title", "summary", "source", "items": [{"number", "status", "id", "text", "part", "phase",
                "section"}], "notes": [{"at": <a part / phase / section heading, "" = the top>, "text"}],
                "legend": [{"key", "label", "color"}]}; the short keys n / s / t / sec are read too, an item may be a
                bare string, notes may be {heading: text or [texts]} and the legend {key: label}
  tracker.md    the simple source (tracker_text.py): '# Title', '## Part', '### Phase', '#### Section', '*a note*',
                '1. ⬜ ID — text', '- [ ] text', '- [x] text'; Markdown written as the content of tracker.json is
                kept as tracker.md (tracker.json then removed); a valid tracker.json wins over a tracker.md
  render        {"index.html": the page (title, summary, a big total, one stacked bar per part split by status,
                status chips with counts that filter, a search over text, id and number with highlights, a sticky
                index of parts and phases on a wide window (folded on a phone), the whole list with hanging numbers
                and status tags, `code` inline), the sources kept}; the page is drawn here, escaped, and reads well
                without its script, which only filters, searches and translates the labels (assets/tracker.js)
  editor        for the owner or an editor only (kinds/edit_kit.py, assets/tracker_edit.js): tick an item, change its
                status, id and text, add, delete and move items and sections, rename a section; saved in the form it
                came in (tracker.md, or tracker.json with its legend and source)
  EXPORTS       html (the page), json (the cleaned data), md (the Markdown), csv (one row per item)
  blank(title)  {"tracker.json": an empty list}
Statuses: open (to do) · verify (to verify) · waiting (waiting for you) · hold (on hold) · done, or any short word
with its own label and colour from the legend (ink, green, blue, grey, orange, amber, pink, violet, red, teal or #hex).
"""

from __future__ import annotations

import csv
import io
import json
import re
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.tracker_text import MARKS, parse, to_markdown
from engine.core.i18n import mark

ENTRY = "tracker.json"
SIMPLE = "tracker.md"
MAX_ITEMS = 5000
MAX_TEXT = 4000
MAX_HEADING = 200
MAX_ID = 40
MAX_SUMMARY = 1000
MAX_NOTES = 1000
# key, the English label (translated in the page), colour
DEFAULT_LEGEND = (("open", mark("To do"), "ink"), ("verify", mark("To verify"), "amber"),
                  ("waiting", mark("Waiting for you"), "blue"), ("hold", mark("On hold"), "grey"),
                  ("done", mark("Done"), "green"))                 # green is done, as everywhere
ALIASES = {"todo": "open", "to-do": "open", "to_do": "open", "new": "open", "owner": "waiting", "ask": "waiting",
           "question": "waiting", "check": "verify", "measure": "verify", "paused": "hold", "blocked": "hold",
           "closed": "done", "complete": "done", "completed": "done", "ok": "done", "x": "done"}
COLOURS = {"ink": "var(--ink)", "green": "var(--s3)", "blue": "var(--s1)", "grey": "var(--muted)",
           "gray": "var(--muted)", "orange": "var(--s2)", "amber": "var(--s4)", "pink": "var(--s5)",
           "violet": "var(--s7)", "purple": "var(--s7)", "red": "var(--s8)", "teal": "var(--s6)"}
SPARE = ("amber", "orange", "pink", "red", "teal", "blue", "violet")
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")
LABELS = (
    mark("To do"), mark("To verify"), mark("Waiting for you"), mark("On hold"), mark("Done"),
    mark("items"), mark("1 item"), mark("{count} items"), mark("Nos. {first}–{last}"), mark("Filter by status"),
    mark("Search the text, an id or a number"), mark("{shown} of {total} shown"), mark("Contents"),
    mark("No item matches these filters."), mark("Clear the filters"), mark("Source"), mark("List"),
)
# the editor's labels (assets/tracker_edit.js)
EDIT_LABELS = (
    mark("Summary"), mark("This list has no items yet."), mark("Add an item"), mark("Add a section"),
    mark("New section"), mark("Section"), mark("Phase"), mark("Subsection"), mark("Status"), mark("Id"), mark("Text"),
    mark("To do"), mark("To verify"), mark("Waiting for you"), mark("On hold"), mark("Done"),
)
EDIT_SCRIPTS = ("tracker_edit.js",)
EDIT_STYLES = ("tracker_edit.css",)


# ----- the data ----------------------------------------------------------------------------------------------------

def _text(value, limit: int = MAX_HEADING) -> str:
    return " ".join(str(value).split())[:limit] if value not in (None, "") and not isinstance(value, (dict, list)) \
        else ""


def status_key(value) -> str:
    """A status as a short key: a mark (⬜ ✅...), an alias (todo, closed...) or a word made into [a-z0-9_-]."""
    text = _text(value, 40)
    if text in MARKS:
        return MARKS[text]
    key = re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-")[:24]
    return ALIASES.get(key, key)


def _number(value, fallback: int) -> int:
    try:
        number = int(str(value).strip().rstrip("."))
    except (TypeError, ValueError):
        return fallback
    return number if 0 <= number < 10_000_000 else fallback


def _item(raw, previous: int) -> dict | None:
    if isinstance(raw, str):
        raw = {"text": raw}
    if not isinstance(raw, dict):
        return None
    text = _text(raw.get("text", raw.get("t", raw.get("title"))), MAX_TEXT)
    ident = _text(raw.get("id"), MAX_ID)
    if not text and not ident:
        return None
    return {"number": _number(raw.get("number", raw.get("n")), previous + 1),
            "status": status_key(raw.get("status", raw.get("s"))), "id": ident, "text": text,
            "part": _text(raw.get("part")), "phase": _text(raw.get("phase")),
            "section": _text(raw.get("section", raw.get("sec")))}


def _notes(value) -> list[dict]:
    if isinstance(value, dict):
        value = [{"at": at, "text": text} for at, texts in value.items()
                 for text in (texts if isinstance(texts, list) else [texts])]
    notes = []
    for note in value if isinstance(value, list) else []:
        note = {"at": "", "text": note} if isinstance(note, str) else note
        if isinstance(note, dict) and _text(note.get("text"), MAX_TEXT):
            notes.append({"at": _text(note.get("at")), "text": _text(note.get("text"), MAX_TEXT)})
    return notes[:MAX_NOTES]


def colour(value, fallback: str = "grey") -> str:
    text = _text(value, 20).lower()
    return text if text in COLOURS or _HEX.match(text) else fallback


def _legend(given, used: list[str]) -> list[dict]:
    """The statuses the items use (and those the legend names), in the default order, then the legend's, then by first
    use; a status nobody described gets its key as label and a spare colour."""
    if isinstance(given, dict):
        given = [{"key": key, "label": label} for key, label in given.items()]
    described = {}
    for entry in given if isinstance(given, list) else []:
        if isinstance(entry, dict) and status_key(entry.get("key")):
            described.setdefault(status_key(entry.get("key")), entry)
    defaults = {key: (label, shade) for key, label, shade in DEFAULT_LEGEND}
    order = [key for key, _, _ in DEFAULT_LEGEND if key in used or key in described]
    order += [key for key in list(described) + used if key and key not in order]
    legend, spare = [], iter(SPARE * 4)
    for key in dict.fromkeys(order):
        label, shade = defaults.get(key, (key.replace("-", " ").replace("_", " ").capitalize(), ""))
        entry = described.get(key, {})
        legend.append({"key": key, "label": _text(entry.get("label"), 60) or label,
                       "color": colour(entry.get("color"), shade or next(spare))})
    return legend


def normalize(value) -> dict:
    """The tracker's data with every field checked and cut to its limit (module docstring)."""
    value = value if isinstance(value, dict) else {"items": value} if isinstance(value, list) else {}
    items, previous = [], 0
    for raw in (value.get("items") if isinstance(value.get("items"), list) else [])[:MAX_ITEMS]:
        found = _item(raw, previous)
        if found is not None:
            items.append(found)
            previous = found["number"]
    used = list(dict.fromkeys(item["status"] for item in items if item["status"]))
    return {"title": _text(value.get("title")), "summary": _text(value.get("summary"), MAX_SUMMARY),
            "source": _text(value.get("source")), "legend": _legend(value.get("legend"), used), "items": items,
            "notes": _notes(value.get("notes"))}


def read(source: Source) -> tuple[dict, str, list[str]]:
    """(the data, "md" when it was read from Markdown else "json", problems that stop it)."""
    text = text_of(source, ENTRY)
    if ENTRY in source and text.strip() and lenient.looks_like_json(text):
        value, problems = lenient.loads(text, ENTRY)
        return normalize(value), "json", problems
    path = ENTRY if ENTRY in source and text.strip() else SIMPLE
    if path not in source:
        return normalize({}), "json", [f"a tracker needs {ENTRY} or {SIMPLE} (one item per line: '1. text', "
                                       "'- [ ] text', '- ⬜ ID — text')"]
    markdown = lenient.strip_fences(text_of(source, path))
    data = normalize(parse(markdown))
    problems = [] if data["items"] or not markdown.strip() else [
        f"{path}: no list item found (one item per line: '1. text', '- text' or '- [ ] text')"]
    return data, "md", problems


def load(source: Source) -> dict:
    return read(source)[0]


# ----- the page ----------------------------------------------------------------------------------------------------

_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*([^*\n]+)\*\*")


def inline(text: str) -> str:
    """Escaped text with `code` and **bold** made into elements (nothing else of the text becomes markup)."""
    html = escape(text, quote=False)
    return _BOLD.sub(r"<strong>\1</strong>", _CODE.sub(r"<code>\1</code>", html))


def _t(label: str, **params) -> str:
    """A label the page translates: data-t holds the English, the params ride as data-* attributes."""
    shown = label.format(**params) if params else label
    extra = "".join(f' data-{name}="{escape(str(value))}"' for name, value in params.items())
    return f'<span data-t="{escape(label)}"{extra}>{escape(shown)}</span>'


def _count_label(count: int) -> str:
    return _t("1 item") if count == 1 else _t("{count} items", count=count)


def _status_css(legend: list[dict]) -> str:
    rules = [f".st-{index} {{ --c: {COLOURS.get(entry['color'], entry['color'])}; }}"
             for index, entry in enumerate(legend)]
    return "\n".join(rules + [".st-none { --c: var(--border); }"]) + "\n"


def _label(entry: dict) -> str:
    defaults = {key: label for key, label, _ in DEFAULT_LEGEND}
    return _t(entry["label"]) if defaults.get(entry["key"]) == entry["label"] else escape(entry["label"])


def _groups(items: list[dict]) -> list[tuple[str, list[dict]]]:
    parts: dict[str, list[dict]] = {}
    for item in items:
        parts.setdefault(item["part"], []).append(item)
    return list(parts.items())


def _tally(data: dict, index: dict[str, int]) -> str:
    parts = _groups(data["items"])
    largest = max((len(items) for _, items in parts), default=1) or 1
    rows = []
    for position, (name, items) in enumerate(parts, start=1):
        segments = "".join(
            f'<i class="st-{index[entry["key"]]}" style="flex-grow: {count}" title="{escape(entry["label"])}: {count}">'
            "</i>"
            for entry in data["legend"] if (count := sum(1 for item in items if item["status"] == entry["key"])))
        unmarked = sum(1 for item in items if not item["status"])
        segments += f'<i class="st-none" style="flex-grow: {unmarked}"></i>' if unmarked else ""
        numbers = [item["number"] for item in items]
        title = escape(name) if name else _t("List")
        span = _t("Nos. {first}–{last}", first=min(numbers), last=max(numbers))
        rows.append(f'<div class="tr-row"><h3><span>{title}</span><small>{_count_label(len(items))} · {span}'
                    f'</small></h3><div class="tr-track"><div class="tr-bar" style="width: '
                    f'{round(len(items) / largest * 100, 2)}%">{segments}</div></div></div>')
        if position >= 40:                              # a list of a hundred tiny parts: the bars stop here
            break
    return "".join(rows)


def _chips(data: dict, index: dict[str, int]) -> str:
    chips = []
    for entry in data["legend"]:
        count = sum(1 for item in data["items"] if item["status"] == entry["key"])
        if count:
            chips.append(f'<button type="button" class="tr-chip st-{index[entry["key"]]}" data-s="{escape(entry["key"])}"'
                         f' aria-pressed="false"><span class="tr-dot"></span>{_label(entry)} <b>{count}</b></button>')
    if not chips:
        return ""
    return (f'<div class="tr-chips" role="group" data-t-label="Filter by status" aria-label="Filter by status">'
            f'{"".join(chips)}</div>')


def _notes_at(notes: dict[str, list[str]], heading: str) -> str:
    return "".join(f'<p class="tr-note">{inline(text)}</p>' for text in notes.pop(heading, []))


def _item_html(item: dict, index: dict[str, int], legend: dict[str, dict]) -> str:
    status = item["status"]
    tag = (f'<span class="tr-tag st-{index[status]}">{_label(legend[status])}</span>' if status else "")
    ident = f'<b class="tr-id">{escape(item["id"])}</b>{" — " if item["text"] else ""}' if item["id"] else ""
    return (f'<li class="tr-item" data-s="{escape(status)}"><span class="tr-n">{item["number"]}</span>'
            f'<p>{tag}{ident}<span class="tr-t">{inline(item["text"])}</span></p></li>')


def _list(data: dict, index: dict[str, int]) -> tuple[str, str]:
    """(the list's HTML, the index's links): parts, phases and sections as nested <section>s, one <ol> each."""
    notes: dict[str, list[str]] = {}
    for note in data["notes"]:
        notes.setdefault(note["at"], []).append(note["text"])
    legend = {entry["key"]: entry for entry in data["legend"]}
    html, toc, open_levels = [], [], []
    current = {"part": None, "phase": None, "section": None}
    in_list = False
    counter = 0

    def close(level: int) -> None:
        nonlocal in_list
        if in_list:
            html.append("</ol>")
            in_list = False
        while open_levels and open_levels[-1] >= level:
            open_levels.pop()
            html.append("</section>")

    for item in data["items"]:
        for level, key, tag in ((2, "part", "h2"), (3, "phase", "h3"), (4, "section", "h4")):
            if item[key] == current[key]:
                continue
            close(level)
            for deeper in ("part", "phase", "section")[level - 2:]:
                current[deeper] = None
            current[key] = item[key]
            if not item[key]:
                continue
            counter += 1
            anchor = f"tr-g{counter}"
            html.append(f'<section class="tr-group tr-l{level}" id="{anchor}"><{tag}>{escape(item[key])}</{tag}>'
                        + _notes_at(notes, item[key]))
            open_levels.append(level)
            if level < 4:
                toc.append(f'<a class="tr-toc-l{level}" href="#{anchor}" data-g="{anchor}">{escape(item[key])} '
                           '<em></em></a>')
        if not in_list:
            html.append("<ol>")
            in_list = True
        html.append(_item_html(item, index, legend))
    close(0)
    return "".join(html), "".join(toc)


def render_page(source: Source, title: str = "", marker: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports."""
    data = load(source)
    name = data["title"] or title.strip() or "List"
    index = {entry["key"]: position for position, entry in enumerate(data["legend"])}
    notes_top = "".join(f'<p class="tr-note">{inline(note["text"])}</p>' for note in data["notes"] if not note["at"])
    listing, toc = _list(data, index)
    summary = f'<p class="tr-lead">{inline(data["summary"])}</p>' if data["summary"] else ""
    total = len(data["items"])
    nav = ('<nav class="tr-nav" data-t-label="Contents" aria-label="Contents"><button type="button" class="tr-navt" '
           f'aria-expanded="false">{_t("Contents")} ▾</button><div class="tr-toc">{toc}</div></nav>') if toc else ""
    legend = " · ".join(f'<span class="tr-tag st-{index[entry["key"]]}">{_label(entry)}</span>'
                        for entry in data["legend"])
    source_line = f'<p>{_t("Source")}: {escape(data["source"])}</p>' if data["source"] else ""
    body = (marker + f'<div class="tr{" tr-has-nav" if toc else ""}">\n<header class="tr-head">'
            f'<h1>{escape(name)}</h1>{summary}{notes_top}'
            f'<div class="tr-top"><div><div class="tr-big"><span id="tr-total">{total}</span>'
            f'<small>{_t("items")}</small></div>{_chips(data, index)}</div>'
            f'<div class="tr-tally">{_tally(data, index) if total else ""}</div></div>'
            '<div class="tr-tools"><input id="tr-q" type="search" autocomplete="off" '
            'data-t-placeholder="Search the text, an id or a number" placeholder="Search the text, an id or a number" '
            'data-t-label="Search the text, an id or a number" aria-label="Search the text, an id or a number">'
            '<span id="tr-shown" aria-live="polite"></span></div></header>\n'
            f'<div class="tr-main">{nav}<main class="tr-list">{listing}'
            f'<p class="tr-empty" hidden>{_t("No item matches these filters.")} '
            f'<button type="button" class="tr-clear">{_t("Clear the filters")}</button></p></main></div>\n'
            f'<footer class="tr-foot">{f"<p>{legend}</p>" if legend else ""}{source_line}</footer>\n</div>')
    return kind_code.page(page_code(), name, body, css=_status_css(data["legend"]), standalone=not marker)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every tracker page (kind_code.py): its script and labels, its style sheet and the
    editor it loads for the owner; the same bytes for every page (the statuses' colours stay in the page)."""
    return kind_code.build("tracker", asset("tracker.js") + "\n" + asset(edit_kit.BOOT), asset("tracker.css"), LABELS,
                           common=False, parts=(edit_kit.code("tracker", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),))


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    data, form, _ = read(source)
    files: dict = kept_sources(source)
    given = text_of(source, ENTRY)
    if form == "md" and given.strip():                   # Markdown given as tracker.json: kept as tracker.md
        files[SIMPLE] = given.encode("utf-8")
        files[ENTRY] = None
    elif form == "md" and ENTRY in source:               # an empty tracker.json beside the Markdown
        files[ENTRY] = None
    elif form == "json" and SIMPLE in source:            # a valid tracker.json wins: the Markdown goes
        files[SIMPLE] = None
    present = [path for path in (ENTRY, SIMPLE) if path in source and files.get(path) is not None]
    marker, built = edit_kit.editor("tracker", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"tracker": data, "form": form, "files": present})
    files.update(built)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps({"title": title, "items": []}, ensure_ascii=False)}


def to_csv(data: dict) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["number", "status", "id", "text", "part", "phase", "section"])
    for item in data["items"]:
        writer.writerow([item["number"], item["status"], item["id"], item["text"], item["part"], item["phase"],
                         item["section"]])
    return out.getvalue()


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
    "csv": text_export("csv", "text/csv; charset=utf-8", lambda source, title: to_csv(load(source)).encode("utf-8")),
}

KIND = Kind("tracker", ENTRY, render, validate, EXPORTS,
            "a long numbered list as a page to filter: statuses, parts and phases, search, tally bars (tracker.json "
            "or tracker.md)", blank=blank)
