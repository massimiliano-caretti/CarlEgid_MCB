"""Live chats (October and November 2026): delegation loop, delegated searches, uncertain city, the user's sleep told as
the assistant's, the place the user said; invented data of the same shape."""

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

REQUEST = "vorrei sapere gli orari dei treni che partono da oxford per heathrow dalle 12 in poi"
LOCATE = ("Estimated position: Italy (country reliable; city UNCERTAIN: the IP sources indicate different places, "
          "e.g. Rome, Livorno)\nMost likely city: Rome (not confirmed)\nApproximate coordinates: 41.893, 12.483")
SLEEP = {"name": "user-sleep-pattern-2026-10-18", "type": "user", "updated_at": "2026-10-18T05:18:06+00:00",
         "description": "User's recent sleep duration: short nights because of a noisy street.",
         "content": "User slept less than usual; the street works start early."}
PLAN = {"name": "user-travel-plan-oct-17-updated-project", "type": "project", "updated_at": "2026-10-11T17:44:49+00:00",
        "created_at": "2026-10-11T17:44:49+00:00", "description": "Itinerario del viaggio del 17 ottobre 2026.",
        "content": "Volo da London Heathrow a Pisa sabato 17 ottobre 2026; treno Pisa → Bologna; ritorno a casa a "
                   "Vignola con un amico. Why: Questo è il piano principale."}
FRIEND = {"name": "user-friend", "type": "user", "created_at": "2026-10-11T13:45:41+00:00", "description": "L'amico",
          "content": "Lo andrà a prendere per accompagnarlo a casa a Vignola al rientro in Italia."}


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

def test_a_delegation_that_came_back_incomplete_is_not_repeated_and_she_must_answer():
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
    assert search_guard.route_endpoints(REQUEST) == ["oxford", "heathrow"]


def test_a_delegated_run_keeps_the_route_and_shares_the_count_with_the_turn():
    turn = DelegationTurn(request_text=REQUEST, chat_turn=True)
    main, agent = loop_of(turn), loop_of(turn, stream=False)
    call = call_of("Oxford to London Paddington train times")
    assert search_guard.intercept(agent, call) is None and "heathrow" in call["arguments"]["query"]
    search_guard.after_call(agent, call, SimpleNamespace(ok=True, output="found"))
    repeated = search(agent, "Oxford to London Paddington train times heathrow", "2")
    assert repeated.output.startswith("found") and "repeats an earlier one" in repeated.output
    assert search(main, "oxford heathrow fares", "3") is None
    refused = search(agent, "heathrow express direct oxford north timetable", "4")
    assert "no more web searches" in refused.output
    assert main._search_state is agent._search_state


def test_a_run_outside_a_chat_turn_is_not_guarded():
    assert search(loop_of(DelegationTurn(), stream=False), "anything") is None
    assert search(loop_of(DelegationTurn(chat_turn=True), stream=False, coding=True), "anything") is None


def test_the_brief_carries_the_request_verbatim():
    turn = DelegationTurn(request_text=REQUEST)
    settings = SimpleNamespace(agent=SimpleNamespace(delegation_brief=True))
    text = brief.build_brief("Find trains from Oxford to London Paddington", turn, settings, 16000)
    assert REQUEST in text


# -- 3. uncertain facts ------------------------------------------------------------------------------------------------

ANSWER = "Ciao Alex! Sto bene, grazie. Mi trovo a Roma, Italia. Di cosa parliamo oggi?"


def test_the_live_answer_gets_a_rewrite_then_the_country():
    loop = loop_of(DelegationTurn(), outputs=[LOCATE], request="sai dove siamo oggi ?")
    hits = uncertain_place.stated(loop, ANSWER)
    assert "Rome" in uncertain_place.note(hits) and "Italy" in uncertain_place.note(hits)
    fixed = uncertain_place.without_cities(loop, ANSWER, hits)
    assert "Mi trovo in Italia." in fixed and "Roma" not in fixed and fixed.startswith("Ciao Alex!")


def test_the_space_orientation_note_counts_too():
    note = "## Space orientation\n- Approximate location of the computer: Italy (country reliable; city UNCERTAIN: " \
           "the IP sources indicate different places, e.g. Rome, Livorno) (for more details use locate_me)"
    loop = loop_of(DelegationTurn(), note=note, request="dove siamo?")
    assert [hit.city for hit in uncertain_place.stated(loop, "Siamo a Livorno.")] == ["Livorno"]


@pytest.mark.parametrize("text, request_", [("Forse siamo a Roma, l'IP non basta.", "dove siamo?"),
                                            ("Siamo in Italia.", "dove siamo?"),
                                            ("Sei a Roma.", "sono a Roma per lavoro")])
def test_a_guess_the_country_or_his_own_word_pass(text, request_):
    assert uncertain_place.stated(loop_of(DelegationTurn(), outputs=[LOCATE], request=request_), text) == []


def test_no_mark_and_coding_pass():
    assert uncertain_place.stated(loop_of(DelegationTurn(), request="x"), "Sono a Roma.") == []
    assert uncertain_place.stated(loop_of(coding=True, outputs=[LOCATE], request="x"), "Sono a Roma.") == []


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
    loop = full_loop(outputs=[LOCATE], request="sai dove siamo oggi ?")
    (retry, _), _ = await reviewed(loop, "Mi trovo a Roma, Italia.")
    assert retry and "Rome" in loop.notes[0]
    (retry, _), turn = await reviewed(loop, "Mi trovo a Roma, Italia.")
    assert not retry and turn.content == "Mi trovo in Italia."


@pytest.mark.asyncio
async def test_review_removes_his_sleep_at_the_second_answer():
    loop = full_loop(request="ciao come va hai dormito?")
    (retry, _), _ = await reviewed(loop, LIVE)
    assert retry and "Stale memory" in loop.notes[0]
    (retry, _), turn = await reviewed(loop, LIVE)
    assert not retry and "dormito" not in turn.content


# -- 4. its body and the user's ----------------------------------------------------------------------------------------

def test_his_sleep_is_not_recalled_when_she_is_asked():
    other = {"name": "user-friend", "type": "user", "description": "friend", "content": "Luisa"}
    assert state_memories.for_turn([SLEEP, other], "ciao come va hai dormito?") == [other]
    assert state_memories.for_turn([SLEEP, other], "ciao carlegid come stai ?") == [other]
    assert state_memories.for_turn([SLEEP, other], "ho dormito male, che faccio?") == [SLEEP, other]
    assert state_memories.for_turn([SLEEP], "quanto costa il treno per Pisa?") == [SLEEP]


def test_an_old_state_says_so_in_its_label():
    from engine.agents.prompts.prompts import memory_label

    assert "not of today" in memory_label(SLEEP, date(2026, 11, 1))
    assert "not of today" not in memory_label(SLEEP, date(2026, 10, 20))
    assert "not of today" not in memory_label(PLAN, date(2026, 11, 1))


LIVE = "Ciao Alex! Sto bene, grazie. Hai dormito poco e con il rumore dei lavori, è vero. Come stai?"


def test_a_claim_on_his_sleep_gets_a_rewrite_then_goes():
    loop = loop_of(DelegationTurn(), request="ciao come va hai dormito?")
    sentences = owner_state_check.claims(loop, LIVE)
    assert sentences == ["Hai dormito poco e con il rumore dei lavori, è vero."]
    assert owner_state_check.without_claims(LIVE, sentences) == "Ciao Alex! Sto bene, grazie. Come stai?"


@pytest.mark.parametrize("text, request_, earlier", [
    ("Hai dormito bene?", "ciao", []),
    ("Se hai dormito poco, riposa.", "ciao", []),
    ("Hai dormito poco, mi dispiace.", "ho dormito male", []),
    ("Hai dormito poco, mi dispiace.", "ciao", ["ho dormito tre ore"])])
def test_a_question_a_condition_or_his_words_pass(text, request_, earlier):
    assert owner_state_check.claims(loop_of(DelegationTurn(earlier=earlier), request=request_), text) == []


# -- 5. where the user is ----------------------------------------------------------------------------------------------

def report(country="Italy"):
    return LocationReport(city="Rome", country=country, sources=["ipwho.is: Rome", "ipinfo.io: Livorno"])


def test_the_plan_passed_and_the_country_agrees():
    assert where_now.told_place([PLAN, FRIEND], date(2026, 10, 18), "Italy") == ("Vignola", date(2026, 10, 17))
    line = where_now.summary(report(), "Vignola", date(2026, 10, 17))
    assert line.startswith("Vignola, Italy, from what the user said") and "city UNCERTAIN" in line


def test_not_before_the_date_not_long_after_and_not_in_another_country():
    assert where_now.told_place([PLAN, FRIEND], date(2026, 10, 16), "Italy") is None
    assert where_now.told_place([PLAN, FRIEND], date(2026, 12, 1), "Italy") is None
    assert where_now.told_place([PLAN, FRIEND], date(2026, 10, 18), "United Kingdom") is None
    assert where_now.told_place([PLAN], date(2026, 10, 18), "Italy") is None     # no word of Vignola in Italy


def test_for_turn():
    services = SimpleNamespace(long_term_memory=SimpleNamespace(dated_memories=lambda user: [PLAN, FRIEND]))
    request = SimpleNamespace(use_memory=True, freeze_memory=False, user_id=None)
    now = datetime(2026, 10, 18, 18, 20)
    assert where_now.for_turn(services, request, report(), now).startswith("Vignola, Italy")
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
