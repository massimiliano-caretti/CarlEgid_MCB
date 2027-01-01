"""The limits of a chat turn: delegation loop, delegated searches, uncertain city, the user's tiredness told as today's,
the place the user said."""

import time
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from engine.agents.delegation import brief
from engine.agents.delegation.helpers import repeat_refusal
from engine.agents.delegation.outcome import SpecialistOutcome
from engine.agents.delegation.turn import DelegationTurn
from engine.agents.loop import chat_budget, final_rewrites, owner_state_check, search_guard, uncertain_place
from engine.core.awareness.location_awareness import LocationReport
from engine.memory import state_memories, where_now

REQUEST = "quali sono gli orari dei treni regionali da parma per trento dalle 14 in avanti"
LOCATE = ("Estimated position: France (country reliable; city UNCERTAIN: the IP sources indicate different places, "
          "e.g. Paris, Lyon)\nMost likely city: Paris (not confirmed)\nApproximate coordinates: 48.857, 2.352")
TIRED = {"name": "user-tiredness-2026-11-14", "type": "user", "updated_at": "2026-11-14T08:00:00+00:00",
         "description": "The user is tired: long evenings spent painting shelves.",
         "content": "The user finishes late; the shelves still need a second coat."}
PLAN = {"name": "user-bookbinding-course", "type": "project", "updated_at": "2026-11-05T09:00:00+00:00",
        "created_at": "2026-11-05T09:00:00+00:00", "description": "Il corso di legatoria del 13 novembre 2026.",
        "content": "Ultima lezione di legatoria a Ferrara venerdì 13 novembre 2026; in serata ritorno a casa a "
                   "Siena in autobus. Why: le date del corso sono fissate."}
BICYCLE = {"name": "user-bicycle", "type": "user", "created_at": "2026-11-05T09:10:00+00:00",
           "description": "La bicicletta", "content": "La riporta a casa a Siena dopo ogni giro in Italia."}


class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text, **_):
        self.events.append((kind, text))


def loop_of(turn=None, *, stream=True, coding=False, seconds=300, max_steps=5, steps=0, limit=3, outputs=(), note="",
            request=REQUEST, language="it"):
    agent = SimpleNamespace(chat_turn_seconds=seconds, chat_search_limit=limit)
    return SimpleNamespace(
        _ctx=SimpleNamespace(delegation=turn, language=language), echo_request=request if stream else "",
        _trace=Trace(),
        _config=SimpleNamespace(stream_to_user=stream, coding=coding, max_steps=max_steps), steps=steps, _tools={},
        _hidden_tools={}, _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)), tool_outputs=list(outputs),
        _turn_note=note)


def incomplete(agent="travel", status="step_limit", accepted=False):
    return {"agent": agent, "status": status, "accepted": accepted}


def context_of(turn, depth=0):
    return SimpleNamespace(delegation=turn, delegation_depth=depth)


# -- 1. delegation loop ------------------------------------------------------------------------------------------------

def test_a_delegation_that_came_back_incomplete_is_not_repeated_and_the_answer_is_due():
    turn = DelegationTurn(request_text=REQUEST, chat_turn=True)
    turn.record(incomplete())
    refusal = repeat_refusal(context_of(turn), "travel")
    assert "not asked again" in refusal and turn.must_answer
    main = loop_of(turn)
    assert chat_budget.must_close(main) and main._trace.events[0][0] == "chat_turn_closed"
    assert not chat_budget.must_close(loop_of(turn, stream=False))      # a parallel run of the same call may finish


def test_not_accepted_counts_a_clean_or_failed_run_and_another_agent_do_not(monkeypatch):
    monkeypatch.setattr("engine.agents.specialists.specialist_runner.near_agent", lambda name, context: None)
    turn = DelegationTurn(chat_turn=True)
    turn.record(incomplete("documents", "finished", True))
    turn.record(incomplete("email", "error", False))
    assert repeat_refusal(context_of(turn), "documents") == "" and repeat_refusal(context_of(turn), "email") == ""
    turn.record(incomplete("documents", "finished", False))
    assert repeat_refusal(context_of(turn), "travel") == "" and repeat_refusal(context_of(turn), "documents")
    coding = DelegationTurn()
    coding.record(incomplete())
    assert repeat_refusal(context_of(coding), "travel") == ""             # a coding turn: as before


def test_the_time_budget_closes_main_and_delegated_runs_but_never_coding_or_deep_effort():
    turn = DelegationTurn(chat_turn=True, started=time.monotonic() - 301)
    assert chat_budget.must_close(loop_of(turn)) and chat_budget.must_close(loop_of(turn, stream=False))
    assert not chat_budget.must_close(loop_of(turn, stream=False, coding=True))
    assert not chat_budget.must_close(loop_of(turn, seconds=0))
    assert not chat_budget.must_close(loop_of(DelegationTurn(chat_turn=True)))
    assert not chat_budget.must_close(loop_of(DelegationTurn(started=0.0)))
    assert not chat_budget.must_close(loop_of(DelegationTurn(chat_turn=True, effort="deep", started=0.0)))


def test_the_retry_of_a_chat_run_stays_in_its_budget():
    turn = DelegationTurn(chat_turn=True)
    assert chat_budget.retry_steps(loop_of(turn, stream=False, max_steps=16, steps=16)) == 0
    assert chat_budget.retry_steps(loop_of(turn, stream=False, max_steps=16, steps=10)) == 6
    assert chat_budget.retry_steps(loop_of(DelegationTurn(), stream=False)) is None
    assert chat_budget.retry_steps(loop_of(turn, stream=False, coding=True)) is None


def test_the_header_says_answer_now():
    outcome = SpecialistOutcome("travel", status="step_limit", steps=16, max_steps=16, last_call=True, accepted=False)
    assert "do not ask this agent again" in outcome.header() and "narrower task" not in outcome.header()
    assert "narrower task" in SpecialistOutcome("travel", status="step_limit").header()


# -- 2. search guard of delegated runs ---------------------------------------------------------------------------------

def call_of(query, call_id="1"):
    return {"id": call_id, "name": "web_search", "arguments": {"query": query}}


def search(loop, query, call_id="1"):
    return search_guard.intercept(loop, call_of(query, call_id))


def test_the_route_of_the_request_stops_at_dalle():
    assert search_guard.route_endpoints(REQUEST) == ["parma", "trento"]


def test_a_delegated_run_keeps_the_route_and_shares_the_count_with_the_turn():
    turn = DelegationTurn(request_text=REQUEST, chat_turn=True)
    main, agent = loop_of(turn), loop_of(turn, stream=False)
    call = call_of("Parma to Ferrara train times")
    assert search_guard.intercept(agent, call) is None and "trento" in call["arguments"]["query"]
    search_guard.after_call(agent, call, SimpleNamespace(ok=True, output="found"))
    repeated = search(agent, "Parma to Ferrara train times trento", "2")
    assert repeated.output.startswith("found") and "repeats an earlier one" in repeated.output
    assert search(main, "parma trento fares", "3") is None
    refused = search(agent, "trento regional direct parma central timetable", "4")
    assert "no more web searches" in refused.output
    assert main._search_state is agent._search_state


def test_a_run_outside_a_chat_turn_is_not_guarded():
    assert search(loop_of(DelegationTurn(), stream=False), "anything") is None
    assert search(loop_of(DelegationTurn(chat_turn=True), stream=False, coding=True), "anything") is None


def test_the_brief_carries_the_request_verbatim():
    turn = DelegationTurn(request_text=REQUEST)
    settings = SimpleNamespace(agent=SimpleNamespace(delegation_brief=True))
    text = brief.build_brief("Find trains from Parma to Ferrara", turn, settings, 16000)
    assert REQUEST in text


# -- 3. uncertain facts ------------------------------------------------------------------------------------------------

ANSWER = "Buongiorno Paolo! Tutto in ordine. Mi trovo a Parigi, Francia. Da quale scheda cominciamo?"


def test_an_uncertain_city_gets_a_rewrite_then_the_country():
    loop = loop_of(DelegationTurn(), outputs=[LOCATE], request="in quale città ci troviamo ?")
    hits = uncertain_place.stated(loop, ANSWER)
    assert "Paris" in uncertain_place.note(hits) and "France" in uncertain_place.note(hits)
    fixed = uncertain_place.without_cities(loop, ANSWER, hits)
    assert "Mi trovo in Francia." in fixed and "Parigi" not in fixed and fixed.startswith("Buongiorno Paolo!")


def test_the_space_orientation_note_counts_too():
    note = "## Space orientation\n- Approximate location of the computer: France (country reliable; city UNCERTAIN: " \
           "the IP sources indicate different places, e.g. Paris, Lyon) (for more details use locate_me)"
    loop = loop_of(DelegationTurn(), note=note, request="dove siamo?")
    assert [hit.city for hit in uncertain_place.stated(loop, "Siamo a Lyon.")] == ["Lyon"]


@pytest.mark.parametrize("text, request_", [("Forse siamo a Parigi, non ne ho la prova.", "dove siamo?"),
                                            ("Siamo in Francia.", "dove siamo?"),
                                            ("Sei a Parigi.", "sono a Parigi per una mostra")])
def test_a_guess_the_country_or_the_persons_own_word_pass(text, request_):
    assert uncertain_place.stated(loop_of(DelegationTurn(), outputs=[LOCATE], request=request_), text) == []


def test_no_mark_and_coding_pass():
    assert uncertain_place.stated(loop_of(DelegationTurn(), request="x"), "Sono a Parigi.") == []
    assert uncertain_place.stated(loop_of(coding=True, outputs=[LOCATE], request="x"), "Sono a Parigi.") == []


# -- the gates inside the review of the loop

async def reviewed(loop, content):
    turn = SimpleNamespace(content=content, done_reason="stop")
    return await final_rewrites.review(loop, turn, "m1"), turn


def full_loop(**kwargs):
    async def emit(event):
        return None

    loop = loop_of(DelegationTurn(), **kwargs)
    loop._ctx.emit = emit
    loop._config.model = SimpleNamespace(name="m")
    loop.notes = []
    loop.add_note = loop.notes.append
    loop._nudge_used = loop._capability_noted = loop._numbers_noted = True
    loop._live_noted = loop._values_noted = loop._acronym_noted = loop._source_noted = loop._language_noted = True
    loop._delivery_noted = loop._gate_noted = True
    loop._agent_setting = lambda name, default: default
    return loop


@pytest.mark.asyncio
async def test_review_asks_once_then_the_code_changes_the_answer():
    loop = full_loop(outputs=[LOCATE], request="in quale città ci troviamo ?")
    (retry, _), _ = await reviewed(loop, "Mi trovo a Parigi, Francia.")
    assert retry and "Paris" in loop.notes[0]
    (retry, _), turn = await reviewed(loop, "Mi trovo a Parigi, Francia.")
    assert not retry and turn.content == "Mi trovo in Francia."


@pytest.mark.asyncio
async def test_review_removes_the_users_tiredness_at_the_second_answer():
    loop = full_loop(request="ciao, come stai oggi, ti senti riposata?")
    (retry, _), _ = await reviewed(loop, CLAIM)
    assert retry and "Stale memory" in loop.notes[0]
    (retry, _), turn = await reviewed(loop, CLAIM)
    assert not retry and "stanco" not in turn.content


# -- 4. its state and the user's ---------------------------------------------------------------------------------------

def test_the_users_tiredness_is_not_recalled_when_the_assistant_is_asked():
    other = {"name": "user-colleague", "type": "user", "description": "colleague", "content": "Anna"}
    assert state_memories.for_turn([TIRED, other], "ciao, come stai oggi, ti senti riposata?") == [other]
    assert state_memories.for_turn([TIRED, other], "carlegid come va oggi ?") == [other]
    assert state_memories.for_turn([TIRED, other], "mi sono svegliato tardi, che faccio per primo?") == [TIRED, other]
    assert state_memories.for_turn([TIRED], "quanto costa il biglietto del museo?") == [TIRED]


def test_an_old_state_says_so_in_its_label():
    from engine.agents.prompts.prompts import memory_label

    assert "not of today" in memory_label(TIRED, date(2026, 11, 28))
    assert "not of today" not in memory_label(TIRED, date(2026, 11, 16))
    assert "not of today" not in memory_label(PLAN, date(2026, 11, 28))


CLAIM = "Buongiorno Paolo! Tutto in ordine. Sei stanco per gli scaffali da verniciare, lo so. Da dove partiamo?"


def test_a_claim_on_the_users_tiredness_gets_a_rewrite_then_goes():
    loop = loop_of(DelegationTurn(), request="ciao, come stai oggi, ti senti riposata?")
    sentences = owner_state_check.claims(loop, CLAIM)
    assert sentences == ["Sei stanco per gli scaffali da verniciare, lo so."]
    assert owner_state_check.without_claims(CLAIM, sentences) == "Buongiorno Paolo! Tutto in ordine. Da dove partiamo?"


@pytest.mark.parametrize("text, request_, earlier", [
    ("Hai riposato un po'?", "ciao", []),
    ("Se sei stanco, lascia i pennelli a domani.", "ciao", []),
    ("Hai riposato poco, peccato.", "sono stanco", []),
    ("Hai riposato poco, peccato.", "ciao", ["ho sonno da stamattina"])])
def test_a_question_a_condition_or_the_persons_words_pass(text, request_, earlier):
    assert owner_state_check.claims(loop_of(DelegationTurn(earlier=earlier), request=request_), text) == []


# -- 5. where the user is ----------------------------------------------------------------------------------------------

def report(country="Italy"):
    return LocationReport(city="Trento", country=country, sources=["ipwho.is: Trento", "ipinfo.io: Parma"])


def test_the_plan_passed_and_the_country_agrees():
    assert where_now.told_place([PLAN, BICYCLE], date(2026, 11, 14), "Italy") == ("Siena", date(2026, 11, 13))
    line = where_now.summary(report(), "Siena", date(2026, 11, 13))
    assert line.startswith("Siena, Italy, from what the user said") and "city UNCERTAIN" in line


def test_not_before_the_date_not_long_after_and_not_in_another_country():
    assert where_now.told_place([PLAN, BICYCLE], date(2026, 11, 12), "Italy") is None
    assert where_now.told_place([PLAN, BICYCLE], date(2026, 12, 28), "Italy") is None
    assert where_now.told_place([PLAN, BICYCLE], date(2026, 11, 14), "United Kingdom") is None
    assert where_now.told_place([PLAN], date(2026, 11, 14), "Italy") is None     # no word of Siena in Italy


def test_for_turn():
    services = SimpleNamespace(long_term_memory=SimpleNamespace(dated_memories=lambda user: [PLAN, BICYCLE]))
    request = SimpleNamespace(use_memory=True, freeze_memory=False, user_id=None)
    now = datetime(2026, 11, 14, 10, 0)
    assert where_now.for_turn(services, request, report(), now).startswith("Siena, Italy")
    request.freeze_memory = True
    assert where_now.for_turn(services, request, report(), now) == ""


def test_the_steps_stop_at_the_boundary_never_before_the_first():
    from engine.agents.loop.agent_loop import AgentLoop

    turn = DelegationTurn(chat_turn=True, started=0.0)
    loop = loop_of(turn)
    loop.refunded_steps = 0
    assert list(AgentLoop._step_numbers(loop)) == [0]
    assert list(AgentLoop._step_numbers(_with_refund(2))) == [0, 1]


def _with_refund(steps):
    loop = loop_of(DelegationTurn(chat_turn=True), max_steps=steps)
    loop.refunded_steps = 0
    return loop
