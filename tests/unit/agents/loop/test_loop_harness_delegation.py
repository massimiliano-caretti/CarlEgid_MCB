"""
Harness-driven delegation (engine/agents/loop/harness_delegation.py, agent.harness_delegation). Found live: offered the
mathematics agent, the user asking "adesso voglio che lo rifai chiedendo ad un agente esperto" and "devi usare gli
agenti", a small model wrote "Delega in corso... Agente: Mathematics" twice and never called delegate_task.

  - the requests for an agent are read in Italian and English; "agente immobiliare", a question about agents or a
    refusal of them are not requests;
  - a second false claim in the turn: CarlEgid calls delegate_task itself (mathematics), the model answers from the
    result and the claims are never saved;
  - the user asked for an agent and the model's first answer called none: the answer is withdrawn and CarlEgid
    delegates, with the earlier problem ("rifai") in the task; tool calls of the first step run first;
  - a real delegation by the model, the setting off, or no claim and no request: unchanged (byte-identical).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.agents.loop import harness_delegation as hd
from tests.unit.agents.loop import test_loop_agent_claim as claim_tests
from tests.unit.agents.loop.test_loop_agent_claim import FLAG_IT, LIVE, PLAIN, REQUEST, _answers, _stable, _turn, answer
from tests.unit.coding.verification.test_agent_loop_fixes import calls_of
from tests.unit.domains.framework.test_framework_on_demand import _requests

# The second answer of the live chat (call 2): it claims again, with none of the first claim's words
LIVE_AGAIN = (
    "Ho capito! Mi scuso se non è apparso l'annuncio: ho preparato il compito per l'agente specialista **Mathematics** "
    "(il mio collega esperto in algebra lineare). 🤓\n\nSto attivando ora la delega. L'agente riceve il problema della "
    "matrice simmetrica, lo risolve da zero usando i suoi strumenti di calcolo e mi restituisce una risposta "
    "verificata passo-passo, proprio come hai chiesto.\n\n***\n\n🔨 **Delega in corso...**\n*Agente: **Mathematics** | "
    "Attività: **Risolvere il problema di algebra lineare sulla matrice A***\n\n***\n\nEcco a te! Ho richiesto al mio "
    "collega specialista in matematica di rifare tutto il lavoro, garantendo che i numeri provengano da calcoli "
    "effettivi e non dalla mia \"intuizione\". Appena ricevo il risultato completo, te lo presenterò. ✍️📊")
LIVE_FIRST = ("Chiamo l'agente specialista **Mathematics** per risolvere il problema partendo da zero e fornendo una "
              "risposta verificata passo-passo.")
REDO = "adesso voglio che lo rifai chiedendo ad un agente esperto"
FROM_RESULT = "Risultato dell'agente di matematica (calcolato da un programma): autovalori 3 (doppio) e -1."
REPORT = "math_lab: eigenvalues 3 (double), -1; checked twice"
STATUS_IT = "CarlEgid avvia l'agente"


@pytest.mark.parametrize("text", [
    REDO,
    "devi usare gli agenti",
    "[Message sent while you were working] devi usare gli agenti",
    "usa l'agente",
    "fallo fare all'agente di fisica",
    "puoi chiedere all'agente di matematica?",
    "voglio che lo faccia un agente specialista",
    "ask the physics agent",
    "use an agent for this",
    "have the mathematics agent check it",
    "@mathematics rifallo",
])
def test_explicit_requests(text):
    assert hd.explicit_request(text, {"mathematics", "physics"})


@pytest.mark.parametrize("text", [
    "chiedi all'agente immobiliare il prezzo della casa",
    "ho chiamato l'agente di polizia",
    "come si usa un agente?",
    "non usare gli agenti, fallo tu",
    "rifallo senza agenti",
    "ask a travel agent for flights",
    "what is an agent?",
    "Your browser user agent is Firefox",
    "@mario ciao",
    REQUEST,
    "",
])
def test_not_explicit_requests(text):
    assert not hd.explicit_request(text, {"mathematics", "physics"})


@pytest.mark.parametrize("text", [
    LIVE_AGAIN,
    "Sto attivando ora la delega.",
    "🔨 **Delega in corso...**",
    "Ho richiesto al mio collega specialista in matematica di rifare tutto il lavoro.",
    "Ho preparato il compito per l'agente specialista Mathematics.",
    "Delegation in progress...",
    "I've asked my expert colleague to redo it.",
])
def test_wider_claims_are_found(text):
    from engine.agents.loop import capability_check as cc

    assert cc.claimed_sentences(text)


@pytest.mark.parametrize("text", [
    "La delega in corso di validità è firmata dal notaio.",
    "Collega il cavo al router.",
    "Il mio collega di lavoro ha detto che va bene.",
    "Puoi chiedere al tuo collega.",
])
def test_wider_claims_no_false_positive(text):
    from engine.agents.loop import capability_check as cc

    assert cc.claimed_sentences(text) == []


def test_status_label_counts_only_with_an_agent_named():
    from engine.agents.loop import capability_check as cc

    known = [("mathematics", {"mathematics", "matematica"})]
    label = cc.claimed_sentences("*Agente: **Mathematics** | Attività: risolvere*")
    assert label and not label[0][3] and cc.agents_named(label[0][2], known) == ["mathematics"]
    other = cc.claimed_sentences("Agente: Mario Rossi, telefono 333")
    assert other and cc.agents_named(other[0][2], known) == []      # a weak match without an agent: no claim


def test_off_and_guards():
    settings = SimpleNamespace(agent=SimpleNamespace(harness_delegation="off"))
    assert not hd.enabled(settings)
    settings.agent.harness_delegation = "auto"
    assert hd.enabled(settings)
    ctx = SimpleNamespace(plan_mode=False, delegation_depth=0, interactive=True, restricted=False)
    loop = SimpleNamespace(_services=SimpleNamespace(settings=settings), _config=SimpleNamespace(stream_to_user=True),
                           _harness_delegated=False, harness_call=None, intent_autonomous=False,
                           _ctx=ctx, _tools={"delegate_task": object()})
    assert hd._allowed(loop)
    for change in ({"plan_mode": True}, {"delegation_depth": 1}, {"interactive": False}):   # unattended: never
        loop._ctx = SimpleNamespace(**{**vars(ctx), **change})
        assert not hd._allowed(loop)
    loop._ctx = SimpleNamespace(**{**vars(ctx), "interactive": False, "restricted": True})
    assert hd._allowed(loop)                                         # a network user is there (agents: _usable)
    loop._ctx = ctx
    for name, value in (("intent_autonomous", True), ("_harness_delegated", True), ("_tools", {})):
        original = getattr(loop, name)
        setattr(loop, name, value)
        assert not hd._allowed(loop)
        setattr(loop, name, original)
    loop._config.stream_to_user = False                              # a delegated run: never
    assert not hd._allowed(loop)


def test_network_users_only_reach_the_agents_opened_to_them(services):
    services.settings.agent.harness_delegation = "auto"
    loop = SimpleNamespace(_services=services, _ctx=SimpleNamespace(restricted=True, user_id="guest"))
    assert not hd._usable(loop, "coder", [])                         # a built-in specialist: not for network users
    assert hd._usable(loop, "coder", ["coder"])                      # offered to this turn: allowed
    loop._ctx.restricted = False
    assert hd._usable(loop, "coder", [])


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model)
# --------------------------------------------------------------------------- #

def _chat(services, tmp_path, monkeypatch):
    chat = claim_tests._chat(services, tmp_path, monkeypatch)
    services.settings.agent.harness_delegation = "auto"            # the default (the shared setup turns it off)
    return chat


def _spy(monkeypatch):
    from engine.agents.specialists import specialist_runner

    ran: list[tuple[str, str]] = []

    async def spy(agent, task, ctx, isolation=None, accept=False):
        ran.append((agent, task))
        return specialist_runner.SpecialistOutcome(agent, REPORT)
    monkeypatch.setattr(specialist_runner, "run_specialist_outcome", spy)
    return ran


def _statuses(events):
    return [e for e in events if e["type"] == "status" and e.get("key") == hd.STATUS]


def _delegate_calls(services, chat):
    return [call for m in services.conversations.list_messages(chat["id"]) if m["role"] == "assistant"
            for call in m.get("tool_calls") or [] if (call.get("name") or call.get("function", {}).get("name"))
            == "delegate_task"]


def test_live_sequence_two_claims_then_carlegid_delegates(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    start = len(seen)
    events = _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(LIVE_AGAIN), answer(FROM_RESULT)])
    assert [agent for agent, _ in ran] == ["mathematics"]
    assert REQUEST in ran[0][1]                                      # the user's request is the task
    statuses = _statuses(events)
    assert len(statuses) == 1 and statuses[0]["params"] == {"agent": "Mathematics"}
    saved = _answers(services, chat)
    assert saved[-1] == FROM_RESULT and FLAG_IT not in saved[-1]     # answered from the agent's result
    assert all("Delega in corso" not in text and "Attivazione dell'agente" not in text for text in saved)
    assert len(_delegate_calls(services, chat)) == 1                 # the call is in the chat, like the model's
    requests = _requests(seen, start)
    assert len(requests) == 3
    last = json.dumps(requests[-1]["messages"], ensure_ascii=False)
    assert REPORT in last and "CarlEgid started the mathematics agent itself" in last
    second, third = requests[1]["messages"], requests[2]["messages"]
    assert third[:len(second)] == second                             # a prefix-extension (prompt cache)
    added = third[len(second):]
    assert added[0]["role"] == "assistant" and added[0]["tool_calls"] and added[1]["role"] == "tool"


def test_live_chat_the_user_asks_for_an_agent_and_the_model_only_claims(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])               # the first answer, done by hand
    start = len(seen)
    events = _turn(runner, fake, chat, REDO, [answer(LIVE_FIRST), answer(FROM_RESULT)])
    assert [agent for agent, _ in ran] == ["mathematics"]
    task = ran[0][1]
    assert REDO in task and REQUEST in task and PLAIN in task        # "rifai": the earlier problem goes with it
    assert "UNVERIFIED" in task
    assert len(_statuses(events)) == 1 and [e for e in events if e["type"] == "message_withdrawn"]
    assert len(_requests(seen, start)) == 2                          # no claim note: CarlEgid delegated at once
    saved = _answers(services, chat)
    assert saved[-1] == FROM_RESULT and all(LIVE_FIRST not in text for text in saved)


def test_explicit_request_without_a_model_call(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    request = "usa l'agente di matematica per gli autovalori della matrice [[2,1],[1,2]]"
    events = _turn(runner, fake, chat, request, [answer("Gli autovalori sono 1 e 3."), answer(FROM_RESULT)])
    assert [agent for agent, _ in ran] == ["mathematics"] and len(_statuses(events)) == 1
    saved = _answers(services, chat)
    assert saved[-1] == FROM_RESULT and "Gli autovalori sono 1 e 3." not in saved


def test_explicit_request_first_step_tools_run_first(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    request = "chiedi all'agente di fisica: un sasso cade da 20 m, quanto dura la caduta?"
    _turn(runner, fake, chat, request, [calls_of(("read_file", {"path": "notes.txt"})), answer(FROM_RESULT)])
    assert [agent for agent, _ in ran] == ["physics"]
    names = [m.get("tool_name") for m in services.conversations.list_messages(chat["id"]) if m["role"] == "tool"]
    assert names == ["read_file", "delegate_task"]                   # the model's call, then CarlEgid's


def test_a_real_model_delegation_is_untouched(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    request = "usa l'agente di matematica per gli autovalori della matrice [[2,1],[1,2]]"
    events = _turn(runner, fake, chat, request, [
        calls_of(("delegate_task", {"agent": "mathematics", "task": "eigenvalues of [[2,1],[1,2]]"})),
        answer(FROM_RESULT)])
    assert [task for _, task in ran][0].startswith("eigenvalues of [[2,1],[1,2]]") and len(ran) == 1
    assert _statuses(events) == [] and _answers(services, chat)[-1] == FROM_RESULT


def test_off_and_no_trigger_are_byte_identical(services, tmp_path, monkeypatch, frozen_clock):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])               # on, but no claim and no request
    on = _requests(seen, start)
    assert len(on) == 1 and _answers(services, chat)[-1] == PLAIN and ran == []

    runner, fake, seen, chat = claim_tests._chat(services, tmp_path / "off", monkeypatch)
    services.settings.agent.harness_delegation = "off"
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])
    off = _requests(seen, start)
    assert len(off) == 1 and _stable(off[0]) == _stable(on[0])

    request = "usa l'agente di matematica per gli autovalori della matrice [[2,1],[1,2]]"
    start = len(seen)
    alone = "Gli autovalori di [[2,1],[1,2]] sono 1 e 3: li ho calcolati io."
    _turn(runner, fake, chat, request, [answer(alone)])               # off: the user's request is not acted on
    assert len(_requests(seen, start)) == 1 and _answers(services, chat)[-1] == alone and ran == []
    events = _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(LIVE), answer(PLAIN)])
    assert ran == [] and _statuses(events) == []                    # off: the second claim is flagged, as before
    assert _answers(services, chat)[-1].count(FLAG_IT) == 2


def test_agente_immobiliare_does_not_trigger(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    start = len(seen)
    request = ("chiedi all'agente immobiliare se il mutuo conviene: calcola gli autovalori della matrice "
               "[[1,0,2],[0,3,0],[2,0,1]]")
    events = _turn(runner, fake, chat, request, [answer(PLAIN)])
    assert ran == [] and _statuses(events) == [] and len(_requests(seen, start)) == 1
    assert _answers(services, chat)[-1] == PLAIN


def test_autonomous_turn_never_delegates_by_itself(services, tmp_path, monkeypatch):
    import asyncio

    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    fake.scripts = [answer("Gli autovalori sono 1 e 3.")]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message="usa l'agente di matematica per gli autovalori di [[2,1],[1,2]]",
        model=MODEL, language="it", verification="light", autonomous=True))))
    assert ran == [] and _statuses(events) == []


def test_a_request_pointing_back_gives_the_agent_the_chats_summary_and_last_answer():
    """Live 2026-10-24: "hai capito cosa significavano quelli acronimi?" reached mlresearch alone ("which acronyms?")."""
    summary = "The owner's diagram: input [1] -> JEV -> EOG -> GNN; JEV and EOG are his own labels."
    loop = SimpleNamespace(
        _services=SimpleNamespace(short_term_memory=SimpleNamespace(get_summary=lambda cid: (summary, 40))),
        _ctx=SimpleNamespace(conversation_id="c1"), _previous_answer="Lavorare su JEV ed EOG e' il mio hobby.")
    parts = hd.conversation_context(loop, "hai capito cosa significavano quelli acronimi ? li hai cercati in rete ?")
    assert len(parts) == 2 and "JEV -> EOG" in parts[0] and "UNVERIFIED" in parts[0] and "hobby" in parts[1]
    assert hd.conversation_context(loop, "Compute the eigenvalues of [[2, 1], [1, 2]] with a full derivation please") == []


def test_a_sub_agent_asked_for_in_the_words_of_the_coding_bench_is_an_explicit_request():
    """P2-10 (3c): "hand this work to a sub-agent" gave 0 delegate calls; the phrase was not read as a request."""
    from engine.agents.loop.harness_delegation import explicit_request

    for text in ("hand this work to a sub-agent", "delegate this to a subagent", "use a sub-agent for this",
                 "affida questo lavoro a un sotto-agente"):
        assert explicit_request(text), text
    for text in ("what is a sub-agent?", "do not use a sub-agent", "I called my travel agent"):
        assert not explicit_request(text), text
