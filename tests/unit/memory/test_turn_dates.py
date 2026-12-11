"""Relative dates by code, the Upcoming line, the junk filter, stated rules, corrected names (audit 2026-10-30/31)."""

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from engine.agents.prompts.prompts import PromptContext, orientation_section
from engine.memory import memory_extractor, upcoming
from engine.memory.correction_learner import detect_correction
from engine.memory.date_words import date_forms, dates_in_text, said_dates
from engine.memory.memory_extractor import junk_reason
from engine.memory.name_corrections import corrected, corrections_in, with_corrected_names
from engine.memory.turn_recall import dated_query, memories_on, recall

FRIDAY = date(2026, 10, 30)
TRIP = {"id": "a", "type": "project", "confirmed": 0, "description": "User's concert plan.",
        "created_at": "2026-10-25", "updated_at": "2026-10-25",
        "content": "User will attend a concert in Modena on October 31, 2026. Why: it is the plan."}


@pytest.mark.parametrize("text,language,expected", [
    ("sai cosa facciamo domani ?", "it", [date(2026, 10, 31)]),
    ("dopodomani parto", "it", [date(2026, 11, 1)]),
    ("dopo domani parto", "it", [date(2026, 11, 1)]),
    ("cosa ho fatto ieri", "it", [date(2026, 10, 29)]),
    ("questo weekend?", "it", [date(2026, 10, 31), date(2026, 11, 1)]),
    ("tra 3 giorni", "it", [date(2026, 11, 2)]),
    ("fra due giorni", "it", [date(2026, 11, 1)]),
    ("venerdì prossimo", "it", [date(2026, 11, 6)]),
    ("lunedi ho lezione", "it", [date(2026, 11, 2)]),
    ("martedì scorso", "it", [date(2026, 10, 27)]),
    ("what's on tomorrow?", "en", [date(2026, 10, 31)]),
    ("in 2 days", "en", [date(2026, 11, 1)]),
    ("last monday", "en", [date(2026, 10, 26)]),
    ("demain matin", "fr", [date(2026, 10, 31)]),
    ("dans une semaine", "fr", [date(2026, 11, 6)]),
    ("Wir fahren morgen", "de", [date(2026, 10, 31)]),
    ("übermorgen", "de", [date(2026, 11, 1)]),
    ("mañana salimos", "es", [date(2026, 10, 31)]),
    ("pasado mañana", "es", [date(2026, 11, 1)]),
    ("este fin de semana", "es", [date(2026, 10, 31), date(2026, 11, 1)]),
])
def test_relative_dates(text, language, expected):
    assert said_dates(text, FRIDAY) == (language, expected)


@pytest.mark.parametrize("text", ["guten Morgen", "por la mañana", "come stai?", "la settimana corta"])
def test_no_date_said(text):
    assert said_dates(text, FRIDAY) == ("", [])


def test_a_written_date_counts_and_the_query_keeps_the_words():
    assert said_dates("cosa ho il 31 ottobre?", FRIDAY)[1] == [date(2026, 10, 31)]
    query = dated_query("sai domani", "it", [date(2026, 10, 31)])
    assert query.startswith("sai domani\n") and "31 ottobre 2026" in query and "October 31 2026" in query
    assert dated_query("ciao", "", []) == "ciao"
    assert "2026-10-31" in date_forms(date(2026, 10, 31))


@pytest.mark.parametrize("text,expected", [
    ("sabato 31 ottobre 2026", date(2026, 10, 31)), ("October 31, 2026", date(2026, 10, 31)),
    ("31 October", date(2026, 10, 31)), ("2026-11-03T10:00", date(2026, 11, 3)), ("03/11/2026", date(2026, 11, 3)),
    ("el 2 de noviembre de 2026", date(2026, 11, 2)), ("am 2. November", date(2026, 11, 2)),
    ("2 gennaio", date(2027, 1, 2)),
])
def test_written_dates(text, expected):
    assert dates_in_text(text, date(2026, 10, 1)) == [expected]


def test_not_dates():
    assert dates_in_text("October 2026, 31 persone, 12/2026, ore 10:30", date(2026, 10, 1)) == []
    assert dates_in_text("31 febbraio 2026", date(2026, 10, 1)) == []


def test_domani_finds_31_ottobre_whatever_the_similarity():
    other = {"id": "b", "type": "user", "content": "Affitto fino al 31 ottobre 2027", "description": "lease",
             "created_at": "2026-10-20", "updated_at": "2026-10-20", "confirmed": 1}
    assert memories_on([TRIP, other], [date(2026, 10, 31)]) == [TRIP]
    seen = []

    class Store:
        async def search(self, query, top_k, min_similarity, user_id=None):
            seen.append(query)
            return [{"id": "g", "content": "un saluto", "description": "x"}]

        def dated_memories(self, user_id):
            return [TRIP]

    async def run(text):
        return await recall(Store(), SimpleNamespace(), text, 6, 0.45, None, today=FRIDAY)

    assert [m["id"] for m in asyncio.run(run("sai cosa facciamo domani ?"))] == ["a", "g"]
    assert "2026-10-31" in seen[0]
    assert [m["id"] for m in asyncio.run(run("come stai ?"))] == ["g"] and seen[1] == "come stai ?"


def test_recall_off_is_the_plain_search():
    seen = []

    class Store:
        async def search(self, query, top_k, min_similarity, user_id=None):
            seen.append(query)
            return []

    settings = SimpleNamespace(dated_recall=False, name_corrections=False)
    assert asyncio.run(recall(Store(), settings, "domani", 6, 0.4, None)) == [] and seen == ["domani"]


def test_upcoming_line():
    items = upcoming.memory_items([TRIP], FRIDAY)
    line = upcoming.upcoming_line([], items, FRIDAY)
    assert line.startswith("- Upcoming (next 7 days): Sat 31 Oct (tomorrow): User will attend a concert")
    assert "(unconfirmed)" in line and "Why" not in line and "the plan" not in line
    assert upcoming.upcoming_line([], [], FRIDAY) == ""
    assert upcoming.memory_items([TRIP], date(2026, 11, 1)) == []           # past
    assert upcoming.memory_items([TRIP], date(2026, 10, 23)) == []          # beyond the week
    assert upcoming.memory_items([{**TRIP, "type": "reference"}], FRIDAY) == []


def test_a_record_of_the_day_it_was_written_is_no_plan():
    meal = {**TRIP, "content": "User ate humus on 2026-10-31", "created_at": "2026-10-31"}
    assert upcoming.memory_items([meal], FRIDAY) == []


def test_one_trip_in_two_languages_is_one_item():
    day = date(2026, 10, 31)
    line = upcoming.upcoming_line([], [(day, "Treno per Pisa, poi Bologna"), (day, "Train to Pisa, then Bologna"),
                                       (day, "Dentista alle 15")], FRIDAY)
    assert "Train" not in line and "Dentista" in line


def test_upcoming_is_bounded_and_the_calendar_comes_first():
    events = [{"title": "dentista", "start_at": "2026-10-31T15:30:00", "location": "Bologna"}]
    many = [{**TRIP, "id": str(n), "content": f"Piano {n} il {1 + n} novembre 2026 " + "x" * 300} for n in range(6)]
    line = upcoming.upcoming_line(upcoming.event_items(events, FRIDAY), upcoming.memory_items(many, FRIDAY), FRIDAY)
    assert line.index("15:30 dentista @ Bologna") < line.index("Piano")
    assert len(line) <= upcoming.MAX_LINE_CHARS and line.count("|") <= upcoming.MAX_ITEMS - 1


def test_upcoming_for_turn_off_or_frozen():
    store = SimpleNamespace(dated_memories=lambda user: [TRIP])
    calendar = SimpleNamespace(list_events=lambda user, first, last: [])
    settings = SimpleNamespace(memory=SimpleNamespace())
    services = SimpleNamespace(settings=settings, long_term_memory=store, calendar=calendar)
    request = SimpleNamespace(use_memory=True, freeze_memory=False, user_id=None)
    now = datetime(2026, 10, 30, 18, 0).astimezone()
    assert "Sat 31 Oct" in upcoming.for_turn(services, request, now)
    assert upcoming.for_turn(services, SimpleNamespace(use_memory=True, freeze_memory=True, user_id=None), now) == ""
    services.settings.memory.upcoming_line = False
    assert upcoming.for_turn(services, request, now) == ""
    services.settings.memory.upcoming_line = True
    services.long_term_memory = None                                        # never breaks the turn
    assert upcoming.for_turn(services, request, now) == ""


def test_upcoming_stays_in_the_dynamic_note():
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace="/tmp", computer_access=False,
                restricted=False, specialists={}, available_models=[], user_instructions="", memory_index="",
                user_display_name="", relevant_memories=[], working_memory="", conversation_summary="",
                profile_directives="", conversation_created_at=None, previous_user_message_at=None)
    plain = orientation_section(PromptContext(**base))
    line = "- Upcoming (next 7 days): Sat 31 Oct: volo"
    assert line not in plain and line in orientation_section(PromptContext(**base, upcoming_line=line))


@pytest.mark.parametrize("item,reason", [
    ({"name": "kebab-case-slug", "content": "Project to compose", "description": "d"}, "placeholder name"),
    ({"name": "alex-kebab-case-slug", "content": "Alex; ...", "description": "d"}, "placeholder name"),
    ({"name": "user", "content": "Alex", "description": "the user's name"}, "placeholder name"),
    ({"name": "viaggio-italia", "content": "the fact", "description": "one line"}, "the prompt's placeholder"),
    ({"name": "viaggio", "content": "Pisa", "description": "dove va"}, "one-word memory"),
    ({"name": "lista", "content": "a-b [user]: x c-d [project]: y", "description": "d"}, "the list of known memories"),
])
def test_junk_refused(item, reason):
    assert junk_reason(item) == reason


@pytest.mark.parametrize("item", [
    {"name": "user-library-card-102938", "content": "102938", "description": "Library card number"},
    {"name": "user-location", "content": "Oxford, UK", "description": "place"},
    {"name": "viaggio", "content": "Volo per Pisa", "description": "il volo"},
])
def test_real_short_facts_stay(item):
    assert junk_reason(item) == ""


def test_junk_never_reaches_the_store():
    saved = []

    class Long:
        database = None

        async def search(self, *args, **kwargs):
            return []

        async def save(self, **kwargs):
            saved.append(kwargs["name"])
            return kwargs

    class Client:
        async def chat(self, *args, **kwargs):
            return {"content": '{"memories": [{"name": "kebab-case-slug", "type": "project", "description": "d", '
                               '"content": "x y"}, {"name": "volo-pisa", "type": "project", "description": "d", '
                               '"content": "Volo per Pisa"}]}'}

    extractor = memory_extractor.MemoryExtractor(Client(), "m", Long())
    result = asyncio.run(extractor.consolidate("c", "il 31 ottobre prendo il volo per Pisa", "bene"))
    assert saved == ["volo-pisa"] and len(result) == 1


@pytest.mark.parametrize("text", [
    "bene allora la prossima volta fagli i miei saluti e digli che un giorno ci conosceremo , sono contento",
    "next time say hi to her from me", "la prossima volta salutami tua sorella",
])
def test_a_greeting_is_no_correction(text):
    assert detect_correction(text) is None


def test_a_rule_about_greetings_stays():
    assert detect_correction("la prossima volta non mettere i saluti in fondo alla mail").strong


@pytest.mark.parametrize("text,sentence", [
    ("perchè dici questo sai che giorno è oggi ? dovresti sempre controllare giorno e orario prima di dire queste cose",
     "dovresti sempre controllare giorno e orario prima di dire queste cose"),
    ("you should always check the date first", "you should always check the date first"),
    ("Du solltest immer die Uhrzeit prüfen", "Du solltest immer die Uhrzeit prüfen"),
])
def test_a_stated_rule_is_a_proposal(text, sentence):
    signal = detect_correction(text)
    assert signal.kind == "implicit" and signal.sentence == sentence and not signal.strong


@pytest.mark.parametrize("text", ["dovresti sempre controllare?", "sei sempre gentile", "come sempre, grazie"])
def test_not_a_stated_rule(text):
    assert detect_correction(text) is None


def test_from_now_on_stays_explicit():
    assert detect_correction("d'ora in poi controlla la data").strong


def test_a_confirmed_correction_wins():
    colleague = {"confirmed": 1, "content": "La collega si chiama Luisa (non Lüisa); lavora da casa."}
    trip = {"content": "ritorno a Vignola con la collega Lüisa", "description": "viaggio"}
    names = corrections_in([colleague, trip])
    assert names == {"Lüisa": "Luisa"}
    assert with_corrected_names([trip], names)[0]["content"].endswith("collega Luisa")
    assert trip["content"].endswith("Lüisa")                              # the stored memory is left alone
    assert corrected(colleague["content"], names) == colleague["content"]   # the correction itself reads as written


@pytest.mark.parametrize("memory", [
    {"confirmed": 0, "content": "Luisa (non Lüisa)"},                   # not confirmed
    {"confirmed": 1, "content": "climatizzatore portatile (non un computer)"},
    {"confirmed": 1, "content": "parla con Marta (non Maria)"},             # another name
    {"confirmed": 1, "content": "Claudio (non Claudia)"},                   # another ending
])
def test_not_a_name_correction(memory):
    assert corrections_in([memory]) == {}
