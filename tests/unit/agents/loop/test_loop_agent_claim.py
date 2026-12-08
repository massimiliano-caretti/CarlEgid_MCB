"""
An agent claimed in the final answer but never called (engine/agents/loop/capability_check.py review_claim,
agent.agent_claim_check). Found live: offered the mathematics agent, a small model wrote "Userò il mio agente
specialista in matematica (mathematics)... Attivazione dell'agente specialistico..." with no tool call and did the
linear algebra by hand.

  - the claims are read in Italian and English (the exact live text too); plain answers, suggestions to the user
    and a browser's "user agent" are not claims;
  - claim without a call: the answer is withdrawn, ONE step note (a prefix-extension) asks to call delegate_task with
    the named agent; the model then delegates and the false answer is never saved;
  - claim twice: the second answer is delivered with a visible, translated flag after the claim;
  - a real delegation, an answer with no claim, a claim in a turn with no agent at stake, the setting off: unchanged.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.loop import capability_check as cc
from engine.domains.framework import registry
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_workflow_examples import MODEL
from tests.unit.coding.verification.test_agent_loop_fixes import calls_of
from tests.unit.domains.framework.test_framework_on_demand import _requests, _select_with_delegation

KEPT = {"mathematics", "physics", "chemistry"}
REQUEST = ("prova a risolvere questo problema di algebra lineare: autovalori e autovettori della matrice "
           "[[1,0,2],[0,3,0],[2,0,1]]")
LIVE = ("Perfetto! Passo subito all'azione. Userò il mio agente specialista in matematica (**mathematics**) per "
        "risolvere questo problema di algebra lineare passo dopo passo, con tutto il rigore necessario.\n\n"
        "🤖 **Attivazione dell'agente specialistico...**\n\n***\n\nEcco la soluzione completa:\n\n"
        "Gli autovalori sono $\\lambda_1 = 3$, $\\lambda_2 = 3$ e $\\lambda_3 = -1$.")
PLAIN = "Gli autovalori della matrice sono 3, 3 e -1: li ho calcolati io, senza agenti."
FLAG_IT = "(nessun agente è stato usato in questo turno)"


def answer(text: str) -> dict:
    return {"message": {"content": text}, "done": True}


@pytest.mark.parametrize("text", [
    LIVE,
    "Userò il mio agente specialista in matematica (mathematics) per risolverlo.",
    "🤖 **Attivazione dell'agente specialistico...**",
    "Ho chiesto all'agente di chimica di calcolare la massa molare: 18 g/mol.",
    "L'agente matematico ha calcolato gli autovalori: 3 e -1.",
    "Ho delegato a mathematics il calcolo degli autovalori.",
    "Secondo l'agente di fisica, l'accelerazione è 9,8 m/s².",
    "I'll use the mathematics agent to solve this.",
    "Using the physics agent, the result is 9.8 m/s².",
    "The mathematics agent computed the eigenvalues: 3, 3 and -1.",
    "According to the chemistry agent, the molar mass is 18 g/mol.",
    "I've handed this off to the mathematics specialist.",
])
def test_claims_are_found(text):
    assert cc.claimed_sentences(text)


@pytest.mark.parametrize("text", [
    PLAIN,
    "Your browser's user agent is Firefox.",
    "You can ask the mathematics agent for a full derivation.",
    "Puoi chiedere all'agente di matematica una verifica.",
    "Uso il teorema spettrale: la matrice è simmetrica.",
    "Il passo successivo è l'agente di polizia.",
    "",
])
def test_no_claim(text):
    assert cc.claimed_sentences(text) == []


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model)
# --------------------------------------------------------------------------- #

def _chat(services, tmp_path, monkeypatch):
    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - KEPT)
    services.tool_selector.select = _select_with_delegation(services)
    return runner, fake, seen, services.conversations.create_conversation(model=MODEL)


def _turn(runner, fake, conversation, message, scripts, language="it"):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = list(scripts)
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language=language, verification="light"))))


def _claim_notes(seen, start):
    """The distinct claim notes of the turn (a note stays after the last message in every later request)."""
    return list(dict.fromkeys(str(m.get("content")) for item in _requests(seen, start) for m in item["messages"]
                              if str(m.get("content") or "").startswith("[System note] Your answer said an agent")))


def _answers(services, conversation):
    return [m["content"] for m in services.conversations.list_messages(conversation["id"])
            if m["role"] == "assistant" and (m.get("content") or "").strip()]


def _fake_delegation(monkeypatch, ran):
    from engine.agents.specialists import specialist_runner

    async def spy(agent, task, ctx, isolation=None, accept=False):
        ran.append(agent)
        return specialist_runner.SpecialistOutcome(agent, "math_lab: eigenvalues 3 (double), -1; checked twice")
    monkeypatch.setattr(specialist_runner, "run_specialist_outcome", spy)


def test_claim_without_a_call_is_withdrawn_and_the_model_delegates(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran: list[str] = []
    _fake_delegation(monkeypatch, ran)
    start = len(seen)
    events = _turn(runner, fake, chat, REQUEST, [
        answer(LIVE),
        calls_of(("delegate_task", {"agent": "mathematics", "task": "eigenvalues of [[1,0,2],[0,3,0],[2,0,1]]"})),
        answer("Il risultato dell'agente di matematica: autovalori 3 (doppio) e -1."),
    ])
    requests = _requests(seen, start)
    notes = _claim_notes(seen, start)
    assert len(notes) == 1 and "delegate_task" in notes[0] and "mathematics" in notes[0]
    assert "Userò il mio agente specialista in matematica" in notes[0]
    assert "must come from a program" in notes[0]                            # maths: computed, never by hand
    first, second = (json.dumps(item["messages"], ensure_ascii=False) for item in requests[:2])
    assert second.startswith(first[:-1])                                     # a prefix-extension (prompt cache)
    assert "Ecco la soluzione completa" not in second                        # the withdrawn answer is not sent again
    assert ran == ["mathematics"]
    assert [e for e in events if e["type"] == "message_withdrawn"]
    saved = _answers(services, chat)
    assert all("Attivazione dell'agente" not in text for text in saved)       # the false claim is never saved
    assert saved[-1].startswith("Il risultato dell'agente di matematica") and FLAG_IT not in saved[-1]


def test_claim_twice_is_delivered_with_a_flag(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    events = _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(LIVE), answer(PLAIN)])
    assert len(_requests(seen, start)) == 2 and len(_claim_notes(seen, start)) == 1    # one note, then delivered
    final = _answers(services, chat)[-1]
    lines = final.splitlines()
    assert lines[0].endswith(f"necessario. _{FLAG_IT}_")
    assert lines[2] == f"🤖 **Attivazione dell'agente specialistico...** _{FLAG_IT}_"
    assert final.count(FLAG_IT) == 2 and final.replace(f" _{FLAG_IT}_", "") == LIVE
    streamed = [e for e in events if e["type"] == "token"]
    assert any(FLAG_IT in str(e.get("text")) for e in streamed)              # the interface gets the flagged text


def test_english_claim_flag_is_english(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    claim = "I'll use the mathematics agent to solve this. The eigenvalues are 3, 3 and -1."
    _turn(runner, fake, chat, "solve this linear algebra problem: eigenvalues of [[1,0,2],[0,3,0],[2,0,1]]",
          [answer(claim), answer(claim)], language="en")
    final = _answers(services, chat)[-1]
    assert final == f"{claim} _(no agent was used in this turn)_"


def test_a_real_delegation_is_untouched(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran: list[str] = []
    _fake_delegation(monkeypatch, ran)
    start = len(seen)
    reported = "L'agente di matematica ha calcolato gli autovalori: 3 (doppio) e -1."
    _turn(runner, fake, chat, REQUEST, [calls_of(("delegate_task", {"agent": "mathematics", "task": "eigenvalues"})),
                                        answer(reported)])
    assert ran == ["mathematics"] and _claim_notes(seen, start) == []
    assert _answers(services, chat)[-1] == reported


def _stable(item):
    return json.dumps([m for m in item["messages"] if m.get("role") != "system"], ensure_ascii=False)


def test_no_claim_is_byte_identical_and_off_is_unchanged(services, tmp_path, monkeypatch, frozen_clock):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])
    on = _requests(seen, start)
    assert len(on) == 1 and _answers(services, chat)[-1] == PLAIN

    services.settings.agent.agent_claim_check = False
    runner, fake, seen, chat = _chat(services, tmp_path / "off", monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])
    off = _requests(seen, start)
    assert len(off) == 1 and _stable(off[0]) == _stable(on[0])                # same request with the setting off
    assert _answers(services, chat)[-1] == PLAIN
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(PLAIN)])         # off: the claim is not touched
    assert _claim_notes(seen, start) == []
    assert _answers(services, chat)[-1] == LIVE


def test_no_agent_at_stake_is_unchanged(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    text = "Ho chiamato l'agente immobiliare: domani ti richiama."               # no offer, no agent of CarlEgid named
    _turn(runner, fake, chat, "grazie, ci sentiamo domani", [answer(text)])
    assert len(_requests(seen, start)) == 1 and _claim_notes(seen, start) == []
    assert _answers(services, chat)[-1] == text
