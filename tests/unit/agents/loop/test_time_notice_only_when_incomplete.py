"""The owner, 2026-11-16: the time notice ("Scusami, ci ho messo troppo...") only on an answer that is really incomplete
(cut in mid-sentence, a promised part missing, no final), never on a complete answer that met the turn's timer."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import chat_budget
from engine.agents.loop.turn_notices import TurnNoticesMixin

COMPLETE = ("Il treno per l'aeroporto parte ogni 15 minuti da Termini.", "Ecco tre opzioni:\n- il treno\n- il bus\n- il taxi",
            "Fatto! 😊", "Here is the code:\n```python\nprint(1)\n```", "Ti consiglio il Leonardo Express (14 €).")
INCOMPLETE = ("", "Il treno per l'aeroporto parte ogni", "Ecco le opzioni:", "Ti consiglio il treno, il bus,",
              "Sto ancora cercando gli orari, ti farò sapere.", "Ecco cinque opzioni:\n- il treno\n- il bus.",
              "Here is the code:\n```python\nprint(1)", "Let me check the timetable for you.")


def test_complete_answers_are_told_apart_from_cut_ones():
    assert not any(chat_budget.incomplete(text) for text in COMPLETE)
    assert all(chat_budget.incomplete(text) for text in INCOMPLETE)


class _Loop(TurnNoticesMixin):
    def __init__(self, closing: str):
        self._config = SimpleNamespace(coding=False, stream_to_user=True, max_steps=8)
        self._ctx = SimpleNamespace(language="it")
        self._trace = SimpleNamespace(event=lambda *args, **kwargs: None)
        self._closed_by_time, self.tool_outputs, self._closing = True, [], closing

    async def _closing_answer(self) -> str:
        return self._closing


def test_the_notice_is_said_only_before_an_incomplete_closing_answer():
    done = "Il Leonardo Express parte da Termini ogni 15 minuti e costa 14 €."
    assert asyncio.run(_Loop(done)._step_limit_text()) == done
    cut = "Il Leonardo Express parte da Termini ogni"
    text = asyncio.run(_Loop(cut)._step_limit_text())
    assert text.startswith("Scusami, ci ho messo troppo") and text.endswith(cut)
    assert asyncio.run(_Loop("")._step_limit_text()).startswith("Scusami, ci ho messo troppo")     # no final at all
