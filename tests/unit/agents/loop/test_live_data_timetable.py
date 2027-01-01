"""
A timetable no tool gave (live_data_check.py): its times of day and durations are claims; the ones a tool read or
the person wrote pass.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import live_data_check as live


def test_a_train_question_is_a_timetable():
    assert live.TIMETABLE.search("parto alle 17 lunedì da siena, come arrivo a parma in treno?")
    assert live.TIMETABLE.search("che volo c'è per Lisbona?") and not live.TIMETABLE.search("come stai?")


def test_invented_times_and_durations_but_never_the_known_ones():
    table = "06:10  1h35  ogni ora\n09:50  1h40\n14:20  1h25"
    assert live.times_unsupported(table, ["parto alle 17"]) == ["06:10", "09:50", "14:20", "1h35", "1h40", "1h25"]
    assert live.times_unsupported("Il primo parte alle 18:40 e dura 2 h 10.", ["parto alle 17"]) == ["18:40", "2 h 10"]
    assert live.times_unsupported("Parte alle 16:12, arriva alle 16:47.", ["Siena 16:12 - Parma 16:47 R 1204"]) == []
    assert "web_search" in live.REASON_NONE


def test_a_follow_up_with_no_train_in_it_is_checked_by_the_answer_itself():
    loop = SimpleNamespace(echo_request="guarda che io parto alle 17", _request_text="", _turn_note="", tool_outputs=[],
                           tool_log=[], _config=SimpleNamespace(coding=False), _services=None)
    text = "Se parti alle 17:00, il primo treno diretto parte intorno alle 18:40 e dura circa 2 h 10."
    assert live.invented(loop, text) == ["17:00", "18:40", "2 h 10"]
    loop._previous_answer = "Il treno delle 18:40 dura 2 h 10, ho letto sul sito."
    assert live.invented(loop, text) == []
    assert live.invented(loop, "Sono le 10:05, domani alle 15:20 apre la mostra.") == []

