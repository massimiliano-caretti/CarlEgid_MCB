"""
Faithful news in the chat's answer (engine/assistant/faithful_news.py; the AppliCE side: tools/artifacts/news_check.py).

After a turn about news (factual_requests.about_news) whose headlines were read in this chat, the saved answer is
checked line by line against them: a line that adds to its headline is replaced by the headline itself (title,
outlet, time, link, written by the code), a line no headline supports is removed, and one sentence under the answer
says so. The chat is shown again at once. Deterministic, no model call. The owner, 2026-12-14: news must never be
distorted or invented.

    after_answer(services, turn) -> the final text (changed or as it was)
"""

from __future__ import annotations

from typing import Any

from engine.assistant import faithful_news
from engine.assistant.factual_requests import about_news
from engine.core import stream_events
from engine.core.i18n import localized, msg
from engine.core.service_views import ConversationStorage
from engine.storage.conversation_store.turn_snapshot import chat_messages


async def after_answer(services: ConversationStorage, turn: Any) -> str:
    text = str(turn.final_text or "")
    if not text or turn.coding_task or not about_news(turn.user_text):
        return text
    headlines = faithful_news.recent(turn.conversation_id)
    if not headlines:
        return text
    checked, changes = faithful_news.faithful(text, headlines)
    if not changes:
        return text
    language = getattr(turn.tool_context, "language", "") or getattr(turn.request, "language", "") or ""
    checked += "\n\n" + localized(msg("Some lines were set back to the sources' own headlines: the news is reported "
                                      "only as the sources wrote it."), language)
    messages = services.conversations.list_messages(turn.conversation_id)
    answer = next((m for m in reversed(messages) if m["role"] == "assistant" and not m.get("tool_calls")), None)
    if answer is None:
        return text
    services.conversations.set_text(answer["id"], checked)
    trace = getattr(getattr(turn, "loop", None), "trace", None)
    if trace is not None:
        trace.event("faithful_news", f"{len(changes)} line(s) set back to the headlines", problem=True)
    await turn.emit(stream_events.history(chat_messages(services, turn.conversation_id), full=True))
    return checked


__all__ = ["after_answer"]
