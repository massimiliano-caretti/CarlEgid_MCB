"""
A rule offered as an automatic check (SG-5, engine/memory/rule_hooks/offers.py) and the routes of the memory panel:

  - "from now on never ..." saved by the learner: the card goes with the turn's answer, nothing is installed yet; a
    rule code cannot check gets no card;
  - an implicit rule proposal confirmed: the answer carries the next card (hook_offer);
  - the card confirmed installs the hook; a "run" hook needs the user's command (typed, never guessed) and the owner;
  - GET /api/rule-hooks says for every rule its hook, what it would enforce or why it stays a sentence; switch, remove;
    deleting the rule's memory removes its hook.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from engine.memory.correction_learner import CorrectionLearner, feedback_content
from engine.memory.proposals import PENDING, proposal_store
from engine.memory.rule_hooks.offers import KIND_RULE_HOOK, RuleHookError, install, offer
from engine.memory.rule_hooks.store import rule_hook_store
from tests.unit.memory.test_rule_generalise import answer, scripted
from tests.unit.security.permissions.test_guard_and_learning import offline_embeddings


def hook_cards(services) -> list[dict]:
    return proposal_store(services).list(None, PENDING, KIND_RULE_HOOK)


def turn(services, learner: CorrectionLearner, user_text: str) -> list:
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        cid = services.conversations.create_conversation(user_id=None)["id"]
        services.conversations.add_message(cid, "user", user_text)
        await learner.before_turn(cid, user_text, emit, None, True)
        services.conversations.add_message(cid, "assistant", "Ok, lo salvo come regola.")
        await learner.after_turn(cid, user_text, "Ok, lo salvo come regola.", emit, None, None, None, "", jobs.append)
        for job in jobs:
            await job
        return cid

    cid = asyncio.run(scenario())
    return events, services.conversations.list_messages(cid)


def test_a_rule_said_in_the_chat_is_offered_as_a_check_never_installed(services):
    learner, _ = scripted(services, [answer("Non fare mai git push senza chiedermelo.")])
    events, messages = turn(services, learner, "D'ora in poi non fare mai git push senza chiedermelo")
    (card,) = hook_cards(services)
    assert card["spec"]["rules"][0] == "Bash(git push:*)" and card["spec"]["effect"] == "ask"
    attached = [a for a in messages[-1].get("attachments") or [] if a.get("proposal_kind") == KIND_RULE_HOOK]
    assert attached and attached[0]["proposal_id"] == card["id"]               # with this turn's answer
    assert any(e.type == "attachment" for e in events)
    assert rule_hook_store(services).list(None) == []                          # nothing installed without the OK


def test_a_rule_code_cannot_check_gets_no_card(services):
    learner, _ = scripted(services, [answer("Rispondi sempre in italiano.")])
    turn(services, learner, "D'ora in poi rispondi sempre in italiano")
    assert hook_cards(services) == []


def save_rule(services, rule: str) -> dict:
    offline_embeddings(services)
    return asyncio.run(services.long_term_memory.save(content=feedback_content(rule), description=rule,
                                                      memory_type="feedback", user_id=None))


def test_a_run_hook_needs_the_users_command_and_the_owner(services):
    memory = save_rule(services, "Every time you create a file in src/, run the tests.")
    card = offer(services, memory, None, None)
    assert card["spec"]["kind"] == "run" and card["spec"]["command"] == ""
    assert offer(services, memory, None, None)["id"] == card["id"]            # one card per rule
    with pytest.raises(RuleHookError):
        install(services, card["id"], None, "pytest -q", restricted=True)     # a network user: never a command
    with pytest.raises(RuleHookError):
        install(services, card["id"], None, "  ", restricted=False)           # no command typed: nothing installed
    _, hook = install(services, card["id"], None, "pytest -q", restricted=False)
    assert hook["spec"]["command"] == "pytest -q" and hook["spec"]["folder"] == "src/"
    assert offer(services, memory, None, None) is None                        # already enforced: no new card
    with pytest.raises(RuleHookError):
        install(services, card["id"], None, "pytest -q", restricted=False)    # a second click: one hook only


def test_the_panel_routes(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:      # the owner, from this computer
        services = client.app.state.services
        guard = save_rule(services, "Never run git push without asking.")
        sentence = save_rule(services, "Always answer in Italian.")
        states = client.get("/api/rule-hooks").json()
        by_memory = {rule["memory_id"]: rule for rule in states["rules"]}
        assert by_memory[guard["id"]]["spec"]["target"] == "git push"
        assert by_memory[sentence["id"]] == {"memory_id": sentence["id"], "spec": None, "reason": "about_answers"}
        refused = client.post("/api/rule-hooks/offer", json={"memory_id": sentence["id"]})
        assert refused.status_code == 409
        card = client.post("/api/rule-hooks/offer", json={"memory_id": guard["id"]}).json()
        confirmed = client.post(f"/api/proposals/{card['id']}/confirm", json={"text": None})
        assert confirmed.status_code == 200, confirmed.text
        hook = confirmed.json()["hook"]
        assert client.get("/api/rule-hooks").json()["hooks"][0]["id"] == hook["id"]
        switched = client.patch(f"/api/rule-hooks/{hook['id']}", json={"enabled": False}).json()
        assert switched["enabled"] is False
        assert client.patch("/api/rule-hooks/nope", json={"enabled": True}).status_code == 404
        assert client.delete(f"/api/memory/{guard['id']}").json() == {"deleted": True}
        assert rule_hook_store(services).get(hook["id"]) is None              # the rule's hook went with it
        other = save_rule(services, "Never write to the folder `data`.")
        card = client.post("/api/rule-hooks/offer", json={"memory_id": other["id"]}).json()
        hook = client.post(f"/api/proposals/{card['id']}/confirm", json={}).json()["hook"]
        assert client.delete(f"/api/rule-hooks/{hook['id']}").json() == {"deleted": True}
        assert client.get("/api/rule-hooks").json()["hooks"] == []


def test_an_implicit_rule_confirmed_carries_the_next_card(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        offline_embeddings(services)
        rule = proposal_store(services).create("rule", None, None, "Never use sudo.")
        answer_body = client.post(f"/api/proposals/{rule['id']}/confirm", json={"text": None}).json()
        assert answer_body["hook_offer"]["kind"] == KIND_RULE_HOOK
        assert answer_body["hook_offer"]["spec"]["rules"] == ["Bash(sudo:*)"]
        plain = proposal_store(services).create("rule", None, None, "Be kind to the reader.")
        assert client.post(f"/api/proposals/{plain['id']}/confirm", json={}).json()["hook_offer"] is None
