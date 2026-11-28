"""
An announced work that is not there (agent.deliver_announced, like loop/capability_check.py; the owner's fix B of
2026-10-18).

Found live (2026-10-18): the final answer presented a complete poem she said she had written herself and went on
about the temperature; no poem was in it and the card the tool showed held only a
one-line summary, so the owner never saw the poem. Before a final answer closes the turn, this module looks for that
deterministically (no model call):

  announced  the answer presents a work: ANNOUNCE_TEXT ("here is the poem", "ecco il testo"...) or ANNOUNCE_IMAGE
             ("here is the image", "ecco il disegno"...), every catalog language (engine/core/i18n.cue_phrases)
  carried    a written work: the answer holds a text block (two consecutive short lines, a quote block, a fenced
             block, or a quoted passage of QUOTE_CHARS at least), or a preview of the turn shows a text (a card's
             text of two lines or more, a text file); an image: a preview of the turn shows an image (an image
             gallery, a card with its image, an image file), a file the turn made is an image, or the answer embeds one
             (a local file only when it exists: found live 2026-10-23, "Ecco l'immagine generata: ![...](/home/.../
             carlegid_symphony.png)" with no image tool called and no such file)

The loop then adds ONE step note per turn asking to show it now (or to say that it cannot). Appended after the last
message like every step note: the cached prefix is untouched. Never in coding, plan, network-user or delegated turns;
without an announcement, or with the setting off, nothing is added: the prompts are byte-identical.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from engine.core.i18n import cue_phrases, mark

# Multilingual model-output data: the answer presents a work (English; every catalog has its own list)
ANNOUNCE_TEXT = mark("here is the poem|here's the poem|here is my poem|here's my poem|here is the full poem|"
                     "here is the complete poem|here is the whole poem|here is the text|here's the text|"
                     "here is my text|here is the story|here's the story|here is my story|here is the writing|"
                     "here are the verses|here are the lyrics|here it is in full")
ANNOUNCE_IMAGE = mark("here is the image|here's the image|here is my image|here is the drawing|here's the drawing|"
                      "here is my drawing|here is the picture|here's the picture|here is my picture|"
                      "here is the painting")
# ... or says it MADE one this turn (live 2026-10-24 23:43: "Ho generato l'immagine richiesta: mostra una donna
# sorridente..." after "i file sono corrotti ricreali", with no tool called at all)
MADE_IMAGE = mark("i generated the image|i've generated the image|i have generated the image|i generated a new image|"
                  "i created the image|i've created the image|i made the image|i recreated the image|"
                  "i have recreated the image|i redrew the image")
# ... or a document / file it says it MADE this turn (the scan of 2026-10-25: "Ho creato un rapporto completo su come
# funziona l'idea..." announced as a PDF, no tool called, no file)
MADE_FILE = mark("i created the document|i've created the document|i created the pdf|i've created the pdf|"
                 "i created the file|i've created the file|i saved the file|i've saved the file|i created a report|"
                 "i've created a report|i prepared the document|i wrote the document|i generated the pdf|"
                 "i generated the document")
SHORT_LINE = 100                 # a line of a poem, not a paragraph
QUOTE_CHARS = 40
TEXT_CARD_LINES = 2
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
UNSPACED = re.compile(r"[぀-ヿ㐀-鿿]")
QUOTED = re.compile(r"[\"“«„]([^\"”»“«]{%d,})[\"”»“]" % QUOTE_CHARS)
EMBEDDED_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
SHOW_TOOL = "show_to_user"
MAKE_TOOL = "generate_image"
SERVED = ("http://", "https://", "data:", "/api/")               # URLs: not a file of this disk to check
# Multilingual model-output data: the answer says it shows something in the side panel (found live 2026-10-23: "Ecco
# un riquadro laterale con Google Maps" with no show_to_user call, the map an invented embed link)
ANNOUNCE_PANEL = re.compile(
    r"\b(?:riquadro|pannello laterale|qui (?:a fianco|accanto)|nel pannello|side panel|panel on the right|"
    r"ecco la mappa|here is the map|here's the map|ti (?:apro|mostro) (?:la mappa|google maps)|"
    r"(?:opening|showing) (?:the map|google maps))\b", re.IGNORECASE)
MAPS_LINK = re.compile(r"https?://(?:www\.)?(?:google\.[a-z.]+/maps|maps\.google\.[a-z.]+|maps\.app\.goo\.gl)\S*",
                       re.IGNORECASE)
PANEL_NOTE = (
    "[System note] Your answer says it shows {what} in the side panel, but no tool of this turn showed anything: the "
    "person sees nothing (a link written in the answer is not the panel). Call {tool} now (kind \"webpage\", url: a "
    "Google Maps link such as https://www.google.com/maps/search/<place and address with +>), then answer briefly.")

NOTE = (
    "[System note] Your answer announces {what} (\"{phrase}\") but neither the answer nor a tool of this turn shows "
    "it: the person sees nothing. {fix} If you do not have it, say so instead of announcing it."
)
FIX_TEXT = ("Write its full text in your answer now, exactly as it is (when the note of this turn gives the real text "
            "of your work, that text), never a description of it.")
FIX_IMAGE = "Show it now with {tool} (kind \"images\", items [{{\"url\": \"<its file>\"}}])."
FIX_IMAGE_NO_TOOL = "You cannot show an image in this turn: say so."
MISSING_FILE = "The file your answer links ({path}) does not exist: no image was made. "
FIX_MAKE = "Create it now with {make}, then show it with {show}."
FIX_FILE = ("No file was made in this turn: create it now with the tool that writes it (create_document, write_file), "
            "then name its path.")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "deliver_announced", False))


def _normal(text: str) -> str:
    return " ".join(str(text or "").replace("’", "'").lower().split())


@lru_cache(maxsize=16)
def _matchers(template: str) -> tuple[tuple[str, re.Pattern | None], ...]:
    """(phrase, its whole-word pattern; None = a CJK phrase, matched anywhere) in cue_phrases order, compiled once."""
    return tuple((phrase, None if UNSPACED.search(phrase) else re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)"))
                 for phrase in cue_phrases(template))


def announced(text: str, template: str) -> str:
    """The cue phrase of `template` the answer uses ("" = none): whole words; a CJK phrase anywhere."""
    answer = _normal(text)
    for phrase, pattern in _matchers(template):
        # a whole-word match needs the phrase as a substring: the plain `in` (fast) rules most phrases out first
        if phrase in answer and (pattern is None or pattern.search(answer)):
            return phrase
    return ""


def has_text_block(text: str) -> bool:
    """A written work is IN the answer: two consecutive short lines, a quote or fenced block, a long quoted passage."""
    lines = [line.strip() for line in str(text or "").splitlines()]
    if any(line.startswith(">") for line in lines) or "```" in str(text or ""):
        return True
    if any(a and b and len(a) <= SHORT_LINE and len(b) <= SHORT_LINE for a, b in zip(lines, lines[1:])):
        return True
    return bool(QUOTED.search(str(text or "")))


def _preview_text(preview: dict) -> bool:
    if preview.get("preview_kind") == "cards":
        return any(len([line for line in str(item.get("description") or "").splitlines() if line.strip()])
                   >= TEXT_CARD_LINES for item in preview.get("items") or [] if isinstance(item, dict))
    return preview.get("preview_kind") == "file" and (preview.get("file") or {}).get("kind") in ("text", "document")


def _preview_image(preview: dict) -> bool:
    kind = preview.get("preview_kind")
    if kind == "images":
        return bool(preview.get("items"))
    if kind == "cards":
        return any(str(item.get("image") or "").strip() for item in preview.get("items") or [] if isinstance(item, dict))
    return kind == "file" and (preview.get("file") or {}).get("kind") == "image"


TITLED = re.compile(r"^(?P<path>.+?)(?:\s+[\"'(].*[\"')])?$")       # ![x](path "title"): the title is no path
FILE_SCHEME = re.compile(r"^file:/{0,2}(?=/)|^file:")                  # file:/x, file://x, file:///x


def _local(target: str) -> str:
    """The local path an embedded image names ("" for a URL served over the web or by the engine). A path may hold
    spaces (live 2026-11-05: "file:/home/.../PYTHON CODE/...png" was read as "file:/home/.../PYTHON")."""
    target = unquote(target.strip().strip("<>"))
    if target.startswith(SERVED):
        return ""
    path = FILE_SCHEME.sub("", TITLED.match(target).group("path") if TITLED.match(target) else target)
    return path if path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", path) else ""


def missing_files(text: str) -> list[str]:
    """Local files the answer embeds as images that do not exist (URLs are not checked)."""
    return [path for path in (_local(target) for target in EMBEDDED_IMAGE.findall(text or ""))
            if path and not Path(path).expanduser().is_file()]


def _shown_embeds(loop: Any, text: str) -> bool:
    """An embedded image the person sees: a served URL, or a local file this turn showed with its tool (the interface
    serves a local path only when it is a registered file of the chat: her self-portrait linked in Markdown never
    appeared, live 2026-11-05 15:43)."""
    shown = {str(item.get("path") or "") for item in getattr(loop, "produced_files", []) or [] if isinstance(item, dict)}
    files = getattr(getattr(loop, "_services", None), "files", None)
    for target in EMBEDDED_IMAGE.findall(text or ""):
        path = _local(target)
        if not path and not target.strip().startswith(("/", "file:")):
            return True                                  # a URL the browser loads itself
        if not path or not Path(path).expanduser().is_file():
            continue
        full = str(Path(path).expanduser())
        if full in shown:
            return True
        try:                                             # what /api/files/by-path serves: a file registered in a chat
            if files is not None and files.get_by_path(full):
                return True
        except Exception:                                # a help: unknown = not shown
            continue
    return False


def carried(loop: Any, text: str, kind: str) -> bool:
    """Whether the announced work reached the person (the answer itself or this turn's previews and files)."""
    previews = [item for item in getattr(loop, "produced_previews", []) or [] if isinstance(item, dict)]
    if kind == "text":
        return has_text_block(text) or any(_preview_text(item) for item in previews)
    files = [item for item in getattr(loop, "produced_files", []) or [] if isinstance(item, dict)]
    if kind == "file":
        return bool(files) or any(item.get("preview_kind") == "file" for item in previews)
    return _shown_embeds(loop, text) or any(_preview_image(item) for item in previews) or \
        any(item.get("kind") == "image" or str(item.get("path") or item.get("name") or "").lower().endswith(
            IMAGE_SUFFIXES) for item in files)


def applies(loop: Any) -> bool:
    """A conversation turn of the main agent at the window: never coding, plan, network-user or delegated turns."""
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    if config is None or context is None or getattr(config, "coding", False) or not getattr(config, "stream_to_user",
                                                                                              False):
        return False
    return not (getattr(context, "plan_mode", False) or getattr(context, "restricted", False)
                or getattr(context, "delegation_depth", 0))


def panel_note(loop: Any, text: str) -> str:
    """The step note for a side panel announced (or a Maps link faked as an image) when nothing was shown."""
    tools = getattr(loop, "_tools", {}) or {}
    if SHOW_TOOL not in tools or getattr(loop, "produced_previews", None):
        return ""
    faked = any(MAPS_LINK.match(target) for target in EMBEDDED_IMAGE.findall(text or ""))
    if not (ANNOUNCE_PANEL.search(text or "") or faked):
        return ""
    return PANEL_NOTE.format(what="a map" if faked or "map" in (text or "").lower() else "something", tool=SHOW_TOOL)


def note(loop: Any, text: str) -> str:
    """The step note for an announced work that is not there ("" when there is none, or the check does not apply)."""
    if not enabled(getattr(getattr(loop, "_services", None), "settings", None)) or not applies(loop):
        return ""
    panel = panel_note(loop, text)
    if panel:
        return panel
    for kind, template, what in (("text", ANNOUNCE_TEXT, "a text of yours"), ("image", ANNOUNCE_IMAGE, "an image"),
                                 ("image", MADE_IMAGE, "an image you say you made"),
                                 ("file", MADE_FILE, "a document you say you made")):
        phrase = announced(text, template)
        if phrase and not carried(loop, text, kind):
            if kind == "text":
                fix = FIX_TEXT
            elif kind == "file":
                fix = FIX_FILE
            else:
                tools = getattr(loop, "_tools", {}) or {}
                missing = missing_files(text)
                if (missing or template == MADE_IMAGE) and MAKE_TOOL in tools and SHOW_TOOL in tools:
                    fix = (MISSING_FILE.format(path=missing[0]) if missing else "") + FIX_MAKE.format(make=MAKE_TOOL,
                                                                                                         show=SHOW_TOOL)
                else:
                    fix = (MISSING_FILE.format(path=missing[0]) if missing else "") + (
                        FIX_IMAGE.format(tool=SHOW_TOOL) if SHOW_TOOL in tools else FIX_IMAGE_NO_TOOL)
            return NOTE.format(what=what, phrase=phrase, fix=fix)
    return ""


__all__ = ["ANNOUNCE_TEXT", "ANNOUNCE_IMAGE", "MADE_IMAGE", "MADE_FILE", "enabled", "announced", "has_text_block", "missing_files", "carried",
           "applies", "panel_note", "note"]
