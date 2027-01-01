"""An answer to the exchange before (stale_topic.py) and the exchange before itself (harness_show.previous_exchange):
two cases (qwen3.5:9b)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import harness_show
from engine.agents.loop.stale_topic import stale


def test_an_answer_to_the_exchange_before_is_written_again():
    previous = "dimmi com'è messa trento ? la stampa è partita ieri ?\nquali mappe avete piegato"
    answer = "La stampa per Trento non è ancora partita, Paolo."
    request = "quale libro hai aperto stamattina ?"
    assert stale(answer, request, previous, "CarlEgid", ("CarlEgid", "Trento")) == "Trento"
    assert stale(answer, request, previous, "CarlEgid") == ""                 # not a known name: capitals only
    assert stale("Ciao Carlo! Io mi sento bene.", "come ti senti ?", "sono Carlo", "CarlEgid", ("Carlo",)) == ""
    assert stale("Ecco il resto della tabella di Simpson.", "Continua", "usa la tabella di Simpson", "CarlEgid") == ""
    assert stale("Il museo non è chiuso: Trento lo tiene aperto.", "la sala è chiusa ?", "e trento?", "CarlEgid",
                 ("Trento",)) == ""                                                 # chiusa / chiuso: one stem


def test_the_exchange_before_holds_a_message_sent_meanwhile():
    messages = [{"role": "user", "content": "[03/03/2026 09:30] dimmi com'è messa trento ?"},
                {"role": "user", "content": "[Message sent while you were working] quali mappe avete piegato"},
                {"role": "assistant", "content": "..."},
                {"role": "user", "content": "quale libro hai aperto stamattina ?"}]
    found = harness_show.previous_exchange(SimpleNamespace(_last_request=(messages,)))
    assert "trento" in found and "quali mappe avete piegato" in found and "Message sent" not in found
    assert harness_show.previous_exchange(SimpleNamespace(_last_request=([messages[-1]],))) == ""
