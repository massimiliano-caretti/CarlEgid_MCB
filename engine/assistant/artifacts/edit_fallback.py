"""
The change of an OPEN artifact that CarlEgid publishes itself when the model wrote it in the answer instead of calling
artifact_publish (the twin of answer_fallback.py, which does it for an artifact asked for by name).

After the loop of a turn with an open artifact (chat_turn.py) whose message asks a change (turn_intent.for_open), when
no artifact_publish succeeded (the one reminder of final_rewrites already ran):

  ops in the answer     a ```json block (or the bare JSON) holding {"ops": [...], "cells": {...}} or a list of ops:
                        applied as artifact_publish would (edits/__init__.py), on the version the note showed
  the whole source      one fenced block of the kind's own language that keeps the artifact recognisable:
                        a document (markdown) keeping at least half of its headings, a deck (markdown) keeping half
                        of its slide titles, a sheet (csv / a Markdown table) with the same header row
Anything else: nothing is published (a guess would overwrite the user's work). Published with author "assistant" and
the label "From the answer"; the answer gets the chat card and one line ("I updated the artifact ...").
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from engine.assistant.artifacts.naming import updated_line
from engine.core import stream_events
from engine.core.i18n import localized, msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([\w+#.-]*)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.M | re.S)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.M)
SOURCE_PATHS = {"document": "index.md", "slides": "slides.md", "spreadsheet": "sheet.csv"}


def ops_in(answer: str) -> dict[str, Any] | None:
    """{ops, cells} written in the answer (a json block or the bare object), None when there are none."""
    candidates = [body for _, language, body in _FENCE.findall(answer or "") if language.lower() in ("json", "")]
    text = (answer or "").strip()
    if text.startswith(("{", "[")):
        candidates.append(text)
    for body in candidates:
        try:
            value = json.loads(body)
        except ValueError:
            continue
        if isinstance(value, list) and value and all(isinstance(item, dict) and "op" in item for item in value):
            return {"ops": value}
        if isinstance(value, dict):
            arguments = value.get("arguments") if isinstance(value.get("arguments"), dict) else value
            if any(arguments.get(key) for key in ("ops", "cells", "slides", "section", "theme")):
                return arguments
    return None


def _kept(old: list[str], new: list[str]) -> bool:
    old_set = {" ".join(item.lower().split()) for item in old if item.strip()}
    new_set = {" ".join(item.lower().split()) for item in new if item.strip()}
    return bool(old_set) and len(old_set & new_set) * 2 >= len(old_set)


def source_in(answer: str, kind: str, current: str) -> dict[str, str] | None:
    """{path, content} of the one fenced block that is the artifact's whole new source, None otherwise."""
    from engine.assistant.artifacts.kinds import slides_model

    blocks = [(language.lower(), body) for _, language, body in _FENCE.findall(answer or "") if body.strip()]
    if len(blocks) != 1 or kind not in SOURCE_PATHS:
        return None
    language, body = blocks[0]
    if kind == "document" and language in ("markdown", "md", "") and _kept(_HEADING.findall(current),
                                                                          _HEADING.findall(body)):
        return {"path": SOURCE_PATHS[kind], "content": body}
    if kind == "slides" and language in ("markdown", "md", ""):
        old = [slide.text("title") for slide in slides_model.read({slides_model.MARKDOWN_ENTRY: current}).slides]
        new = [slide.text("title") for slide in slides_model.read({slides_model.MARKDOWN_ENTRY: body}).slides]
        return {"path": SOURCE_PATHS[kind], "content": body} if _kept(old, new) else None
    if kind == "spreadsheet" and language in ("csv", "tsv", "markdown", "md", ""):
        first = lambda text: " ".join(re.split(r"[,;\t|]", text.strip().splitlines()[0].strip(" |").lower()))  # noqa: E731
        if current.strip() and body.strip() and first(current).split() == first(body).split():
            return {"path": SOURCE_PATHS[kind], "content": body}
    return None


def _published(loop: Any) -> bool:
    return any(name == "artifact_publish" and ok for name, ok in getattr(loop, "tool_log", None) or [])




def _attach(services: ConversationStorage, conversation_id: str, shown: dict, line: str = "") -> None:
    """The card (and a line) on the turn's answer message, so the chat shows it when reopened."""
    messages = services.conversations.list_messages(conversation_id)
    answer = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    if answer is not None:
        if line:
            services.conversations.append_text(answer["id"], line)
        services.conversations.append_attachment(answer["id"], shown)


async def _from_answer(service: Any, viewer: Any, record: dict, text: str) -> list[dict] | None:
    """The files of the change written in the answer (ops or the whole source), None when there is none."""
    from engine.assistant.artifacts.chat_turn import sheet_csv
    from engine.assistant.artifacts.service import MAX_SOURCE_CHARS
    from engine.tools.artifacts.publish_ops import ops_files

    arguments = ops_in(text)
    if arguments is not None:
        files, problem = await asyncio.to_thread(ops_files, service, viewer, record, arguments, [])
        if problem:
            logger.info("Ops in the answer not applied: %s", problem)
            return None
        return files
    read = await asyncio.to_thread(service.read, record["id"], viewer, None, None, MAX_SOURCE_CHARS)
    current = read.get("content") if isinstance(read.get("content"), str) else ""
    if record.get("kind") == "spreadsheet":
        current = sheet_csv(current) or ""
    found = source_in(text, record.get("kind") or "", current)
    return [found] if found is not None else None


async def after_loop(services: ConversationStorage, turn: Any) -> str:
    """The turn's final text, with the line about the change CarlEgid published from it when it published one: the
    change written in the answer, else the guessed part of the message's plan (request_plan.py)."""
    from engine.assistant.artifacts.request_plan import LABEL, candidate_files
    from engine.assistant.artifacts.service import Viewer, artifact_service
    from engine.assistant.artifacts.store import ArtifactError
    from engine.tools.artifacts.common import card

    loop, request, text = turn.loop, turn.request, turn.final_text or ""
    context = turn.artifact_context or {}
    if context.get("plan_card"):                      # the version the plan published before the model ran
        _attach(services, turn.conversation_id, context["plan_card"])
    intent = getattr(loop, "artifact_intent", None) if loop is not None else None
    asked = bool(intent and intent.get("artifact_id"))
    if not context or loop is None or loop.closed_by_system or _published(loop) or context.get("plan_complete"):
        return text
    if context.get("can_edit") is False or not (asked or context.get("plan_candidate")):
        return text
    service = artifact_service(services)
    viewer = Viewer(user_id=request.user_id, local=not (request.restricted or getattr(request, "remote", False)))
    language = getattr(turn.tool_context, "language", "") or getattr(request, "language", "") or ""
    try:
        record = await asyncio.to_thread(service.get_as, context["id"], viewer, "editor")
        files, label, why = (await _from_answer(service, viewer, record, text) if asked else None), \
            "From the answer", "change from the answer"
        if files is None and context.get("plan_candidate"):
            files, label, why = candidate_files(context), LABEL, "change guessed from the message"
        if not files:
            return text
        updated = await asyncio.to_thread(service.publish, record["id"], viewer, files, "assistant",
                                          localized(msg("From your message") if label == LABEL else msg("From the answer"), language),
                                          context.get("version"))
    except (ArtifactError, OSError, ValueError) as error:
        logger.info("Open artifact not changed after the turn: %s", getattr(error, "message", error))
        return text
    loop.trace.event("artifact_fallback", f"{updated['kind']} {why}", problem=True)
    line = "\n\n" + localized(updated_line(updated, updated["title"]), language)
    shown = card(updated)
    _attach(services, turn.conversation_id, shown, line)
    await turn.emit(stream_events.attachment(shown))
    return text + line
