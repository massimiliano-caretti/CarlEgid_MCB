"""
Groups and dates:

  - "voi" is right with more than one listener (speech_slips), the chat gate asks for "tu" in a chat;
  - the date check's notes and the upcoming line follow the turn's language, and the Now line is still read back.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

from engine.agents.loop import date_check, grammar_slips
from engine.assistant.style import speech_slips
from engine.core.awareness import calendar_names
from engine.memory import upcoming


def test_voi_is_right_with_more_than_one_listener():
    line = "Sì, certo, raccontatelo pure."
    assert speech_slips.found(line) and speech_slips.found(line, one_listener=False) == []


def _chat(participants: list) -> SimpleNamespace:
    conversations = SimpleNamespace(get_conversation=lambda cid: {"id": cid, "participants": participants})
    agent = SimpleNamespace(answer_words_check=True)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent), conversations=conversations),
                           echo_request="", _config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=[],
                           _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0,
                                                conversation_id="c1"))


def test_the_chat_gate_asks_for_tu_in_a_chat():
    answer = ("Grazie a voi per questo bel pomeriggio di giochi e di torte, è molto gentile da parte vostra: non vedo "
              "l'ora di sapere come è finita, raccontatemelo pure con calma quando potete.")
    assert "\"tu\"" in grammar_slips.note(_chat([]), answer)


def test_the_date_check_notes_follow_the_turn_language():
    friday = datetime(2026, 11, 20, 10, 0)
    calendar_names.dates_in("it")
    try:
        hits = date_check.check("Domani, sabato, ci vediamo. Il 22 novembre è lunedì.", friday)
        facts = " ".join(hit.fact for hit in hits)
        assert "domenica" in facts and "22 novembre 2026" in facts and "Sunday" not in facts
        loop = SimpleNamespace(_turn_note="- Now: venerdì 20 novembre 2026, 10:00 (morning)")
        assert date_check.turn_moment(loop).strftime("%d %m %Y %H:%M") == "20 11 2026 10:00"
        assert upcoming._day(date(2026, 11, 23), date(2026, 11, 22)) == "lun 23 nov (tomorrow)"
    finally:
        calendar_names.dates_in(None)
    hits = date_check.check("Il 22 novembre è lunedì.", friday)
    assert "Sunday" in " ".join(hit.fact for hit in hits)                  # no turn language: English, as before

