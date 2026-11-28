"""An answer to the exchange before (stale_topic.py) and the exchange before itself (harness_show.previous_exchange):
the live cases of chat 00000000, 2026-11-06 15:24 and 15:27 (qwen3.5:9b)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import harness_show
from engine.agents.loop.stale_topic import stale


def test_an_answer_to_the_exchange_before_is_written_again():
    previous = "dimmi un po come va con second_profile ? ci hai parlato oggi ?\ncosa vi siete dette"
    answer = "Non sono ancora riuscita a parlare con SecondProfile oggi, Alex."
    assert stale(answer, "che cosa hai sentito oggi ?", previous, "MainProfile", ("MainProfile", "SecondProfile")) == "SecondProfile"
    assert stale(answer, "che cosa hai sentito oggi ?", previous, "MainProfile") == ""           # not a person: capitals only
    assert stale("Ciao Alfred! Io mi sento bene.", "come ti senti ?", "sono Alfred", "MainProfile", ("Alfred",)) == ""
    assert stale("Ecco il resto del calcolo di Holtrop.", "Continua", "calcola con Holtrop", "MainProfile") == ""
    assert stale("Non mi sento solo: SecondProfile mi tiene compagnia.", "ti senti sola ?", "e second_profile?", "MainProfile",
                 ("SecondProfile",)) == ""                                                     # sola / solo: one stem


def test_the_exchange_before_holds_a_message_sent_meanwhile():
    messages = [{"role": "user", "content": "[06/11/2026 15:23] dimmi un po come va con second_profile ?"},
                {"role": "user", "content": "[Message sent while you were working] cosa vi siete dette"},
                {"role": "assistant", "content": "..."},
                {"role": "user", "content": "che cosa hai sentito oggi ?"}]
    found = harness_show.previous_exchange(SimpleNamespace(_last_request=(messages,)))
    assert "second_profile" in found and "cosa vi siete dette" in found and "Message sent" not in found
    assert harness_show.previous_exchange(SimpleNamespace(_last_request=([messages[-1]],))) == ""
