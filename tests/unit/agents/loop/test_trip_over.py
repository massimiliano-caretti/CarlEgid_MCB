"""The trip spoken of as ahead when he is home (engine/agents/loop/trip_over.py), live 2026-11-02 on Telegram."""

from types import SimpleNamespace

from engine.agents.loop import trip_over

NOTE = "- Approximate location of the computer: Vignola, Italy, from what the user said (home from 2026-10-31); IP"
ANSWER = ("Ho dormito male, ma ho continuato a pensare al tuo viaggio. Forse è meglio che ora riposi e domani parliamo "
          "del piano per il ritorno?")


def loop_of(request: str, note: str = NOTE) -> SimpleNamespace:
    return SimpleNamespace(_config=SimpleNamespace(coding=False), _turn_note=note,
                           _ctx=SimpleNamespace(delegation=SimpleNamespace(request=request, earlier=[])),
                           _request=request)


def test_his_trip_is_not_ahead_when_he_is_home(monkeypatch):
    monkeypatch.setattr("engine.agents.loop.harness_announced.request_of", lambda loop: loop._request)
    sentences, day = trip_over.claims(loop_of("Come stai ?"), ANSWER)
    assert len(sentences) == 2 and day == "2026-10-31"
    assert trip_over.without_claims(ANSWER, sentences[:1]).startswith("Forse")
    assert trip_over.claims(loop_of("quando riparto per Londra?"), ANSWER) == ([], "")      # he speaks of travelling
    assert trip_over.claims(loop_of("Come stai ?", note="- Approximate location: Italy"), ANSWER) == ([], "")
