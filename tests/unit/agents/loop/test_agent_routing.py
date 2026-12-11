"""
Choosing the agents of a turn (engine/domains/framework/agent_names.py, on_demand.py, specialist_runner.py,
loop/self_numbers.py), found live: asked "chiedi all'agente bioinformatico cosa ne pensa", a small model got three
unrelated agents offered, the bioinformatics playbook dropped, tried "bioinformatician" and "bioinformatico" (both
unknown) and fell back to a generic agent; meanwhile it said "la mia CPU è a 98°C" without reading any sensor.

  - an agent named in words is offered first ("agente bioinformatico", "agenti di chimica e biologia"), never a
    person ("agente di viaggio") nor a vague "un agente";
  - the request's scientific topic offers its agent (FTIR -> chemistry);
  - a message that only asks for an agent is read with the chat's earlier messages; an unrelated turn is unchanged;
  - delegate_task reads a near name as the one agent it means, and an unknown name lists the domain agents too;
  - a number about itself the turn never read gets ONE step note (a prefix-extension); a number the turn read does not.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.domains.framework import agent_names
from engine.domains.framework import registry
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.coding.verification.test_agent_loop_fixes import ChatModel, offline_runner, run  # noqa: F401
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _select_with_delegation, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL

KEPT = {"bioinformatics", "chemistry", "biology"}


def _agents():
    return [(a.name, agent_names.vocabulary(a.name, a.label, a.triggers)) for a in registry.all_agents()]


def test_agents_named_in_words():
    agents = _agents()
    assert agent_names.named_in("allora chiedi al l agente bioinformatico cosa ne pensa", agents) == ["bioinformatics"]
    assert agent_names.named_in("usa gli agenti di chimica, fisica e biologia", agents) == \
        ["chemistry", "physics", "biology"]
    assert agent_names.named_in("chiedi all’agente di chimica e a quello di biologia", agents) == \
        ["chemistry", "biology"]
    assert agent_names.named_in("ask the chemistry agent", agents) == ["chemistry"]
    assert agent_names.named_in("Frag den Chemie-Experten", agents) == ["chemistry"]
    # Live 2026-11-14: "specifico" matched the analyst's trigger "specificities"; the qualifiers are skipped
    assert agent_names.named_in("voglio che usi l'agente specifico per il totocalcio e mi compili una schedina",
                                agents) == ["football"]
    assert agent_names.named_in("usa l'agente del calcio", agents) == ["football"]
    assert agent_names.named_in("ask the right agent for chemistry", agents) == ["chemistry"]
    assert agent_names.named_in("chiedi all'agente giusto, quello di biologia", agents) == ["biology"]
    assert agent_names.named_in("usa il tuo agente specializzato", agents) == []
    for vague in ("usa un agente per questo", "l'agente che hai usato prima", "ho chiamato l'agente di viaggio",
                  "c'era un agente di sicurezza all'ingresso", "ho sentito un agente immobiliare",
                  "fa l'agente di commercio", "tra di noi c'è chimica"):
        assert agent_names.named_in(vague, agents) == [], vague


def test_near_names_mean_one_agent_or_none():
    agents = _agents()
    for near, meant in (("bioinformatician", "bioinformatics"), ("bioinformatico", "bioinformatics"),
                        ("chimico", "chemistry"), ("biologist", "biology"), ("physicist", "physics")):
        assert agent_names.closest(near, agents) == meant
    assert agent_names.closest("coder2", agents) is None and agent_names.closest("", agents) is None


def _services_for_decide():
    async def embed(model, texts):
        return [[1.0, 0.0] for _ in texts]
    return SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                           ollama=SimpleNamespace(embed=embed))


def test_named_and_topic_offers_come_first():
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = registry.candidates(settings, restricted=False)
    decision = asyncio.run(decide(_services_for_decide(), candidates, "chiedi all'agente bioinformatico cosa ne pensa",
                                  topics=["ftir"]))
    assert [(o.name, o.reason) for o in decision.offered[:2]] == [("bioinformatics", "named"), ("chemistry", "topic")]
    # an @mention stays the only offer of the turn, whatever else the message names
    decision = asyncio.run(decide(_services_for_decide(), candidates,
                                  "@chemistry chiedi anche all'agente bioinformatico", topics=["histology"]))
    assert [(o.name, o.reason) for o in decision.offered] == [("chemistry", "mention")]


def _chat_setup(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - KEPT)
    services.tool_selector.select = _select_with_delegation(services)
    return runner, fake, seen


def _note_of(seen, start):
    from engine.llm.context.context_builder import TURN_NOTE_LABEL
    request = _requests(seen, start)[0]
    return "\n".join(str(m.get("content") or "") for m in request["messages"]
                     if m.get("role") == "user" and TURN_NOTE_LABEL in str(m.get("content") or ""))


def test_through_the_chat_named_context_and_unrelated_turns(services, tmp_path, monkeypatch):
    runner, fake, seen = _chat_setup(services, tmp_path, monkeypatch)
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, "Sto costruendo un classificatore di polimeri su spettri FTIR di campioni di plastica")
    start = len(seen)
    _turn(runner, fake, chat, "allora chiedi all'agente bioinformatico cosa ne pensa")
    named = _requests(seen, start)[0]
    assert _enum(named)[0] == "bioinformatics"
    # An explicit request: the directive line (agent.agent_request_directive) with a literal call
    assert 'call delegate_task with agent="bioinformatics"' in _note_of(seen, start)
    assert 'delegate_task({"agent": "bioinformatics", "task": "..."})' in _note_of(seen, start)
    start = len(seen)
    _turn(runner, fake, chat, "chiedi all'agente cosa ne pensa")                 # the topic is in the earlier message
    assert "chemistry" in _enum(_requests(seen, start)[0])
    start = len(seen)
    _turn(runner, fake, chat, "grazie, va bene così")
    plain = _requests(seen, start)[0]
    assert _enum(plain) == [] and plain["schemas"] == named["schemas"]          # the tool schemas never change


def test_delegate_task_reads_a_near_name(services, tmp_path, monkeypatch):
    from engine.agents.specialists import specialist_runner

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - KEPT)
    context = SimpleNamespace(services=services, restricted=False, user_id=None)
    assert specialist_runner.near_agent("bioinformatician", context) == "bioinformatics"
    assert specialist_runner.near_agent("physicist", context) is None                       # turned off here
    listed = specialist_runner.available_agents(context)
    assert "researcher" in listed and "bioinformatics" in listed and "physics" not in listed

    ran = []
    original = specialist_runner.run_specialist_outcome

    async def spy(agent, task, ctx, isolation=None, accept=False):
        ran.append(agent)
        if agent == "bioinformatics":
            return specialist_runner.SpecialistOutcome(agent, "done")
        return await original(agent, task, ctx, isolation, accept)

    monkeypatch.setattr(specialist_runner, "run_specialist_outcome", spy)
    tool_context = SimpleNamespace(services=services, restricted=False, user_id=None, computer_access=True,
                                   project_root=None)
    outcome = asyncio.run(original("bioinformatico", "x", tool_context))
    assert ran == ["bioinformatics"] and outcome.agent == "bioinformatics"


# --------------------------------------------------------------------------- #
# Numbers about itself
# --------------------------------------------------------------------------- #

def test_claims_about_itself_only():
    from engine.agents.loop import self_numbers

    assert self_numbers.claimed("La mia CPU sta arrivando a 98°C e mi sento ansioso.") == ["98°C"]
    assert self_numbers.claimed("Il mio contesto è pieno al 90-95%.") == ["90-95%"]
    for other in ("In questo contesto, mi sembra che il 70% dei campioni sia sano.",
                  "Il campione è stato scaldato a 80°C.", "La CPU del tuo server è a 90°C."):
        assert self_numbers.claimed(other) == [], other
    assert self_numbers.unread("La mia CPU è a 80°C, la mia GPU a 72 °C", ["CPU Package 79.6 °C"]) == ["72 °C"]


def test_the_turn_notes_clock_and_date_are_no_reading():
    """Review 2026-10-29: at 14:35 on 29/10/2026 an invented "35°C" or "29°C" looked known through the turn note."""
    from types import SimpleNamespace

    from engine.agents.loop import self_numbers

    loop = SimpleNamespace(echo_request="come stai?", tool_outputs=[],
                           _turn_note="Ora: 14:35, 29/10/2026 (2026-10-29). CPU Package 61 °C.")
    known = self_numbers._known(loop)
    assert self_numbers.unread("La mia CPU è a 35°C.", known) == ["35°C"]
    assert self_numbers.unread("La mia CPU è a 29°C.", known) == ["29°C"]
    assert self_numbers.unread("La mia CPU è a 61°C.", known) == []           # the note's own reading still counts


HOT = {"message": {"content": "La mia CPU è a 98°C, ma procedo con la tua richiesta."}, "done": True}
FINE = {"message": {"content": "Procedo con la tua richiesta."}, "done": True}


def _number_notes(fake):
    return [str(m.get("content")) for request in fake.calls for m in request
            if str(m.get("content") or "").startswith("[System note] Your answer states")]


def test_an_unread_number_gets_one_note_then_the_turn_closes(services):
    runner, fake = offline_runner(services, [services.tools.get("hardware_sensors")])
    from tests.unit.agents.loop.test_loop_capability_check import turn
    turn(services, runner, fake, [HOT, HOT], message="come stai?")
    assert len(fake.calls) == 2 and len(_number_notes(fake)) == 1
    assert '"98°C"' in _number_notes(fake)[0] and "hardware_sensors" in _number_notes(fake)[0]
    first, second = fake.calls
    assert second[:len(first)] == first                                      # a prefix-extension (prompt cache)
    fake.calls.clear()
    turn(services, runner, fake, [FINE], message="ok grazie")
    assert _number_notes(fake) == [] and len(fake.calls) == 1


def test_a_number_the_turn_read_or_the_person_wrote_is_fine(services):
    runner, fake = offline_runner(services, [services.tools.get("hardware_sensors")])
    from tests.unit.agents.loop.test_loop_capability_check import turn
    turn(services, runner, fake, [HOT], message="la tua CPU era a 98°C prima, come va?")
    assert _number_notes(fake) == [] and len(fake.calls) == 1
    services.settings.agent.capability_check = False
    runner, fake = offline_runner(services, [services.tools.get("hardware_sensors")])
    turn(services, runner, fake, [HOT, FINE], message="come stai?")
    assert _number_notes(fake) == [] and len(fake.calls) == 1                # off: unchanged


# --------------------------------------------------------------------------- #
# Work announced but not done, in a turn that offers agents
# --------------------------------------------------------------------------- #

LIVE = ("Tieni buono che la delega al music agent non è ancora partita. Provo subito a chiamarlo per creare la tua "
        "musica strumentale. Procedo a comporre il tuo pezzo!")


def test_announced_work_is_read():
    from engine.agents.loop import capability_check as cc

    assert cc.announces_delegation(LIVE)
    assert cc.announced_work("Procedo a comporre il tuo pezzo!") == "Procedo a comporre"
    assert cc.announced_work("I'll generate the track now.") == "I'll generate"
    assert cc.announced_work("Il DNA è una molecola a doppia elica.") == ""


def _work_notes(seen, start):
    return [str(m.get("content")) for item in _requests(seen, start) for m in item["messages"]
            if str(m.get("content") or "").startswith("[System note] Your answer says the work is starting")]


def test_announced_work_in_a_turn_with_offers_gets_one_note(services, tmp_path, monkeypatch):
    runner, fake, seen = _chat_setup(services, tmp_path, monkeypatch)
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    announce = {"message": {"content": "Procedo a calcolare le bande degli spettri FTIR!"}, "done": True}
    _turn(runner, fake, chat, "analizza gli spettri FTIR dei campioni di plastica", scripts=[announce, announce])
    requests = _requests(seen, start)
    assert len(requests) == 2 and len(_work_notes(seen, start)) == 1
    assert "chemistry" in _work_notes(seen, start)[0] and "delegate_task" in _work_notes(seen, start)[0]
    first, second = (json.dumps(item["messages"], ensure_ascii=False) for item in requests)
    assert second.startswith(first[:-1])                                     # a prefix-extension
    start = len(seen)                                                        # no offers: an announcement is fine
    later = {"message": {"content": "Procedo a riassumere: tutto chiaro, alla prossima!"}, "done": True}
    _turn(runner, fake, chat, "grazie, va bene così", scripts=[later])
    assert len(_requests(seen, start)) == 1                                 # answered at once: no note added
