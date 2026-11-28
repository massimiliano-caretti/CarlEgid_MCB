"""
engine/agents/loop/date_check.py: the owner's real slips of October 2026, what must never be touched, and the
one-rewrite-then-swap path through the loop with a scripted model.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.agents.loop import date_check, live_data_check
from engine.core.awareness.calendar_names import WEEKDAYS, calendar_line
from engine.core.awareness.time_awareness import local_now, temporal_context
from tests.unit.agents.loop.test_final_rewrites import _prefix_extensions, _saved
from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner

THU_29 = datetime(2026, 10, 29, 10, 0)
FRI_30 = datetime(2026, 10, 30, 18, 0)
SAT_31 = datetime(2026, 10, 31, 10, 0)


@pytest.mark.parametrize("text, now, fact, fixed", [
    ("La data è venerdì 29.", THU_29, "29 October 2026 is a Thursday", "La data è giovedì 29."),
    ("Domani (sabato) parti.", SAT_31, "Tomorrow is Sunday 1 November 2026", "Domani (domenica) parti."),
    ("Departure: Sunday 31 October", FRI_30, "31 October 2026 is a Saturday", "Departure: Saturday 31 October"),
    ("tomorrow (Sunday, October 31)", FRI_30, "Tomorrow is Saturday 31 October 2026",
     "tomorrow (Saturday, October 31)"),
    ("**Venerdì 10 ottobre 2026**", datetime(2026, 10, 9, 13), "10 October 2026 is a Saturday",
     "**Sabato 10 ottobre 2026**"),
    ("Il 31 ottobre è una domenica.", FRI_30, "31 October 2026 is a Saturday", "Il 31 ottobre è un sabato."),
    ("Domani sera (sabato) piove.", SAT_31, "Tomorrow is Sunday 1 November 2026", "Domani sera (domenica) piove."),
    ("dom 31 ott", FRI_30, "31 October 2026 is a Saturday", "sab 31 ott"),
    ("Sun, Oct 31", FRI_30, "31 October 2026 is a Saturday", "Sat, Oct 31"),
    ("Dimanche 31 octobre", FRI_30, "31 October 2026 is a Saturday", "Samedi 31 octobre"),
    ("Sonntag, 31. Oktober", FRI_30, "31 October 2026 is a Saturday", "Samstag, 31. Oktober"),
    ("So., 31.10.", FRI_30, "31 October 2026 is a Saturday", "Sa., 31.10."),
    ("domingo 31 de octubre", FRI_30, "31 October 2026 is a Saturday", "sábado 31 de octubre"),
    ("hoy es lunes", SAT_31, "Today is Saturday 31 October 2026", "hoy es sábado"),
    ("Sunday 10/31/2026", FRI_30, "31 October 2026 is a Saturday", "Saturday 10/31/2026"),
    ("2026-10-31 is a Sunday", FRI_30, "31 October 2026 is a Saturday", "2026-10-31 is a Saturday"),
])
def test_the_real_slips_and_their_languages(text, now, fact, fixed):
    hits = date_check.check(text, now)
    assert [hit.fact for hit in hits] == [fact]
    assert date_check.corrected(text, hits) == fixed
    assert fact in date_check.note(hits)


def test_an_afternoon_at_night_is_asked_again_and_no_word_is_swapped():
    text = "E tu? Come è andato il tuo pomeriggio?"
    hits = date_check.check(text, datetime(2026, 10, 27, 3, 42))
    assert "03:42" in hits[0].fact and date_check.corrected(text, hits) == text
    assert date_check.check(text, datetime(2026, 10, 27, 19, 0)) == []


@pytest.mark.parametrize("text, now", [
    ("giovedì 29 ottobre, sabato 31 ottobre", THU_29),
    ("Oggi, sabato 31 ottobre, e domani domenica 1 novembre.", SAT_31),
    ("lunedì 3", SAT_31),                                  # 3 August is a Monday: ambiguous, left alone
    ("lunedì 3 marzo 2025", SAT_31),
    ("Giovedì 24 ottobre 1929 crollò Wall Street.", SAT_31),
    ("Nel 1943, sabato 31 luglio, arrivarono.", SAT_31),
    ("mar 3", SAT_31),                                     # March?
    ("Ci vediamo lunedì 3 volte.", SAT_31),
    ("Martedì 9:30 in ufficio; sabato 9.30 no", datetime(2026, 11, 2, 9, 0)),
    ("Sunday 12pm", datetime(2026, 10, 12, 9, 0)),
    ("## Saturday\n15°C", datetime(2026, 10, 6, 9, 0)),
    ("Thursday, 1 October 2026 - Friday, 2 October 2026", datetime(2026, 10, 12, 9, 0)),
    ("31 ottobre, domenica 1 novembre", SAT_31),
    ("dopodomani (lunedì)", SAT_31),
    ("the day after tomorrow (Monday)", SAT_31),
    ("pasado mañana lunes", SAT_31),
    ("Hier Montag", SAT_31),                               # German "here": the words of two languages
    ("Bonjour, guten Morgen Montag", SAT_31),
    ("```\nSunday 31 October\n```", SAT_31),
    ("il codice `domenica 31 ottobre`", SAT_31),
    ('hai scritto "domenica 31 ottobre"', SAT_31),
    ("> domenica 31 ottobre", SAT_31),
    ("[link](http://x.it/domenica-31-ottobre) https://x.it/domenica 31 ottobre", SAT_31),
    ("Viaggio:\n- Sabato 31 ottobre: volo\n- Lavoro da gennaio 2027", datetime(2026, 10, 25, 12, 0)),
])
def test_what_must_be_left_alone(text, now):
    assert date_check.check(text, now) == []


def test_a_bare_day_takes_the_month_of_its_paragraph():
    assert not date_check.check("A marzo: martedì 3", SAT_31.replace(year=2025))          # 3 March 2026, a Tuesday
    assert [h.fact for h in date_check.check("A novembre: lunedì 3", SAT_31)] == ["3 November 2026 is a Tuesday"]


def test_a_date_from_the_web_is_its_source_but_her_own_file_is_not():
    hit_text = "Oggi sabato 17 ottobre si gioca"
    now = datetime(2026, 10, 25, 17, 0)
    assert date_check.reviewed(hit_text, now, ["campionato, oggi sabato 17 ottobre alle 15"]) == []
    assert date_check.reviewed(hit_text, now, ["altro"])
    web = SimpleNamespace(annotations=SimpleNamespace(open_world_hint=True))
    tools = {"fetch_webpage": web, "read_file": SimpleNamespace(annotations=None)}
    loop = SimpleNamespace(_services=SimpleNamespace(tools=tools), tool_log=[("fetch_webpage", True), ("read_file", True)],
                           tool_outputs=["dal web", "dal file"])
    assert date_check._sources(loop) == ["dal web"]


def test_the_turn_is_judged_on_the_date_of_its_note():
    note = "## Time orientation\n- Now: Saturday 31 October 2026, 23:59 (night) — time zone GMT\n"
    moment = date_check.turn_moment(SimpleNamespace(_turn_note=note))
    assert (moment.year, moment.month, moment.day, moment.hour) == (2026, 10, 31, 23)


def test_the_calendar_line_is_in_the_chat_language_and_crosses_the_month():
    line = calendar_line(SAT_31, "it")
    assert "yesterday venerdì 30 ottobre; today sabato 31 ottobre; tomorrow domenica 1 novembre" in line
    assert line.endswith("then lunedì 2, martedì 3, mercoledì 4, giovedì 5, venerdì 6, sabato 7 novembre")
    assert "lundi 2" in calendar_line(SAT_31, "fr-FR") and "Monday 2" in calendar_line(SAT_31, "xx")
    assert "domenica 4 ottobre, lunedì 5 ottobre" not in calendar_line(datetime(2026, 9, 27, 9), "it")
    assert "mercoledì 30 settembre, giovedì 1, " in calendar_line(datetime(2026, 9, 27, 9), "it")
    assert "- Calendar" in temporal_context(None, None, "de")


def test_the_calendar_days_are_no_measurement():
    loop = SimpleNamespace(echo_request="", _request_text="", tool_outputs=[], _turn_note=calendar_line(SAT_31, "it"))
    assert live_data_check.unsupported("Fuori 5 °C e 6 m/s.", live_data_check._known(loop)) == ["5 °C", "6 m/s"]


def _wrong_tomorrow() -> tuple[str, str]:
    now = local_now()
    tomorrow = (now + timedelta(days=1)).weekday()
    return WEEKDAYS["it"][now.weekday()], WEEKDAYS["it"][tomorrow]


def _run(services, answers):
    services.settings.agent.answer_date_check = True
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    scripted = [{"message": {"content": text}, "done": True} for text in answers]
    return turn(services, runner, fake, scripted, message="che giorno è domani?"), fake


def test_one_rewrite_with_the_facts_replaces_the_answer(services):
    wrong, right = _wrong_tomorrow()
    events, fake = _run(services, [f"Domani ({wrong}) parti.", f"Domani ({right}) parti."])
    assert _saved(services, events) == [f"Domani ({right}) parti."]
    notes = [str(m.get("content")) for m in fake.calls[-1] if "date error" in str(m.get("content") or "")]
    assert notes and "Tomorrow is " in notes[-1]
    assert any(e.get("type") == "message_withdrawn" for e in events) and _prefix_extensions(fake)


def test_wrong_again_is_corrected_by_code(services):
    wrong, right = _wrong_tomorrow()
    events, fake = _run(services, [f"Domani ({wrong}) parti.", f"Sì: domani ({wrong}) si parte."])
    assert _saved(services, events) == [f"Sì: domani ({right}) si parte."] and len(fake.calls) == 2


def test_an_empty_rewrite_saves_the_first_answer_corrected(services):
    wrong, right = _wrong_tomorrow()
    events, _ = _run(services, [f"Domani ({wrong}) parti.", ""])
    assert _saved(services, events) == [f"Domani ({right}) parti."]


def test_off_nothing_changes(services):
    services.settings.agent.answer_date_check = False
    wrong, _ = _wrong_tomorrow()
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    events = turn(services, runner, fake, [{"message": {"content": f"Domani ({wrong}) parti."}, "done": True}])
    assert _saved(services, events) == [f"Domani ({wrong}) parti."] and len(fake.calls) == 1


def _written_loop(coding=False):
    settings = SimpleNamespace(agent=SimpleNamespace(answer_date_check=True))
    return SimpleNamespace(_config=SimpleNamespace(coding=coding), _ctx=SimpleNamespace(delegation_depth=0),
                           _services=SimpleNamespace(settings=settings, tools={}),
                           _turn_note="- Now: Friday 30 October 2026, 10:00 (morning)", tool_log=[], tool_outputs=[],
                           _trace=SimpleNamespace(event=lambda *a, **k: None))


@pytest.mark.parametrize("name, path, coding, kept", [
    ("write_file", "a.md", False, False), ("update_working_memory", None, False, False),
    ("write_file", "a.py", False, True), ("write_file", "a.md", True, True), ("read_file", "a.md", False, True),
])
def test_a_written_text_is_corrected_only_in_a_chat_and_never_code(name, path, coding, kept):
    original = "Departure Sunday 31 October 2026"
    call = {"name": name, "arguments": {"content": original, **({"path": path} if path else {})}}
    date_check.fix_written(_written_loop(coding), call)
    assert call["arguments"]["content"] == (original if kept else "Departure Saturday 31 October 2026")
