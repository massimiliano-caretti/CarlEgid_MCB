"""
A timetable no tool gave (live_data_check.py; live 2026-10-28, 21:15: an invented table of trains from Pisa to Bologna
and "the first train after 21:00 is around 22:15"): its times of day and durations are claims; the ones a tool read
or the person wrote pass.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import live_data_check as live


def test_a_train_question_is_a_timetable():
    assert live.TIMETABLE.search("arrivo alle 21 sabato a pisa come torno a bologna in treno?")
    assert live.TIMETABLE.search("che volo prendo per Londra?") and not live.TIMETABLE.search("come stai?")


def test_invented_times_and_durations_but_never_the_known_ones():
    table = "07:00  1h15  ogni ora\n10:30  1h20\n13:45  1h10"
    assert live.times_unsupported(table, ["arrivo alle 21"]) == ["07:00", "10:30", "13:45", "1h15", "1h20", "1h10"]
    assert live.times_unsupported("Il primo parte alle 22:15 e dura 1 h 30.", ["arrivo alle 21"]) == ["22:15", "1 h 30"]
    assert live.times_unsupported("Parte alle 21:28, arriva alle 21:55.", ["Pisa 21:28 - Bologna 21:55 R 3051"]) == []
    assert "web_search" in live.REASON_NONE


def test_a_follow_up_with_no_train_in_it_is_checked_by_the_answer_itself():
    loop = SimpleNamespace(echo_request="ma io arrivo alle 21 scusa", _request_text="", _turn_note="", tool_outputs=[],
                           tool_log=[], _config=SimpleNamespace(coding=False), _services=None)
    text = "Se arrivi alle 21:00, il primo treno diretto parte intorno alle 22:15 e dura circa 1 h 30."
    assert live.invented(loop, text) == ["21:00", "22:15", "1 h 30"]
    loop._previous_answer = "Il treno delle 22:15 dura 1 h 30, ho letto sul sito."
    assert live.invented(loop, text) == []
    assert live.invented(loop, "Sono le 13:44, domani alle 17:35 ho una lettura.") == []

