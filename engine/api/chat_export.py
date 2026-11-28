"""
GET /api/conversations/{id}/export (engine/api/routes/chat/conversations.py): the chat as a browser download.

  format=md         Markdown (readable; the default, and what an unknown format gives, as before)
  format=json       JSON (complete: the conversation and every field of every message)
  format=html       one self-contained page that opens offline (engine/formats/chat_export/html_page.py)
  format=jsonl      one message per line, for a fine-tuning set or an analysis (engine/formats/chat_export/jsonl.py)
  format=pdf        the HTML page printed offline (engine/api/chat_export_pdf.py page_pdf)
  format=pdf_latex  the typeset PDF (pandoc + LuaLaTeX), the chat's PDF before UNS-16
  versions=true     also the kept earlier versions (regenerated answers, edited branches); never without it
  lang=<code>       the interface language of the page's fixed words (HTML, PDF)

Every format is built in memory and sent as the response: nothing is stored on the computer. A TEMPORARY chat gets
the same browser download only, with Cache-Control: no-store; its PDF is printed inside temporary_chat.turn, so the
printer's working files live in its own TEMPORARY_CHAT/<id>/tmp and nothing is written outside it. The page is built
in a worker thread (a long chat never stalls the event loop). A stored file is embedded only when it belongs to this
chat or to another chat of the same user (the resolver below).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import Response

from engine.agents.chat import interlocutors as spaces
from engine.api import chat_export_pdf
from engine.core.i18n import mark, msg
from engine.core.ids import is_valid_id
from engine.core.service_views import ConversationStorage
from engine.storage import temporary_chat
from engine.storage.conversation_export import conversation_to_markdown
from engine.storage.conversation_timeline import build

FORMATS = ("md", "json", "html", "jsonl", "pdf", "pdf_latex")
MEDIA_TYPES = {"md": "text/markdown; charset=utf-8", "json": "application/json", "html": "text/html; charset=utf-8",
               "jsonl": "application/x-ndjson; charset=utf-8", "pdf": "application/pdf"}
NO_TEMPORARY_FOLDER = mark("The PDF of a temporary chat is made inside its own folder, which is not available now")


def _attachment(title: str, extension: str) -> str:
    """Content-Disposition of an export: HTTP headers are Latin-1, so non-ASCII titles go in filename* (RFC 6266)."""
    if title.isascii():
        return f'attachment; filename="{title}.{extension}"'
    fallback = "".join(c if c.isascii() else "_" for c in title)
    return f"attachment; filename=\"{fallback}.{extension}\"; filename*=UTF-8''{quote(f'{title}.{extension}')}"


def safe_title(conversation: dict) -> str:
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in conversation["title"]).strip() or "chat"


def file_resolver(services: ConversationStorage, conversation_id: str, user_id: str | None):
    """file id -> its path when the file is this chat's, or of another chat of the same user (a fork's shared file);
    None for anything else (another user's file, a missing one)."""
    allowed: dict[str, bool] = {conversation_id: True}

    def may_read(chat: str | None) -> bool:
        if not chat:
            return False
        if chat not in allowed:
            other = services.conversations.get_conversation(chat) if is_valid_id(chat) else None
            allowed[chat] = services.conversations.belongs_to(other, user_id)
        return allowed[chat]

    def resolve(file_id: str) -> Path | None:
        record = services.files.get(file_id) if is_valid_id(file_id) else None
        if not record or not may_read(record.get("conversation_id")):
            return None
        path = Path(str(record.get("path") or ""))
        return path if path.is_file() else None
    return resolve


def _page(services: ConversationStorage, conversation: dict, items: list, user_id: str | None, language: str,
          printable: bool = False) -> str:
    from engine.formats.chat_export import Embedder, Words, chat_page

    words = Words(language)
    embedder = Embedder(file_resolver(services, conversation["id"], user_id), words)
    return chat_page(conversation, items, embedder, words, printable=printable)


def _temporary_layout(conversation: dict):
    if not conversation.get("temporary"):
        return None
    layout = temporary_chat.layout_of(conversation["id"])
    if layout is None:
        raise HTTPException(status_code=409, detail=msg(NO_TEMPORARY_FOLDER))
    return layout


async def _pdf(services: ConversationStorage, conversation: dict, messages: list, hidden: list, items: list,
               user_id: str | None, language: str, title: str, typeset: bool) -> bytes:
    layout = _temporary_layout(conversation)
    markdown = conversation_to_markdown(conversation, messages, hidden)
    if typeset and not chat_export_pdf.typeset_available(services):
        raise HTTPException(status_code=503, detail=msg(chat_export_pdf.NO_TYPESET))
    html = "" if typeset else await asyncio.to_thread(_page, services, conversation, items, user_id, language, True)
    with temporary_chat.turn(layout):
        if typeset:
            return await chat_export_pdf.typeset_pdf(services, markdown, title)
        return await chat_export_pdf.page_pdf(services, html, markdown, title)


async def export(services: ConversationStorage, conversation: dict, user_id: str | None, format: str = "md",
                 versions: bool = False, language: str = "") -> Response:
    format = format if format in FORMATS else "md"
    conversation = spaces.annotate(services, conversation) or conversation
    conversation_id = conversation["id"]
    messages = services.conversations.list_messages(conversation_id)
    hidden = services.conversations.hidden_messages(conversation_id) if versions else []
    title = safe_title(conversation)
    items = build(conversation, messages, hidden) if format in ("html", "jsonl", "pdf") else []
    if format in ("pdf", "pdf_latex"):
        body: str | bytes = await _pdf(services, conversation, messages, hidden, items, user_id, language, title,
                                       format == "pdf_latex")
    elif format == "html":
        body = await asyncio.to_thread(_page, services, conversation, items, user_id, language)
    elif format == "jsonl":
        from engine.formats.chat_export import chat_lines
        body = await asyncio.to_thread(chat_lines, items)
    elif format == "json":
        whole = {**conversation, "messages": messages, **({"hidden_versions": hidden} if versions else {})}
        body = json.dumps(whole, ensure_ascii=False, indent=2)
    else:
        body = conversation_to_markdown(conversation, messages, hidden)
    extension = "pdf" if format == "pdf_latex" else format
    headers = {"Content-Disposition": _attachment(title, extension)}
    if conversation.get("temporary"):
        headers["Cache-Control"] = "no-store"             # a temporary chat: not even the browser's cache keeps it
    return Response(body, media_type=MEDIA_TYPES[extension], headers=headers)
