"""Owner's rule, 2026-11-16: the time notice only on an answer that is really incomplete
(cut in mid-sentence, a promised part missing, no final), never on a complete answer that met the turn's timer."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import chat_budget
from engine.agents.loop.turn_notices import TurnNoticesMixin

COMPLETE = ("Il tram per il museo passa ogni 20 minuti dal ponte.", "Ecco tre opzioni:\n- il tram\n- il bus\n- la bici",
            "Fatto! 😊", "Here is the code:\n```python\nprint(1)\n```", "Ti consiglio il tram storico (3 €).")
INCOMPLETE = ("", "Il tram per il museo passa ogni", "Ecco le opzioni:", "Ti consiglio il tram, il bus,",
              "Sto ancora cercando gli orari, ti farò sapere.", "Ecco cinque opzioni:\n- il tram\n- il bus.",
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
    done = "Il tram storico passa dalla piazza ogni 20 minuti e costa 3 €."
    assert asyncio.run(_Loop(done)._step_limit_text()) == done
    cut = "Il tram storico passa dalla piazza ogni"
    text = asyncio.run(_Loop(cut)._step_limit_text())
    assert text.startswith("Scusami, ci ho messo troppo") and text.endswith(cut)
    assert asyncio.run(_Loop("")._step_limit_text()).startswith("Scusami, ci ho messo troppo")     # no final at all
