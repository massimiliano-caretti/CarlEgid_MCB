"""
The artifact CarlEgid makes itself when the model did not (the owner asked for an artifact by name, so an artifact is
the expected outcome; measured live 2026-11-15 with qwen3.5:9b: "un artefatto documento" came back as Markdown in a
```markdown fence in the chat, "un artefatto foglio di calcolo" as an .xlsx written by run_python).

After the loop of a turn with an artifact intent (turn_intent.py) that ended without a successful artifact_publish:

  a file made in the turn    the last .xlsx / .ods / .csv / .docx / .odt / .pptx ... the turn produced becomes the
                             artifact (importing.py, through the service's import_file)
  one block in the answer    the answer holds exactly ONE fenced block and its language fits the kind guessed from
                             the words (pick()): markdown -> document / slides (a Markdown table also a sheet), csv /
                             tsv -> spreadsheet / dashboard, mermaid, jsx / tsx (or js with export default) -> react,
                             svg (or xml with <svg) -> svg, html -> page, 'note: / box: / arrow:' lines -> whiteboard,
                             a list of 3 items or more (markdown or no language) -> tracker when a list was asked for,
                             any code -> code; no fence: one Markdown table for a sheet, such lines for a board, the
                             list's lines (with their headings) for a tracker

It is published with author "assistant" and the label "From the answer"; the answer gets the same chat card as
artifact_publish (common.card) and one short line ("I made the artifact ..."), both saved on the answer. A turn whose
message did not name an artifact never gets here (its intent is None), nor a turn closed by a question or the system.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.naming import made_line
from engine.core import stream_events
from engine.core.i18n import localized, msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([\w+#.-]*)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
_MD_TABLE = re.compile(r"(?:^[ \t]*\|.*\|[ \t]*\n){2,}", re.M)
_MD_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", re.M)
_BOARD_LINE = re.compile(r"^\s*(?:title|note(?: \w+)?|box|circle|text|arrow|line)\s*:.+$", re.I | re.M)
_HEADING = re.compile(r"^\s*#{1,3}\s+(.+?)\s*#*\s*$", re.M)
_LIST_ITEM = re.compile(r"^\s{0,3}(?:\d{1,6}[.)]|[-*+])\s+\S", re.M)
_LIST_HEADING = re.compile(r"^\s{0,3}#{1,4}\s+\S")
MIN_BOARD_LINES = 3
MIN_LIST_ITEMS = 3
MAX_TITLE = 80
PUBLISH = "artifact_publish"

PATHS = {"spreadsheet": "sheet.csv", "dashboard": "data.csv", "document": "index.md", "slides": "slides.md",
         "mermaid": "diagram.mmd", "react": "App.jsx", "svg": "image.svg", "page": "index.html",
         "whiteboard": "board.txt", "tracker": "tracker.md"}
CODE_EXTENSIONS = {"python": "py", "py": "py", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts",
                   "bash": "sh", "sh": "sh", "shell": "sh", "c++": "cpp", "cpp": "cpp", "c": "c", "java": "java",
                   "go": "go", "rust": "rs", "rs": "rs", "ruby": "rb", "php": "php", "sql": "sql", "r": "r",
                   "julia": "jl", "kotlin": "kt", "swift": "swift", "css": "css", "json": "json", "yaml": "yaml",
                   "c#": "cs", "csharp": "cs", "lua": "lua", "matlab": "m", "latex": "tex", "tex": "tex"}


def _fits(language: str, body: str) -> list[str]:
    """The kinds a fenced block of this language can be, in preference order."""
    lang = language.lower()
    table = bool(_MD_RULE.search(body))
    if len(_BOARD_LINE.findall(body)) >= MIN_BOARD_LINES:
        return ["whiteboard"]
    listed = len(_LIST_ITEM.findall(body)) >= MIN_LIST_ITEMS
    if lang in ("markdown", "md"):
        return ["document", "slides", *(["tracker"] if listed else []), *(["spreadsheet", "dashboard"] if table else [])]
    if lang in ("csv", "tsv"):
        return ["spreadsheet", "dashboard"]
    if lang == "mermaid":
        return ["mermaid"]
    if lang in ("jsx", "tsx") or (lang in ("javascript", "js", "react") and "export default" in body):
        return ["react", "code"]
    if lang == "svg" or (lang in ("xml", "html", "") and body.lstrip().startswith("<svg")):
        return ["svg"]
    if lang == "html":
        return ["page", "code"]
    if not lang and table:
        return ["spreadsheet", "dashboard", "document"]
    return ["code", "tracker"] if not lang and listed else ["code"]


def _code_path(language: str) -> str:
    ext = CODE_EXTENSIONS.get(language.lower(), "")
    if not ext and re.fullmatch(r"[a-z0-9]{1,8}", language.lower()):
        ext = language.lower()
    return f"snippet.{ext or 'txt'}"


def _source(kind: str, language: str, body: str) -> dict[str, str]:
    if kind == "code":
        return {"path": _code_path(language), "content": body}
    if kind == "react" and language.lower() == "tsx":
        return {"path": "App.tsx", "content": body}
    if kind in ("spreadsheet", "dashboard") and language.lower() in ("markdown", "md") and _MD_TABLE.search(body):
        body = _MD_TABLE.search(body).group(0)          # the table of a Markdown block
    return {"path": PATHS[kind], "content": body}


def pick(answer: str, kind: str | None) -> tuple[str, dict[str, str]] | None:
    """(kind, its file) when the answer carries the artifact the turn asked for (module docstring), else None."""
    text = str(answer or "")
    blocks = _FENCE.findall(text)
    if len(blocks) > 1:                                  # several: only when exactly one is of the kind asked for
        fitting = [block for block in blocks if kind and kind != "code" and block[2].strip()
                   and kind in _fits(block[1], block[2])]
        if len(fitting) != 1:
            return None
        blocks = fitting
    if len(blocks) == 1:
        _, language, body = blocks[0]
        if not body.strip():
            return None
        fits = _fits(language, body)
        chosen = kind if kind in fits else (fits[0] if kind is None or kind == "code" else None)
        if kind == "code":
            chosen = "code"
        return (chosen, _source(chosen, language, body)) if chosen else None
    if kind in ("spreadsheet", "dashboard"):
        tables = [found.group(0) for found in _MD_TABLE.finditer(text) if _MD_RULE.search(found.group(0))]
        return (kind, {"path": PATHS[kind], "content": tables[0]}) if len(tables) == 1 else None
    if kind == "whiteboard":
        lines = [found.group(0).strip() for found in _BOARD_LINE.finditer(text)]
        return (kind, {"path": PATHS[kind], "content": "\n".join(lines)}) if len(lines) >= MIN_BOARD_LINES else None
    if kind == "tracker":
        lines = [line for line in text.splitlines() if _LIST_ITEM.match(line) or _LIST_HEADING.match(line)]
        items = sum(1 for line in lines if _LIST_ITEM.match(line))
        return (kind, {"path": PATHS[kind], "content": "\n".join(lines)}) if items >= MIN_LIST_ITEMS else None
    return None


_QUOTED = re.compile(r'[«"“„「]([^»"”“」\n]{3,60})[»"”“」]')
_SUBJECT = re.compile(r"^\W*(?:(?:con|di|del|della|dei|delle|sul|sulla|su|per|with|of|about|for|on|avec|sur|de|"
                      r"sobre|con|para|mit|über|zu|о|об|про)\s+)?(?:(?:la|il|lo|le|i|gli|l'|un|una|uno|the|a|an|le|"
                      r"les|el|los|las|o|os|as|der|die|das|ein|eine)\s+)?", re.I)


def _subject(user_text: str, kind: str | None) -> str:
    """The request's subject: the words after the kind's word, up to the first ':' or '.' ("la spesa settimanale")."""
    from engine.assistant.artifacts.turn_intent import KIND_WORDS, LIST_WORDS

    text = " ".join(str(user_text or "").split())
    found = next((words.search(text.lower()) for name, words in (*KIND_WORDS, ("tracker", LIST_WORDS))
                  if name == kind and words.search(text.lower())), None)
    rest = re.sub(r"^\w*", "", text[found.end():]) if found else text.split(":", 1)[-1]   # the rest of the word
    rest = _SUBJECT.sub("", re.split(r"[:.;!?\n]", rest, maxsplit=1)[0]).strip(" ,-")
    if len(rest) > MAX_TITLE:
        rest = rest[:MAX_TITLE].rsplit(" ", 1)[0]
    return rest[:1].upper() + rest[1:]


def title_of(content: str, user_text: str, answer: str = "", kind: str | None = None) -> str:
    """The first Markdown heading of the source, else a name the answer quotes ("Spesa Settimanale"), else the
    request's subject, else the request in a few words."""
    heading = _HEADING.search(content or "")
    if heading:
        return heading.group(1).strip()[:MAX_TITLE]
    outside = _FENCE.sub("", answer or "")
    quoted = _QUOTED.search(outside)
    if quoted:
        return quoted.group(1).strip()
    subject = _subject(user_text, kind)
    if len(subject) >= 3:
        return subject
    words = " ".join(str(user_text or "").split())
    return (words[:MAX_TITLE].rsplit(" ", 1)[0] if len(words) > MAX_TITLE else words) or "Artifact"


def _published(loop: Any) -> bool:
    return any(name == PUBLISH and ok for name, ok in getattr(loop, "tool_log", None) or [])


def _made_file(loop: Any, kind: str | None) -> Path | None:
    """The last office / data file the turn produced that can become an artifact of that kind (or of any kind)."""
    from engine.assistant.artifacts.importing import IMPORTABLE, KINDS_BY_SUFFIX

    if kind is not None and kind not in IMPORTABLE:
        return None                                       # a board, a diagram... is never an office file
    wanted = IMPORTABLE[kind] if kind else tuple(KINDS_BY_SUFFIX)
    for info in reversed(list(getattr(loop, "produced_files", None) or [])):
        path = Path(str(info.get("path") or ""))
        if path.suffix.lower() in wanted and path.suffix.lower() not in (".txt", ".md") and path.is_file():
            return path
    return None


def reminder(loop: Any, answer: str) -> str:
    """The one note of an artifact turn whose answer neither published nor carries the artifact ("Fatto!", "Creo
    subito il cruscotto"): the call to make now. "" when it published, when CarlEgid can publish the answer or a file
    it made (after_loop), or when the answer asks the user something (a question waits for its answer)."""
    from engine.assistant.artifacts.turn_intent import FORMATS

    intent = getattr(loop, "artifact_intent", None) or {}
    kind = intent.get("kind")
    text = str(answer or "").strip()
    if not intent or _published(loop) or text.endswith("?"):
        return ""
    if not intent.get("artifact_id") and (pick(text, kind) is not None or _made_file(loop, kind) is not None):
        return ""
    if intent.get("artifact_id"):                        # the open artifact: its change, never a question about it
        from engine.assistant.artifacts.edits import KINDS
        how = ('ops=[{"op": ..., "at": ..., "text": ...}] as the note shows' + (
            ' (or edits=[{"old": ..., "new": ...}] for a few words)' if kind == "document" else "")
            if kind in KINDS else 'edits=[{"old": ..., "new": ...}] (or content = all of it)')
        return (f'You have not changed the artifact: nothing was saved. Call artifact_publish(artifact_id='
                f'"{intent["artifact_id"]}", base_version={intent.get("version")}, {how}) now, then answer in one '
                f"sentence.")
    call = f'artifact_publish(kind="{kind or "<the kind>"}", title=..., content=...)'
    return (f"You have not published the artifact: nothing was made. Call {call} now with all of its content, "
            f"then answer in one sentence. {FORMATS.get(kind or '', '')}").strip()


async def after_loop(services: ConversationStorage, turn: Any) -> str:
    """The turn's final text, with the line about the artifact CarlEgid made from it when it made one."""
    from engine.assistant.artifacts.service import Viewer, artifact_service
    from engine.assistant.artifacts.store import ArtifactError
    from engine.tools.artifacts.common import card

    loop, request, text = turn.loop, turn.request, turn.final_text or ""
    intent = turn.artifact_intent
    if not intent or loop is None or loop.closed_by_system or _published(loop):
        return text
    kind = intent.get("kind")
    language = getattr(turn.tool_context, "language", "") or getattr(request, "language", "") or ""
    service = artifact_service(services)
    viewer = Viewer(user_id=request.user_id, local=not (request.restricted or getattr(request, "remote", False)))
    label = localized(msg("From the answer"), language)
    try:
        made = _made_file(loop, kind)
        if made is not None:
            data = await asyncio.to_thread(made.read_bytes)
            record = await asyncio.to_thread(service.import_file, viewer, made.name, data, kind if kind in (
                "spreadsheet", "dashboard", "document", "slides") else None, "", turn.conversation_id, "assistant")
        else:
            found = pick(text, kind)
            if found is None:
                return text
            chosen, source = found
            title = title_of(source["content"], turn.user_text, text, chosen)
            record = await asyncio.to_thread(service.create, viewer, title,
                                             [source], chosen, "", "", None, turn.conversation_id, "assistant", label)
    except (ArtifactError, OSError, ValueError) as error:          # the answer stays as it was
        logger.info("No artifact made from the answer: %s", getattr(error, "message", error))
        return text
    loop.trace.event("artifact_fallback", f"{record['kind']} from the {'file' if made else 'answer'}", problem=True)
    line = "\n\n" + localized(made_line(record, record["title"]), language)
    shown = card(record)
    messages = services.conversations.list_messages(turn.conversation_id)
    answer = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    if answer is not None:
        services.conversations.append_text(answer["id"], line)
        services.conversations.append_attachment(answer["id"], shown)
    await turn.emit(stream_events.attachment(shown))
    return text + line
