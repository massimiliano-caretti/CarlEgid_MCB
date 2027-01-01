"""The live-data check never takes the turn note's date or time for a measurement (live_data_check.CLOCK)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import live_data_check


def test_a_value_near_the_date_or_the_hour_is_still_invented_while_the_notes_own_readings_count():
    loop = SimpleNamespace(echo_request="", _request_text="com'è il tempo oggi?", tool_outputs=[],
                           _turn_note="Oggi è domenica 26 ottobre 2026, ore 11:05 (2026-10-26). CPU 91 °C.")
    answer = "Ecco: 10 °C alle 10:30 e 12 °C a mezzogiorno, vento 6 m/s."
    assert live_data_check.unsupported(answer, live_data_check._known(loop)) == ["10 °C", "12 °C", "6 m/s"]
    assert live_data_check.unsupported("La CPU è a 91 °C e fuori 10 °C.", live_data_check._known(loop)) == ["10 °C"]
