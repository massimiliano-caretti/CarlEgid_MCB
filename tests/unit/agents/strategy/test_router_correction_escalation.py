"""
Router escalation on user corrections (engine/agents/strategy/route_outcomes.py is_correction):

  - deterministic detection of a correction / complaint of the previous answer, Italian and English, at the start of
    the message or anywhere in a short one; near-misses that merely start with "no" (or a complaint word used in an
    ordinary request) are not corrections; a bare "no" answering a question of the assistant is not one either;
  - the correction of an "auto" fast-model answer sends the turn to the agent model (own router reason), records the
    "correction" signal and counts as a misroute of the previous reason;
  - MULTI-TURN through the real ChatRunner and ModelRouter; with router.outcome_escalation off the router decides
    alone but the signal is still recorded.
"""

from __future__ import annotations

import pytest

from engine.agents.strategy import route_outcomes as ro
from tests.unit.agents.strategy.test_route_outcomes import AGENT, FAST, answer, play, runner_with_router


@pytest.mark.parametrize("text", [
    "no non hai aperto la webcam",
    "No, non hai aperto la webcam",
    "no",
    "No!",
    "nope",
    "riprova",
    "Riprova, apri la webcam",
    "riprova ad aprire la webcam",
    "di nuovo",
    "hai allucinato parecchio",
    "Guarda, hai allucinato",
    "sbagliato",
    "Hai sbagliato il calcolo",
    "ancora non funziona",
    "ancora niente",
    "non funziona!",
    "non è quello che ti ho chiesto",
    "non l'hai aperta",
    "ma non hai fatto niente",
    "no, non è così",
    "that's wrong",
    "That is not what I asked",
    "you didn't open the camera",
    "No, you didn't",
    "try again",
    "Try again please",
    "not what I asked",
    "it didn't work",
    "wrong",
    "you're hallucinating",
    "again",
    "still nothing",
    "no not that one",
])
def test_corrections_are_detected(text):
    assert ro.is_correction(text, "Ho aperto la webcam.")


@pytest.mark.parametrize("text", [
    "no problem, what time is it?",
    "No grazie, dimmi il meteo di domani",
    "no, non serve, apri il calendario",
    "No worries. Can you play some music?",
    "nome del file?",
    "nota bene: domani ho una riunione",
    "noi andiamo al mare, che tempo farà?",
    "non funziona la stampante, come la sistemo?",
    "Non hai mai sentito parlare di Kant?",
    "non hai per caso una ricetta per la pasta?",
    "falso in bilancio, cos'è?",
    "riprovare la ricetta domani, cosa mi consigli?",
    "try again later is what the error says, what does it mean?",
    "what is a hallucination in a language model?",
    "allucinazioni uditive: cosa sono?",
    "again and again, why does the song repeat?",
    "ciao",
    "apri la webcam",
    "",
    "no " + "word " * 50,
])
def test_near_misses_are_not_corrections(text):
    assert not ro.is_correction(text, "Ho aperto la webcam.")


def test_a_bare_no_to_a_question_is_an_answer():
    assert not ro.is_correction("no", "Vuoi che apra la webcam?")
    assert not ro.is_correction("no, non ora", "Shall I open it?")
    assert ro.is_correction("no, non hai aperto niente", "Vuoi che riprovi?")      # explicit complaint: still counts


def test_escalation_reason_signal_and_misroute():
    previous = {"auto": True, "model": FAST, "reason": "simple request", "status": "finished", "outcome": {}}
    assert ro.after_fast_auto(previous, FAST) and not ro.after_fast_auto({**previous, "model": AGENT}, FAST)
    assert not ro.after_fast_auto({**previous, "auto": False}, FAST)
    assert ro.escalation(previous, False, FAST, correction=True) == (ro.REASON_CORRECTION, ro.CORRECTION)
    assert ro.escalation(previous, True, FAST, correction=True) == (ro.REASON_REGENERATE, ro.REGENERATE)
    assert ro.escalation(previous, False, FAST) is None
    part = ro.route_part(auto=True, model=AGENT, reason=ro.REASON_CORRECTION, previous=previous,
                         escalated=ro.CORRECTION, correction=True)
    assert part["signals"] == [ro.CORRECTION, ro.ESCALATION]
    table = ro.misroute_rates([ro.route_part(auto=True, model=FAST, reason="simple request"), part])
    assert table["simple request"]["misrouted"] == 1 and table["simple request"]["correction"] == 1


TURNS = [
    ("apri la webcam", "auto", False, [answer("Ho aperto la webcam.")]),          # router: fast
    ("no non hai aperto la webcam", "auto", False, [answer("Hai ragione, la apro.")]),   # correction -> agent
]


def test_correction_escalates_through_the_chat_runner(services, tmp_path):
    runner, fake, used = runner_with_router(services, tmp_path)
    firsts, parts, events = play(services, runner, fake, used, TURNS)
    assert firsts == [FAST, AGENT]
    assert parts[1]["escalated"] == ro.CORRECTION and parts[1]["reason"] == ro.REASON_CORRECTION
    assert parts[1]["signals"] == [ro.CORRECTION, ro.ESCALATION]
    assert parts[1]["previous_reason"] == parts[0]["reason"]
    assert [e["signal"] for e in events[1] if e["type"] == "route_signal"] == [ro.CORRECTION, ro.ESCALATION]


def test_near_miss_follow_up_stays_with_the_router(services, tmp_path):
    runner, fake, used = runner_with_router(services, tmp_path)
    turns = [TURNS[0], ("no problem, what time is it?", "auto", False, [answer("It is noon.")])]
    firsts, parts, _ = play(services, runner, fake, used, turns)
    assert firsts == [FAST, FAST] and parts[1]["signals"] == [] and not parts[1]["escalated"]


def test_with_escalation_off_the_correction_is_only_recorded(services, tmp_path):
    runner, fake, used = runner_with_router(services, tmp_path)
    services.settings.router.outcome_escalation = False
    firsts, parts, _ = play(services, runner, fake, used, TURNS)
    assert firsts == [FAST, FAST]
    assert not parts[1]["escalated"] and parts[1]["signals"] == [ro.CORRECTION]
