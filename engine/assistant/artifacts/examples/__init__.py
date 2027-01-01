"""
The example artifacts CarlEgid ships (the "Inspiration" tab of the artifacts page, docs/ARTIFACTS.md §7): original,
small sources of every kind, stored next to this module (examples/<name>/...), read-only.

  EXAMPLES                 the catalogue in the order the page shows it: name, kind, title, description (marked for
                           the interface's catalogs)
  listing()                [{name, kind, title, description, frame_url, files: [{path, content | base64}]}]: what
                           the page draws and what "Use as a base" copies into the user's own artifacts (POST
                           /api/artifacts); a binary file (the audio of an audio summary) rides as base64
  page_file(name, path)    (bytes, media type) of a rendered example's file, or None: rendered once through its kind
                           (engine/assistant/artifacts/kinds), served at /a/_example/<name>/ with the same sandbox and
                           Content-Security-Policy as a stored artifact, and no runtime bridge (no capabilities)

Only the names of EXAMPLES are ever looked up and only the files a render produced are served, so a request cannot reach
anything else on disk.
"""

from __future__ import annotations

import base64
import mimetypes
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from engine.assistant.artifacts import kinds, serving
from engine.assistant.artifacts.limits import BINARY_TYPES
from engine.core.i18n import mark

FOLDER = Path(__file__).resolve().parent
PREFIX = "_example"                 # /a/_example/<name>/: never a stored artifact's id (those are 32 hex characters)
ENTRY_HTML = "index.html"


@dataclass(frozen=True)
class Example:
    name: str
    kind: str
    title: str
    description: str


EXAMPLES: tuple[Example, ...] = (
    Example("focus_timer", "react", mark("Focus timer"),
            mark("A pomodoro timer with focus and break modes, a progress ring and a round counter.")),
    Example("home_budget", "dashboard", mark("Household budget"),
            mark("Six months of income and spending: a line chart, a pie, savings per month and a table.")),
    Example("solar_system", "slides", mark("Tour of the Solar System"),
            mark("A five-slide deck with speaker notes, from the Sun to the Kuiper Belt.")),
    Example("tic_tac_toe", "page", mark("Tic-tac-toe"),
            mark("A plain HTML game against a computer that never loses, with a running score.")),
    Example("settings_panel", "react", mark("Settings panel"),
            mark("Ready-made UI components: tabs, a select, switches, a slider, a menu and a confirm dialog.")),
    Example("flashcards", "react", mark("Capitals flashcards"),
            mark("A flashcard quiz: reveal the answer, mark what you knew, see your score at the end.")),
    Example("sign_in_flow", "mermaid", mark("Sign-in flow"),
            mark("A flowchart of signing in: wrong passwords, a lockout and a two-step code.")),
    Example("lemon_risotto", "document", mark("Lemon and pea risotto"),
            mark("A recipe document with ingredients, numbered steps, a tip and variations.")),
    Example("mountain_sunrise", "svg", mark("Mountain sunrise"),
            mark("A flat SVG illustration of a sunrise over mountains and a lake.")),
    Example("app_wireframe", "design", mark("Plant care app mock-up"),
            mark("An editable canvas: the home screen of a plant diary app, cards and a weekly chart.")),
    Example("debounce", "code", mark("Debounce helper"),
            mark("A typed TypeScript snippet that waits for a pause before running a function.")),
    Example("word_counter", "page", mark("Word counter"),
            mark("Words, characters, sentences and reading time, updated while you type.")),
    Example("trip_checklist", "document", mark("Weekend trip checklist"),
            mark("A packing list with checkboxes and a three-day plan in a table.")),
    Example("party_budget", "spreadsheet", mark("Party budget"),
            mark("An editable sheet: quantities, prices, totals and the cost per guest with formulas.")),
    Example("project_board", "whiteboard", mark("Garden plan board"),
            mark("A whiteboard with notes, steps and arrows, laid out from a simple list.")),
    Example("kitchen_renovation", "tracker", mark("Kitchen renovation"),
            mark("A numbered list of twelve jobs in three phases, with statuses you can filter and search.")),
    Example("lighthouse_story", "voice", mark("The lighthouse keeper"),
            mark("A short Italian story for an AI voice: no audio yet, press Generate to make it, then play it or "
                 "pick another voice.")),
    Example("planets_quiz", "quiz", mark("The planets quiz"),
            mark("Six questions and three flashcards, scored, all with the keyboard.")),
    Example("coffee_infographic", "infographic", mark("A day of coffee"),
            mark("An infographic of big numbers, a price split, caffeine bars and the steps from plant to cup.")),
    Example("water_cycle_map", "conceptmap", mark("The water cycle"),
            mark("A concept map of five branches: fold a branch, zoom, move, switch between radial and tree.")),
    Example("space_race_timeline", "timeline", mark("The Space Race"),
            mark("A timeline of rockets, satellites and Moon landings: filter by country, zoom, read each step.")),
    Example("mortgage_calculator", "form", mark("Mortgage calculator"),
            mark("A calculator: move the sliders and the monthly payment, the interest and the end date follow.")),
    Example("launch_board", "board", mark("Product launch board"),
            mark("A kanban board: drag the cards between columns, add and edit them, with tags and due dates.")),
    Example("weather_station_map", "projectmap", mark("Weather station code map"),
            mark("The modules of a small Python and JavaScript project and their imports: fold, search, open a file's "
                 "details.")),
    Example("water_cycle_audio", "audiosummary", mark("The water cycle, spoken"),
            mark("A one-minute audio summary in one AI voice: chapters, speed and a transcript that follows it.")),
    Example("heat_pump_explainer", "explainer", mark("How a heat pump works"),
            mark("An animated explanation in eight steps: play it, pause it, go step by step or scrub.")),
    Example("culture_growth", "notebook", mark("Growth of a culture"),
            mark("A CodiCEBook: code, text, formulas and the outputs stored in the file. Edit a cell, save a version.")),
)
BY_NAME = {example.name: example for example in EXAMPLES}


def frame_url(name: str) -> str:
    return f"/a/{PREFIX}/{name}/"


@cache
def source(name: str) -> dict[str, str | bytes]:
    """The example's source files as written ({path: text, or bytes for a binary type}); KeyError for a name not in
    EXAMPLES."""
    example = BY_NAME[name]
    folder = FOLDER / example.name
    return {path.name: path.read_bytes() if path.suffix.lower() in BINARY_TYPES else path.read_text(encoding="utf-8")
            for path in sorted(folder.iterdir()) if path.is_file()}


@cache
def rendered(name: str) -> dict[str, bytes]:
    """The files the example's page is served from: its kind's render, or the files as given for a page."""
    example = BY_NAME[name]
    files = source(name)
    if kinds.kind(example.kind) is None:
        return {path: text if isinstance(text, bytes) else text.encode("utf-8") for path, text in files.items()}
    return kinds.render(example.kind, files, title=example.title)


def listing() -> list[dict]:
    return [{"name": example.name, "kind": example.kind, "title": example.title, "description": example.description,
             "frame_url": frame_url(example.name),
             "files": [_file(path, value) for path, value in source(example.name).items()]}
            for example in EXAMPLES]


def _file(path: str, value: str | bytes) -> dict[str, str]:
    if isinstance(value, bytes):
        return {"path": path, "base64": base64.b64encode(value).decode("ascii")}
    return {"path": path, "content": value}


def page_file(name: str, path: str) -> tuple[bytes, str] | None:
    """(bytes, media type) of one file of an example's page ("" = its index.html), or None when there is none."""
    if name not in BY_NAME:
        return None
    files = rendered(name)
    wanted = path or ENTRY_HTML
    if wanted not in files:
        return None
    mime = mimetypes.guess_type(wanted)[0] or "application/octet-stream"
    return files[wanted], serving.media_type(mime)
