"""A trip spoken of as ahead when it is over (engine/agents/loop/trip_over.py)."""

from types import SimpleNamespace

from engine.agents.loop import trip_over

NOTE = "- Approximate location of the computer: Ferrara, Italy, from what the user said (home from 2026-03-05); IP"
ANSWER = ("Ho riletto la guida e ho preparato una lista per il tuo viaggio. Forse conviene gonfiare le gomme e poi "
          "scegliere la strada per il ritorno?")


def loop_of(request: str, note: str = NOTE) -> SimpleNamespace:
    return SimpleNamespace(_config=SimpleNamespace(coding=False), _turn_note=note,
                           _ctx=SimpleNamespace(delegation=SimpleNamespace(request=request, earlier=[])),
                           _request=request)


def test_a_trip_is_not_ahead_once_the_person_is_home(monkeypatch):
    monkeypatch.setattr("engine.agents.loop.harness_announced.request_of", lambda loop: loop._request)
    sentences, day = trip_over.claims(loop_of("Che libro leggo ?"), ANSWER)
    assert len(sentences) == 2 and day == "2026-03-05"
    assert trip_over.without_claims(ANSWER, sentences[:1]).startswith("Forse")
    assert trip_over.claims(loop_of("quando riparto per Lisbona?"), ANSWER) == ([], "")      # it speaks of travelling
    assert trip_over.claims(loop_of("Che libro leggo ?", note="- Approximate location: Italy"), ANSWER) == ([], "")
