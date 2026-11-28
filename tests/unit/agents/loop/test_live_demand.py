"""
Live data with no tool run (live_data_check.demand, final_rewrites._live_demand; chat 00000000, #10443 and #10445): the
harness asks once for the call, and an answer that still invents is replaced by the error, never asked again.
"""

from __future__ import annotations

from tests.unit.agents.loop.test_final_rewrites import _saved
from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

TRAINS = {"message": {"content": "Parte alle 07:00, dura 1h15; poi alle 10:30, dura 1h20."}, "done": True}
AGAIN = {"message": {"content": "Il primo treno parte alle 22:15 e dura 1 h 30."}, "done": True}
HONEST = {"message": {"content": "Non ho gli orari di stasera."}, "done": True}
ASK = "mi fai una tabella dei treni da pisa a bologna?"


def _notes(fake):
    return [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]


def test_an_invented_timetable_asks_for_the_call_once(services):
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    events = turn(services, runner, fake, [TRAINS, HONEST], message=ASK)
    assert any("Call web_search now" in note and "07:00" in note for note in _notes(fake))
    assert _saved(services, events) == ["Non ho gli orari di stasera."]


def test_asked_and_ignored_the_values_never_reach_the_person(services):
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    events = turn(services, runner, fake, [TRAINS, AGAIN], message=ASK)
    saved = _saved(services, events)
    assert len(fake.calls) == 2 and len(saved) == 1 and "22:15" not in saved[0] and "07:00" not in saved[0]


def test_no_search_offered_the_old_note_stands(services):
    runner, fake = offline_runner(services, [services.tools.get("hardware_sensors")])
    turn(services, runner, fake, [TRAINS, HONEST], message=ASK)
    assert not any("Call web_search now" in note for note in _notes(fake))
