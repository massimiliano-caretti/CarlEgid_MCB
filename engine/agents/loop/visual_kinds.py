"""
What a turn made for the eye, and how each kind is looked at (visual_check.py decides when, visual_look.py looks,
visual_sheet.py prepares the one picture a look sends).

A tool declares what a successful call makes for the eye (Tool.visual_output, engine/tools/framework/base.py):

  image     a still picture: the file itself (png, jpg, webp; an svg drawn by the built-in rasterizer)
  video     a sequence (a video, a GIF): a few frames chosen where the picture changes (ffmpeg's scene score; evenly
            spaced when it finds none), tiled in time order, each with its number and time, into ONE contact sheet,
            so one vision call sees the whole clip; the look is asked about the request's SUBJECT across time (is it
            visible, in which frames, what happens), not only to describe
  page      a page (an html file, or the AppliCE an artifact_publish call published): a screenshot of its top in the
            PNG export's own offline headless browser (kinds/page_media.py), every animation at its end
  document  a PDF (slides and text documents through LibreOffice's PDF): its first pages side by side, rendered by the
            sandboxed pdftoppm of the document loader
  any       a script (run_python, python_session): each file by its extension

and whether a look below agent.visual_check_min_score asks the turn's one repair round (Tool.visual_repair: the call
can be made again to fix it; an edit of a given file cannot, it only gets the honest note). A tool that declares
nothing is never looked at: for every other call the test is one dict lookup and one attribute, nothing imported,
nothing read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

IMAGE, VIDEO, PAGE, DOCUMENT, ANY = "image", "video", "page", "document", "any"
EXTENSIONS: dict[str, frozenset[str]] = {
    IMAGE: frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"}),
    VIDEO: frozenset({".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v", ".gif"}),
    PAGE: frozenset({".html", ".htm"}),
    DOCUMENT: frozenset({".pdf", ".pptx", ".ppt", ".odp", ".docx", ".odt"}),
}
# what a look is called in the notes and the status line
NOUNS = {IMAGE: "picture", VIDEO: "video", PAGE: "page", DOCUMENT: "document"}

# The look's question for each kind (the description first and plainly, then a strict judgement, JSON only: short
# for the small local vision models): rubric() fills {detail} {made} {request}, and {count} for a video.
HEAD = ("[Visual check by the system, not a message of the person] The image attached is {detail}, made by {made} for "
        "this request of the person: \"{request}\".\n")
JUDGE = ("Answer ONLY with one JSON object, no tool call and no other text: {{{fields}\"score\": 1 to 5 (1 = not what "
         "was asked, 3 = recognisable but crude, 5 = clearly and well what was asked), \"shows_request\": true or "
         "false, \"defects\": [\"...\"], \"fix\": \"what to change\"}}")
RUBRICS: dict[str, str] = {
    IMAGE: HEAD + (
        "First describe plainly what is REALLY visible, in one or two sentences, in the person's language: the shapes, "
        "subjects, colours and background as they are (\"a flat grey triangle on a white background\"), never what was "
        "meant. Then judge it strictly, as a demanding art director: does it show what was asked (the main subject, "
        "the setting, the style)? Obvious defects: an empty, white or one-colour background where a scene was asked; "
        "the main subject missing, tiny or unrecognisable; garbled, overlapping or meaningless shapes; parts cut off; "
        "colours wrong for the subject.\n"),
    VIDEO: HEAD + (
        "The frames are numbered 1 to {count} in time order, each with its time. Look at EVERY frame. Say plainly, in "
        "the person's language, what is REALLY visible (never what was meant). Name the main subject the request asks "
        "for, and list the numbers of the frames where it is clearly visible (none: []); a speck, a shape you cannot "
        "recognise or a subject hidden by something does not count. Say what happens across the frames (\"a brown "
        "horse walks left, then lowers its head\"; nothing moves: say so). Then judge strictly: the subject missing, "
        "tiny or cut off; empty, black, white or frozen frames; garbled shapes.\n"),
    PAGE: HEAD + (
        "It is a screenshot of the top of the page as a browser shows it. First describe plainly what is REALLY "
        "visible, in one or two sentences, in the person's language: the title, the sections, the controls, the "
        "pictures, the colours. Then judge it strictly, as a demanding designer: does it show what was asked? Obvious "
        "defects: a blank or almost empty page; raw code, error text or a loading message instead of content; "
        "overlapping or cut-off text; unreadable contrast; a broken layout.\n"),
    DOCUMENT: HEAD + (
        "It shows its first pages side by side. First describe plainly what is REALLY visible, in one or two sentences, "
        "in the person's language: the title, the headings, the pictures, the layout. Then judge it strictly: does it "
        "look like what was asked? Obvious defects: blank pages; text cut off, overlapping or running out of the page; "
        "missing pictures or tables; raw markup.\n"),
}
FIELDS = {VIDEO: "\"description\": \"...\", \"subject\": \"the main subject asked\", \"subject_frames\": [frame "
                 "numbers], \"happens\": \"what happens over time\", ",
          IMAGE: "\"description\": \"...\", "}


def rubric(kind: str, **values: Any) -> str:
    """The look's prompt for this kind, filled with `values` (detail, made, request; count for a video)."""
    return RUBRICS[kind].format(**values) + JUDGE.format(fields=FIELDS.get(kind, FIELDS[IMAGE]))


BASE_SCHEMA = {"description": {"type": "string"}, "score": {"type": "integer"}, "shows_request": {"type": "boolean"},
               "defects": {"type": "array", "items": {"type": "string"}}, "fix": {"type": "string"}}
SEQUENCE_SCHEMA = {"type": "object", "properties": {
    **BASE_SCHEMA, "subject": {"type": "string"}, "subject_frames": {"type": "array", "items": {"type": "integer"}},
    "happens": {"type": "string"}},
    "required": ["description", "subject", "subject_frames", "happens", "score", "shows_request", "defects", "fix"]}
STILL_SCHEMA = {"type": "object", "properties": BASE_SCHEMA,
                "required": ["description", "score", "shows_request", "defects", "fix"]}


def schema(kind: str) -> dict:
    return SEQUENCE_SCHEMA if kind == VIDEO else STILL_SCHEMA


# --------------------------------------------------------------------------- #
# What a call made
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Made:
    """One thing a call made that a look can see: a file, or an AppliCE (artifact: its chat card)."""
    kind: str
    name: str
    path: Path | None = None
    artifact: dict | None = field(default=None, hash=False, compare=False)


def declared(loop: Any, name: Any) -> tuple[str, bool]:
    """(Tool.visual_output, Tool.visual_repair) of the turn's tool with this name; ("", False) when none."""
    tool = (getattr(loop, "_tools", None) or {}).get(name) or (getattr(loop, "_hidden_tools", None) or {}).get(name)
    return (getattr(tool, "visual_output", "") or "", bool(getattr(tool, "visual_repair", False))) if tool else ("", False)


def kind_of(path: Path) -> str:
    """The kind a file is looked at as, by its extension ("" for every other file)."""
    suffix = path.suffix.lower()
    return next((kind for kind, endings in EXTENSIONS.items() if suffix in endings), "")


def made(output: str, result: Any) -> list[Made]:
    """What of a successful call's result is looked at, for a tool that declares `output` (in the result's order)."""
    found = []
    for path in (Path(item) for item in (getattr(result, "files", None) or [])):
        kind = kind_of(path)
        if kind and (output == ANY or kind == output):
            found.append(Made(kind, path.name, path))
    if output in (PAGE, ANY):
        for card in getattr(result, "cards", None) or []:
            if isinstance(card, dict) and card.get("kind") == "artifact" and card.get("id"):
                found.append(Made(PAGE, f"{card.get('title') or 'AppliCE'} (version {card.get('version')})",
                                  artifact=card))
    return found


__all__ = ["IMAGE", "VIDEO", "PAGE", "DOCUMENT", "ANY", "EXTENSIONS", "NOUNS", "Made", "rubric", "schema",
           "declared", "kind_of", "made"]
