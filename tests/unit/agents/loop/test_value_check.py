"""
engine/agents/loop/value_check.py on the real answers: #9564 (a forecast from titles), #10453 (a true time in 12 hours),
#8337 (an example), #5486 (a total), and the rewrite then the mark, with a scripted model.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import value_check as vc

TITLES = "[1] Oxford Weather Saturday 24 October 2026 | Hourly Forecast\n   https://ukweather24.co.uk/weather/Oxford"
NOTE = "Current date and time: venerdì 23 ottobre 2026, 16:58"


def test_a_forecast_from_titles_is_caught():
    text = ("verso le 20:30-21:30, c'è una probabilità di pioggia moderata al 60-70%, ... precipitazioni moderate "
            "continuative (75%)")
    assert vc.unsupported(text, vc.known_from([TITLES, NOTE])) == ["60-70%", "75%", "20:30", "21:30"]


def test_a_time_read_in_twelve_hours_is_known():
    source = "the last departure from Pisa is at 9:50 PM which arrives into Bologna at 10:17 PM; 27 min Duration; €3"
    known = vc.known_from([source])
    assert vc.unsupported("l'ultima partenza da Pisa è alle 21:50, arriva alle 22:17, in 27 minuti, €3", known) == []
    assert vc.unsupported("l'ultimo parte alle 22:15", known) == ["22:15"]


def test_a_bare_number_is_no_percentage_and_a_rounding_is_no_invention():
    assert vc.unsupported("al 70%", vc.known_from(["70 reviews"])) == ["70%"]
    assert vc.unsupported("circa 3 euro, il 22%", vc.known_from(["3.40", "21.6%"])) == []


def test_examples_totals_links_and_code_are_no_claims():
    known = vc.known_from([""])
    assert vc.unsupported("(es. un picco > 5% di assorbimento = una nota)", known) == []
    assert vc.unsupported("| **TOTALE** | | **~£28.620 - £32.860** |", known) == []
    assert vc.unsupported("[pagina](https://x.it/a?p=50%) e `ratio = 10%`", known) == []
    assert vc.unsupported("24 ore su 24", known) == []


def test_thousands_as_an_italian_answer_writes_them():
    assert vc.unsupported("costa £9.960", vc.known_from(["price 9960 GBP"])) == []


def test_a_duration_in_other_words_is_the_same():
    assert vc.unsupported("1 h 20", vc.known_from(["takes 80 min"])) == []


def _loop(tools, history=()):
    services = SimpleNamespace(conversations=SimpleNamespace(list_messages=lambda _: [{"content": t} for t in history]),
                               settings=SimpleNamespace(agent=SimpleNamespace(verified_results=True)))
    return SimpleNamespace(_config=SimpleNamespace(coding=False, stream_to_user=True), tool_log=tools,
                           tool_outputs=[TITLES] * len(tools), _services=services, _turn_note=NOTE, echo_request="",
                           _request_text="", _previous_answer=None, _ctx=SimpleNamespace(conversation_id="c", language=""))


def test_only_a_chat_turn_that_read_the_web():
    assert vc.values(_loop([("web_search", True)]), "al 70%") == ["70%"]
    assert vc.values(_loop([("read_file", True)]), "al 70%") == []
    coding = _loop([("web_search", True)])
    coding._config.coding = True
    assert vc.values(coding, "al 70%") == []
    off = _loop([("web_search", True)])
    off._services.settings.agent.verified_results = False
    assert vc.values(off, "al 70%") == []


def test_what_the_chat_said_before_is_known():
    assert vc.values(_loop([("web_search", True)], ["ti avevo detto 70%"]), "al 70%") == []


def test_marked_keeps_the_answer():
    loop = _loop([("web_search", True)])
    assert vc.marked(loop, "pioggia al 70%, forse.", ["70%"]) == "pioggia al 70% (not verified), forse."


def test_one_rewrite_then_the_mark(services):
    from tests.unit.agents.loop.test_final_rewrites import _saved
    from tests.unit.agents.loop.test_loop_capability_check import turn
    from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

    async def web_search(arguments, context):
        from engine.tools.framework.base import ToolResult
        return ToolResult(TITLES)

    tool = services.tools.get("web_search")
    tool.run = web_search
    runner, fake = offline_runner(services, [tool])
    call = {"message": {"content": "", "tool_calls": [{"function": {"name": "web_search",
                                                                    "arguments": {"query": "meteo Oxford"}}}]},
            "done": True}
    wrong = {"message": {"content": "Stasera pioggia al 70%."}, "done": True}
    events = turn(services, runner, fake, [call, wrong, wrong], message="che tempo fa stasera?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if "holds them" in str(m.get("content") or "")]
    assert notes and '"70%"' in notes[-1]
    assert _saved(services, events)[-1] == "Stasera pioggia al 70% (non verificato)."
