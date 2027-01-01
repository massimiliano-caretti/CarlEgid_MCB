"""
Faithful news in the chat's answer (engine/agents/chat/faithful_answer.py): after a turn about news, the saved answer
says only what the headlines read in the chat say, and the chat is shown again. Made-up, neutral headlines.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.chat import faithful_answer
from engine.assistant import faithful_news as fn

HEADLINE = fn.Headline("Zero tiri in porta, la palla del gol regalata, la rissa nel finale: Aurora, il difensore è un problema",
                       "Gazzetta Due", "2026-12-14 07:40", "https://example.org/calcio/2")
ANSWER = ("Ecco le notizie di oggi:\n\n- **Aurora, rissa in finale**: zero tiri in porta per la squadra del gol "
          "regalato; la contesa culmina con una lite e l'accusa contro il difensore.\n"
          "- **Incendio a Valdora**: evacuate duecento famiglie dopo un'esplosione in centro.")


class _Conversations:
    def __init__(self):
        self.messages = [{"id": "u1", "role": "user", "content": "le notizie di oggi"},
                         {"id": "a1", "role": "assistant", "content": ANSWER}]

    def list_messages(self, _chat):
        return [dict(m) for m in self.messages]

    def set_text(self, message_id, text):
        next(m for m in self.messages if m["id"] == message_id)["content"] = text


def _turn(request: str, chat: str, emitted: list):
    async def emit(event):
        emitted.append(event)

    return SimpleNamespace(final_text=ANSWER, coding_task=False, user_text=request, conversation_id=chat,
                           tool_context=SimpleNamespace(language="it"), request=SimpleNamespace(language="it"),
                           loop=None, emit=emit)


def test_a_news_answer_is_told_with_the_headlines_only(monkeypatch):
    monkeypatch.setattr(faithful_answer, "chat_messages", lambda services, chat: services.conversations.messages)
    fn.remember("chat-answer", [HEADLINE])
    services, emitted = SimpleNamespace(conversations=_Conversations()), []
    text = asyncio.run(faithful_answer.after_answer(services, _turn("dammi le notizie di oggi", "chat-answer", emitted)))
    assert "lite" not in text and "Valdora" not in text
    assert HEADLINE.line() in text and HEADLINE.link in text
    assert text.startswith("Ecco le notizie di oggi:")
    assert services.conversations.messages[1]["content"] == text     # the saved answer changed too
    assert len(emitted) == 1                                         # the chat is shown again


def test_other_answers_stay_as_they_are():
    fn.remember("chat-other", [HEADLINE])
    services, emitted = SimpleNamespace(conversations=_Conversations()), []
    assert asyncio.run(faithful_answer.after_answer(services, _turn("scrivi una poesia", "chat-other", emitted))) == ANSWER
    assert asyncio.run(faithful_answer.after_answer(services, _turn("le notizie di oggi", "no-headlines", emitted))) == ANSWER
    assert services.conversations.messages[1]["content"] == ANSWER and emitted == []
