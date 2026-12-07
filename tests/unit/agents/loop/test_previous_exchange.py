"""An answer to the exchange before (stale_topic.py) and the exchange before itself (harness_show.previous_exchange):
the live cases of chat 00000000, 2026-11-06 15:24 and 15:27 (qwen3.5:9b)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import harness_show
from engine.agents.loop.stale_topic import stale


def test_an_answer_to_the_exchange_before_is_written_again():
    previous = "dimmi un po come va con trieste ? ci hai pensato oggi ?\ncosa vi siete dette"
    answer = "Non sono ancora riuscita a pensare a Trieste oggi, Alex."
    assert stale(answer, "che cosa hai sentito oggi ?", previous, "CarlEgid", ("CarlEgid", "Trieste")) == "Trieste"
    assert stale(answer, "che cosa hai sentito oggi ?", previous, "CarlEgid") == ""        # not a known name: capitals only
    assert stale("Ciao Capo! Io mi sento bene.", "come ti senti ?", "sono Capo", "CarlEgid", ("Capo",)) == ""
    assert stale("Ecco il resto del calcolo di Holtrop.", "Continua", "calcola con Holtrop", "CarlEgid") == ""
    assert stale("Non mi sento solo: Trieste mi tiene compagnia.", "ti senti sola ?", "e trieste?", "CarlEgid",
                 ("Trieste",)) == ""                                                     # sola / solo: one stem


def test_the_exchange_before_holds_a_message_sent_meanwhile():
    messages = [{"role": "user", "content": "[06/11/2026 15:23] dimmi un po come va con trieste ?"},
                {"role": "user", "content": "[Message sent while you were working] cosa vi siete dette"},
                {"role": "assistant", "content": "..."},
                {"role": "user", "content": "che cosa hai sentito oggi ?"}]
    found = harness_show.previous_exchange(SimpleNamespace(_last_request=(messages,)))
    assert "trieste" in found and "cosa vi siete dette" in found and "Message sent" not in found
    assert harness_show.previous_exchange(SimpleNamespace(_last_request=([messages[-1]],))) == ""
