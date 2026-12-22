"""
The AppliCE of an answer sent into the Telegram chat as widgets (integrations.telegram.applice_widgets, off by
default); telegram.py creates one TelegramWidgets per bridge.

When
  - an answer delivered to the paired private chat carries AppliCE cards ({"kind": "artifact"}: created or updated in
    that turn): a turn written on Telegram, the live replica of a PC turn, the mirror, the owner's own agent task. Any
    other address (a group, an allow-listed sender's chat) gets today's behaviour: nothing;
  - the owner sends /applice: the last AppliCE of the chat continued there (of its topic with topics on).
  At most MAX_PER_ANSWER widgets for one answer; the others get the line "<title> (open CarlEgid to see it)".
  Only the owner's own AppliCE (the paired CarlEgid account's: artifact_service.get), never one of a confidential chat
  (the deliver path stops before, /applice answers with the generic notice).

How
  compiler.compile_widget for the kinds with a runtime (form, quiz, tracker, timeline, board), sent with sendWidget:
  the caption is the title and CarlEgid's AI notice, which the widget also shows under its content (the owner's rule
  of the strongest disclaimers: always, the owner included).
  Over a limit, a kind with no runtime, data that cannot be read, or any API error (logged; a server without the
  method is not asked again until a restart): a snapshot instead, with the caption "<title> (open CarlEgid to see
  it)" and the notice:
    1. a PNG of the AppliCE's page (kinds/page_media.page_png, the PNG export's own headless browser, offline), with
       the machine-readable AI-generated mark (engine/storage/ai_mark.py: a channel always marks, decision 2A);
    2. else a PDF of the page (kinds/pdf.html_to_pdf: a browser or wkhtmltopdf);
    3. else, with neither tool on this computer, a short text: the AppliCE's Markdown export, cut to SUMMARY_CHARS.
  The snapshot runs in a worker thread (it can take seconds), never on the event loop.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.integrations.channels.telegram_api import TelegramApiError, thread_of

logger = logging.getLogger(__name__)

MAX_PER_ANSWER = 3                    # widgets for one answer (the rest: one line each)
MAX_SOURCE_BYTES = 2 * 1024 * 1024    # a source file read for the compiler
SNAPSHOT_WIDTH = 720
SUMMARY_CHARS = 1500
MAX_PHOTO_BYTES = 10 * 1024 * 1024    # sendPhoto: 10 MB, width + height <= 10000, sides at most 1:20


def _slug(title: str) -> str:
    return re.sub(r"\W+", "_", title.lower()).strip("_")[:40] or "applice"


def photo_size_ok(png: bytes) -> bool:
    """Whether sendPhoto takes this PNG (its IHDR width and height); otherwise it goes as a document."""
    if len(png) < 24 or not png.startswith(b"\x89PNG") or len(png) > MAX_PHOTO_BYTES:
        return False
    width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    return bool(width and height) and width + height <= 10000 and max(width, height) <= 20 * min(width, height)


def snapshot(files: dict[str, bytes], title: str) -> tuple[bytes, str, str] | None:
    """(data, mime, filename) of the AppliCE's page as a PNG, else a PDF; None when this computer has no tool for it."""
    from engine.assistant.artifacts.kinds.kind_code import inline_files
    from engine.assistant.artifacts.kinds.page_media import page_png
    from engine.assistant.artifacts.kinds.pdf import html_to_pdf

    name = _slug(title)
    if "index.html" not in files:
        return None
    made = page_png(files, f"{name}.png", SNAPSHOT_WIDTH)
    if made.ok and made.content:
        return made.content, "image/png", made.filename
    made = html_to_pdf(inline_files(files["index.html"].decode("utf-8", "replace"), files), f"{name}.pdf")
    if made.ok and made.content:
        return made.content, "application/pdf", made.filename
    return None


class TelegramWidgets:
    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._unsupported = False                     # the server has no sendWidget (404): off until a restart
        self._warned = False

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("applice_widgets", False)) and not self._unsupported

    def reset(self) -> None:
        self._unsupported = self._warned = False

    def _failed(self, exc: Exception) -> None:
        if getattr(exc, "status_code", 0) == 404:
            self._unsupported = True
        if not self._warned:
            self._warned = True
            logger.warning("Telegram widget refused, a snapshot sent instead: %s", exc)
        else:
            logger.debug("Telegram widget refused: %s", exc)

    # ------------------------------------------------------------------ #
    # When
    # ------------------------------------------------------------------ #

    async def offer(self, address: Any, attachments: list[dict]) -> list[dict]:
        """Sends the AppliCE cards of an answer (paired private chat only); returns the attachments left to send."""
        state = self._bridge.load_state()
        if not self.enabled or not state.paired or address is None or address != state.chat_id:
            return attachments
        cards: dict[str, dict] = {}
        for item in attachments or []:
            if isinstance(item, dict) and item.get("kind") == "artifact" and item.get("id"):
                cards.pop(str(item["id"]), None)
                cards[str(item["id"])] = item         # created then updated in one turn: sent once, as it is now
        rest = [item for item in attachments or [] if not (isinstance(item, dict) and item.get("kind") == "artifact")]
        for number, card in enumerate(cards.values()):
            if number < MAX_PER_ANSWER:
                await self.send(address, card["id"], state)
            else:
                await self._bridge.send(address, msg("{name} (open CarlEgid to see it)", name=str(card.get("title") or "")))
        return rest

    async def command(self, state: Any, address: Any) -> None:
        """/applice: the last AppliCE of the chat continued here (or of this topic)."""
        conversation_id = self._conversation(state, address)
        if conversation_id and self._bridge._confidential(conversation_id):
            from engine.security.privacy.sensitive import withheld_notice
            await self._bridge.send(address, withheld_notice())
            return
        found = self._last_applice(conversation_id) if conversation_id else None
        if found is None:
            await self._bridge.send(address, msg("No AppliCE in this chat yet."))
            return
        await self.send(address, found, state)

    def _conversation(self, state: Any, address: Any) -> str | None:
        thread = thread_of(address)
        if thread is not None and self._bridge.topics.enabled:
            for conversation_id, entry in (state.topics or {}).items():
                if isinstance(entry, dict) and str(entry.get("thread")) == str(thread):
                    return conversation_id
            return None
        return state.conversation_id

    def _last_applice(self, conversation_id: str) -> str | None:
        try:
            messages = self._bridge._services.conversations.list_messages(conversation_id)
        except Exception:
            return None
        for message in reversed(messages):
            for item in reversed(message.get("attachments") or []):
                if isinstance(item, dict) and item.get("kind") == "artifact" and item.get("id"):
                    return str(item["id"])
        return None

    # ------------------------------------------------------------------ #
    # How
    # ------------------------------------------------------------------ #

    async def send(self, address: Any, artifact_id: str, state: Any) -> str:
        """One AppliCE: "widget", "snapshot", "summary", or "" (not the owner's, or nothing could be sent)."""
        from engine.assistant.artifacts.service import artifact_service
        from engine.assistant.artifacts.store import ArtifactError
        from engine.integrations.channels.telegram_widgets.compiler import KINDS, compile_widget   # lazy: the kinds
        from engine.security.auth.ai_disclosure import notice_text

        services = self._bridge._services
        service = artifact_service(services)
        try:
            record = service.get(artifact_id, state.owner_user_id)
        except ArtifactError:
            return ""                                 # never another account's AppliCE
        language = state.language or None
        notice = notice_text(language)
        title = str(record.get("title") or "AppliCE")
        files = self._files(service, record)
        why = f"no widget for the {record['kind']} kind"
        if record["kind"] in KINDS:
            texts = self._texts(files)
            board = self._board_state(services, record, texts) if record["kind"] == "board" else None
            widget, why = compile_widget(record["kind"], texts, title, language, notice, board)
            if widget is not None:
                try:
                    await self._bridge._api.send_widget(address, widget.html, widget.caption)
                    return "widget"
                except TelegramApiError as exc:
                    self._failed(exc)
                    why = exc.description
        logger.info("Telegram: AppliCE %s sent as a snapshot: %s", artifact_id, why)
        return await self._fallback(address, record, files, notice, state)

    @staticmethod
    def _files(service: Any, record: dict) -> dict[str, bytes]:
        """The current version's files (the page and its pictures for a snapshot, the sources for the compiler)."""
        store, number = service.store, int(record["current_version"])
        return {path: store.read_file(record["id"], number, path)[0]
                for path in store.manifest(record["id"], number)}

    @staticmethod
    def _texts(files: dict[str, bytes]) -> dict[str, str]:
        """The source files the kinds' readers take (form.md, quiz.json, tracker.md...)."""
        return {path: data.decode("utf-8", "replace") for path, data in files.items()
                if path != "index.html" and len(data) <= MAX_SOURCE_BYTES
                and path.rsplit(".", 1)[-1].lower() in ("md", "json", "txt", "csv")}

    @staticmethod
    def _board_state(services: ConversationStorage, record: dict, texts: dict[str, str]) -> list | None:
        """The board as its viewers left it (its db document), when it was made from this version of the source (a
        state of an older one is merged by the page when it opens: the source is shown until then)."""
        from engine.assistant.artifacts.kinds import kanban
        from engine.assistant.artifacts.kinds.kanban_text import signature
        from engine.assistant.artifacts.runtime.db import ArtifactDatabase

        try:
            found = ArtifactDatabase(services.database).get(record["id"], kanban.COLLECTION, kanban.DOCUMENT)
            data = (found or {}).get("data") or {}
            columns = data.get("columns")
            if not isinstance(columns, list) or not all(isinstance(column, dict) for column in columns):
                return None
            return columns if not data.get("sig") or data["sig"] == signature(kanban.load(texts)) else None
        except Exception:
            return None

    async def _fallback(self, address: Any, record: dict, files: dict[str, bytes], notice: str, state: Any) -> str:
        from engine.integrations.channels.telegram_widgets.compiler import caption
        from engine.storage import ai_mark

        title = str(record.get("title") or "AppliCE")
        note = self._bridge.say(msg("{name} (open CarlEgid to see it)", name=title))
        try:
            made = await asyncio.to_thread(snapshot, files, title)
        except Exception as exc:                      # a browser that crashed: the text below
            logger.info("Telegram: no snapshot of AppliCE %s: %s", record["id"], exc)
            made = None
        api = self._bridge._api
        if made is not None:
            data, mime, name = made
            if mime == "image/png":
                data = ai_mark.mark_bytes(data, ".png")   # a channel always marks (decision 2A)
            try:
                await api.send_file(address, name, data, mime, caption(note, notice),
                                    photo=mime == "image/png" and photo_size_ok(data))
                return "snapshot"
            except TelegramApiError as exc:
                logger.info("Telegram: snapshot of AppliCE %s refused: %s", record["id"], exc)
        summary = self._summary(record, state)
        await self._bridge.send(address, "\n\n".join(part for part in (summary, note, notice) if part))
        return "summary"

    def _summary(self, record: dict, state: Any) -> str:
        """The AppliCE's Markdown export, cut ("" for a kind without one)."""
        from engine.assistant.artifacts.service import artifact_service

        try:
            found = artifact_service(self._bridge._services).export(record["id"], state.owner_user_id, "md")
        except Exception:
            return ""
        if not found.get("ok"):
            return ""
        text = base64.b64decode(found["base64"]).decode("utf-8", "replace").strip()
        return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 1].rstrip() + "…"
