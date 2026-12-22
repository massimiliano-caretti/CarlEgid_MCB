"""
The board kind ("Bacheca", a kanban): cards in columns, dragged from one to another with a mouse, a finger or the
keyboard, edited and added on the page, the same board for every viewer.

  kanban.md     the simple source (kanban_text.parse): '# Title', '## Column' headings, '- card #tag @date' lines; no
                columns gives To do / In progress / Done. JSON written as its content is read forgivingly
                (kanban_text.normalize) and kept as kanban.md
  render        {"index.html": the page, the source kept}: every column and card is drawn here, escaped (the board
                reads without the script); assets/kanban_state.js (the state and its merge), kanban_drag.js (pointer
                drag), kanban.js (drawing, keys, editing, saving) and kanban_card.js (a card's details, the filter bar, the
                archive) make it a working board. The state lives in the
                artifact's db (the "db" capability, declared by the kind): collection "board", document "state",
                shaped as kanban_text documents, so artifact_data can read and write it; a 5 s poll while in view
  EXPORTS       html (the page), md (kanban.md), json (the data), csv (one row a card, with its description,
                checklist, comments and whether it is archived): of the board as its viewers left it when the service
                adds the db's state as LIVE
  details       a card may carry a description (Markdown), a checklist, comments and an archived flag (kanban_text
                extras); a column may carry a WIP limit. kanban.md keeps the description and the checklist as
                indented lines under the card; archived cards and comments live in the db state and the json/csv
"""

from __future__ import annotations

import csv
import io
import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.kanban_text import live, normalize, parse, signature, to_markdown
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "kanban.md"
CAPABILITIES = {"db": True}
COLLECTION, DOCUMENT = "board", "state"
LIVE = "_live/board.json"          # the db state an export reads (service.export)
LABELS = (
    mark("Board"), mark("To do"), mark("In progress"), mark("Done"), mark("Add a card"), mark("Delete the card"),
    mark("Card deleted"), mark("Undo"), mark("{done} of {total} cards in {column}"), mark("This board has no cards yet."),
    mark("Picked up: {card}. Arrows move it, Space drops it, Escape cancels."), mark("{column}, position {n} of {total}"),
    mark("Moved to {place}"), mark("Move cancelled"), mark("The board changed elsewhere: it is shown again"),
    mark("Type the card; #tag and @date are optional"), mark("Due {date}"), mark("Keys"),
    mark("move between cards"), mark("pick up / drop"), mark("edit"), mark("delete"),
    mark("Column actions"), mark("Rename the column"), mark("Move left"), mark("Move right"), mark("Delete the column"),
    mark("Add a column"), mark("Column title"), mark("Column deleted"), mark("Delete {column} with its cards ({count})?"),
    mark("Cancel"), mark("Over the limit of {n} cards"), mark("Limit: {n} cards"), mark("Limit of cards (WIP)"),
    mark("No limit"), mark("Has a description"), mark("{done} of {total} items done"), mark("{count} comments"),
    mark("Card"), mark("Labels"), mark("Due date"), mark("Add a description…"), mark("Edit the description"),
    mark("Description"), mark("Markdown: **bold**, *italic*, - lists, [links](https://…)"), mark("Remove {item}"),
    mark("Add an item"), mark("Checklist"), mark("Write a comment"), mark("Comments"), mark("Comment"),
    mark("Restore"), mark("Archive"), mark("Close"), mark("Card details"), mark("Card archived"), mark("Card restored"),
    mark("Filter cards"), mark("All labels"), mark("Any date"), mark("Late"), mark("Due within 3 days"), mark("No date"),
    mark("Clear the filter"), mark("Archived ({count})"), mark("Archived cards"), mark("open details"),
)
HELP = mark("On a card: the arrows move between cards, Space picks it up and drops it (the arrows move it meanwhile, "
            "Escape puts it back), Enter edits it, Delete removes it.")


def read(source: Source) -> tuple[dict, list[str]]:
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"a board needs {ENTRY}: '## Column' headings and '- card #tag @2027-01-15' lines"]
    if lenient.looks_like_json(text):
        found, problems = lenient.loads(text, ENTRY)
        return normalize(found), problems
    return parse(text), []


def load(source: Source) -> dict:
    """The board; with LIVE in the source (the db's state, added by the service for an export) as its viewers left
    it."""
    data = read(source)[0]
    if LIVE in source:
        try:
            data = live(data, json.loads(text_of(source, LIVE)))
        except ValueError:
            pass
    return data


def _badges(card: dict) -> str:
    items = card.get("checklist") or []
    done = sum(1 for item in items if item["done"])
    parts = ['<span class="kb-badge kb-has-desc">\u2261</span>' if card.get("desc") else "",
             f'<span class="kb-badge kb-check">\u2713 {done}/{len(items)}</span>' if items else "",
             f'<span class="kb-badge kb-comments">\u275d {len(card["comments"])}</span>' if card.get("comments") else ""]
    return f'<p class="kb-badges">{"".join(parts)}</p>' if any(parts) else ""


def _card(card: dict) -> str:
    tags = "".join(f'<span class="kb-tag">#{escape(tag)}</span>' for tag in card["tags"])
    due = f'<time class="kb-due">{escape(card["due"])}</time>' if card["due"] else ""
    meta = f'<p class="kb-meta">{tags}{due}</p>' if tags or due else ""
    hidden = " hidden" if card.get("archived") else ""
    return (f'<li class="kb-card" data-id="{escape(card["id"])}"{hidden}><p class="kb-text">{escape(card["text"])}</p>'
            f'{meta}{_badges(card)}</li>')


def _column(column: dict, index: int) -> str:
    title = escape(column["title"])
    return (f'<section class="kb-col kb-c{index % 8 + 1}" data-col="{escape(column["id"])}" aria-labelledby="kb-h-{index}">'
            f'<header class="kb-col-head"><h2 id="kb-h-{index}" data-t="{title}">{title}</h2>'
            f'<span class="kb-n">{sum(1 for card in column["cards"] if not card.get("archived"))}</span></header>'
            f'<ul class="kb-cards" role="list">{"".join(_card(card) for card in column["cards"])}</ul></section>')


def _payload(data: dict) -> str:
    return json_island(json.dumps({"columns": data["columns"], "sig": signature(data)}, ensure_ascii=False))


def render_page(source: Source, title: str = "", shared: bool = False) -> str:
    """The page; `shared`: its code as the kind's shared files (page_code(), kind_code.py), else inline (the
    export)."""
    data = load(source)
    name = data["title"] or title.strip() or "Board"
    subtitle = f'<p class="kb-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    count = ('<div class="kb-count" hidden><span class="kb-count-text"></span>'
             '<span class="kb-bar" aria-hidden="true"><span></span></span></div>')
    keys = (f'<p class="kb-keys" hidden>{span("Keys")}: <kbd>←</kbd><kbd>↑</kbd><kbd>→</kbd><kbd>↓</kbd> '
            f'{span("move between cards")} · <kbd>Space</kbd> {span("pick up / drop")} · <kbd>Enter</kbd> '
            f'{span("edit")} · <kbd>O</kbd> {span("open details")} · <kbd>Del</kbd> {span("delete")}</p>')
    body = (f'<div class="kb"><header class="kb-head"><div class="kb-titles"><h1>{escape(name)}</h1>{subtitle}</div>'
            f'{count}</header><div class="kb-board" role="region" data-t-label="Board" aria-label="Board">'
            f'{"".join(_column(column, index) for index, column in enumerate(data["columns"]))}</div>{keys}'
            f'<p id="kb-help" class="kb-sr" data-t="{escape(HELP)}">{escape(HELP)}</p>'
            '<p class="kb-live kb-sr" aria-live="assertive"></p><div class="kb-toast" role="status" hidden></div></div>'
            f'<script type="application/json" id="kb-data">{_payload(data)}</script>')
    return kind_code.page(page_code(), name, body, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every board page (kind_code.py): its scripts and labels and its style sheet; the
    same bytes for every board."""
    script = "\n".join(asset(name) for name in ("applice_kit.js", "kanban_state.js", "kanban_drag.js", "kanban.js",
                                                 "kanban_card.js"))
    return kind_code.build("board", script, asset("kanban.css"), LABELS + (HELP,), common=False)


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    if lenient.looks_like_json(lenient.strip_fences(text_of(source, ENTRY))):
        files[ENTRY] = to_markdown(load(source)).encode("utf-8")
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, shared=True).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Board'}\n\n## To do\n\n## In progress\n\n## Done\n"}


def _csv(source: Source, title: str) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["column", "card", "tags", "due", "description", "checklist", "comments", "archived"])
    for column in load(source)["columns"]:
        for card in column["cards"]:
            items = "; ".join(("[x] " if item["done"] else "[ ] ") + item["text"] for item in card.get("checklist") or [])
            notes = " | ".join(f'{note["at"]} {note["text"]}'.strip() for note in card.get("comments") or [])
            writer.writerow([column["title"], card["text"], " ".join(card["tags"]), card["due"], card.get("desc", ""),
                             items, notes, "yes" if card.get("archived") else ""])
    return out.getvalue().encode("utf-8")


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "csv": text_export("csv", "text/csv; charset=utf-8", _csv),
}

KIND = Kind("board", ENTRY, render, validate, EXPORTS,
            "a kanban board: cards in columns (To do, In progress, Done or any), dragged with mouse, touch or keys, "
            "edited and added on the page, shared by every viewer (kanban.md)", blank=blank, capabilities=CAPABILITIES)
