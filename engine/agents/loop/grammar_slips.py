"""
Italian slips a dictionary cannot see in a chat answer (agent.answer_words_check, the non-words' own switch): a wrong
person or verb among right words ("Sono qui, legge e ho finito", "il treno sta davvero lunghissimo") and
every kind a talk line has (engine/assistant/style/speech_slips.py: one entry point for both). One rewrite naming the
correction, never a replacement by code; his message is the context ("legavi" is read against a talk of reading); a
chat has one listener, so "voi" to him is a slip (plural_you).
"""

from __future__ import annotations

from typing import Any

NOTE = "[System note] {notes} Write the same answer again in correct Italian."


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.loop.language_check import CLEAR, _scores
    from engine.assistant.style import speech_slips

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_words_check", False) or not applies(loop) or _scores(text or "").get("it", 0) < CLEAR:
        return ""
    kinds = dict.fromkeys(kind for kind, _, _ in speech_slips.found(text, "it", request_of(loop)))
    return NOTE.format(notes=" ".join(speech_slips.NOTES[kind] for kind in kinds)) if kinds else ""


__all__ = ["NOTE", "note"]
