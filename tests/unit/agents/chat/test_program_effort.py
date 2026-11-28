"""
A program task is never starved by an AUTOMATIC fast effort (owner 2026-11-25, agent.program_request_min_effort): the
short "voglio un immagine di una montagna innevata falla in python" was estimated fast, so it thought never, had 8
steps and could be routed to the fast model. Raised to normal before routing; an effort the user chose stays.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.chat.turn_phases.prepare import _program_effort

MOUNTAIN = "voglio un immagine di una montagna innevata falla in python"


def _turn(text: str, *, auto: bool = True, switch: bool = True, said: tuple[str, ...] = ()):
    messages = [{"role": "user", "content": line} for line in (*said, text)]
    agent = SimpleNamespace(program_request_min_effort=switch, program_request_follow_ups=True,
                            program_request_follow_up_turns=3)
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent),
                               conversations=SimpleNamespace(list_messages=lambda conversation_id: messages))
    decisions = []
    recorder = SimpleNamespace(decision=lambda name, text, **fields: decisions.append((name, fields)))
    turn = SimpleNamespace(services=services, user_text=text, person_talk=False, conversation_id="c1",
                           effort_decision=object() if auto else None, recorder=recorder, model=None)
    return turn, decisions


def _effort(turn, effort: str = "fast", fast_mode: bool = False) -> str:
    request = SimpleNamespace(effort=effort, fast_mode=fast_mode)
    _program_effort(turn, request)
    return request.effort


def test_an_automatic_fast_program_request_becomes_normal_and_is_recorded():
    turn, decisions = _turn(MOUNTAIN)
    assert _effort(turn) == "normal"
    assert decisions == [("program_effort", {"effort": "normal", "was": "fast"})]


def test_a_follow_up_of_the_program_task_is_raised_too():
    turn, _ = _turn("eseguilo e fammi vedere", said=(MOUNTAIN,))
    assert _effort(turn) == "normal"


def test_an_effort_the_user_chose_or_fast_mode_stays():
    turn, decisions = _turn(MOUNTAIN, auto=False)
    assert _effort(turn) == "fast" and decisions == []
    turn, _ = _turn(MOUNTAIN)
    assert _effort(turn, fast_mode=True) == "fast"


def test_ordinary_turns_other_efforts_and_the_switch_off_are_untouched():
    turn, _ = _turn("ciao, come stai?")
    assert _effort(turn) == "fast"
    turn, _ = _turn("eseguilo e fammi vedere")                       # no program request before: not a follow-up
    assert _effort(turn) == "fast"
    turn, _ = _turn(MOUNTAIN)
    assert _effort(turn, effort="deep") == "deep"
    turn, _ = _turn(MOUNTAIN, switch=False)
    assert _effort(turn) == "fast"
