"""
Capability denial check (engine/agents/loop/capability_check.py, agent.capability_check):

  - "non posso aprire la webcam" / "I can't change the volume" with a tool for it offered (or enable-able with
    find_tools) gets ONE step note naming the tool before the turn closes; one note per turn;
  - no note when the tool is not available to the turn (not in the registry, no computer access, a network user
    without it offered), when the tool was already called in the turn, or when the answer refuses nothing;
  - off = unchanged: with the setting off the turn makes exactly the same requests;
  - an announced delegation ("Delegazione all'agente biologo: ...") without a delegate_task call gets ONE note
    asking to call it, as a prefix-extension; none after a real call or when delegate_task is not usable.
"""

from __future__ import annotations

import pytest

from engine.agents.loop import capability_check as cc
from tests.unit.coding.verification.test_agent_loop_fixes import ChatModel, calls_of, offline_runner, run  # noqa: F401
from tests.unit.agents.strategy.test_requirements_attempts import drain


@pytest.mark.parametrize("text, expected", [
    ("Mi dispiace, non posso aprire la webcam.", ["camera"]),
    ("Non ho accesso alla tua fotocamera né al tuo schermo.", ["camera", "screen"]),
    ("I can't change the volume of your computer.", ["volume"]),
    ("I'm unable to read your CPU temperature.", ["sensors"]),
    ("Purtroppo non riesco a riprodurre musica.", ["media"]),
    ("I don’t have access to your email or your calendar.", ["email", "calendar"]),
    ("Non sono in grado di leggere i file sul tuo computer.", ["files"]),
    ("Non posso navigare su internet.", ["web"]),
])
def test_denials_are_found(text, expected):
    assert cc.denied_capabilities(text) == expected


@pytest.mark.parametrize("text", [
    "Ho aperto la webcam: vedo una scrivania.",
    "The volume is now at 40%.",
    "Non posso garantirlo. La webcam però è accesa.",      # the refusal and the keyword are in different sentences
    "Non posso rispondere con certezza, mi servono più dettagli.",
    "",
])
def test_no_denial(text):
    assert cc.denied_capabilities(text) == []


def turn(services, runner, fake, scripts, message="Apri la webcam", **options):
    from engine.agents.chat.runner import ChatTurnRequest

    async def scenario():
        cid = services.conversations.create_conversation(model="m-fixes")["id"]
        fake.scripts = list(scripts)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=message,
                                                                model="m-fixes", language="it", **options)))
        return events
    return run(scenario())


def notes(fake):
    return [str(m.get("content")) for request in fake.calls for m in request
            if str(m.get("content") or "").startswith("[System note] Your answer says you cannot")]


DENIAL = {"message": {"content": "Mi dispiace, non posso aprire la webcam."}, "done": True}
DONE = {"message": {"content": "Ecco cosa vedo."}, "done": True}


def test_offered_tool_gets_one_note_per_turn(services):
    runner, fake = offline_runner(services, [services.tools.get("look_through_camera")])
    events = turn(services, runner, fake, [DENIAL, DENIAL, DONE])
    assert events[-1]["type"] == "done"
    assert len(fake.calls) == 2                                    # one note, then the second refusal closes the turn
    assert len(notes(fake)) == 1 and "look_through_camera" in notes(fake)[0] and "find_tools" not in notes(fake)[0]


def test_enableable_tool_is_named_with_find_tools(services):
    runner, fake = offline_runner(services, [services.tools.get("find_tools"), services.tools.get("read_file")])
    volume = {"message": {"content": "I can't change the volume of your computer."}, "done": True}
    turn(services, runner, fake, [volume, DONE], message="Alza il volume")
    assert len(notes(fake)) == 1
    assert 'system_volume (enable it first: find_tools with query "system_volume")' in notes(fake)[0]


def test_no_note_without_computer_access_or_for_a_network_user(services):
    runner, fake = offline_runner(services, [services.tools.get("find_tools"), services.tools.get("read_file")])
    volume = {"message": {"content": "I can't change the volume of your computer."}, "done": True}
    turn(services, runner, fake, [volume, DONE], message="Alza il volume", computer_access=False)
    assert notes(fake) == [] and len(fake.calls) == 1
    runner, fake = offline_runner(services, [services.tools.get("find_tools"), services.tools.get("read_file")])
    turn(services, runner, fake, [volume, DONE], message="Alza il volume", restricted=True)
    assert notes(fake) == []


def test_no_note_after_the_tool_was_tried(services):
    runner, fake = offline_runner(services, [services.tools.get("look_through_camera")])
    services.vision = None                                          # the camera tool fails: a real attempt
    turn(services, runner, fake, [calls_of(("look_through_camera", {})), DENIAL, DONE])
    assert notes(fake) == []


def test_off_is_unchanged(services, frozen_clock):
    runner, fake = offline_runner(services, [services.tools.get("look_through_camera")])
    services.settings.agent.capability_check = False
    turn(services, runner, fake, [DENIAL, DONE])
    off_calls = fake.calls
    assert len(off_calls) == 1 and notes(fake) == []
    services.settings.agent.capability_check = True
    runner, fake = offline_runner(services, [services.tools.get("look_through_camera")])
    turn(services, runner, fake, [DENIAL, DONE])
    assert len(fake.calls) == 2

    def stable(request):
        return [m.get("content") for m in request if m.get("role") != "system"]
    assert stable(fake.calls[0]) == stable(off_calls[0])          # the first request does not depend on the setting


ANNOUNCED = {"message": {"content": "Delegazione all'agente biologo: analizza la sequenza e riporta i risultati."},
             "done": True}


def delegation_notes(fake):
    return [str(m.get("content")) for request in fake.calls for m in request
            if str(m.get("content") or "").startswith("[System note] Your answer announces a delegation")]


@pytest.mark.parametrize("text, expected", [
    ("Delegazione all'agente biologo: analizza la sequenza.", True),
    ("Chiedo all’agente biologo di rispondere.", True),
    ("I'll delegate this to the biology agent.", True),
    ("La delega fiscale è scaduta a marzo.", False),
    ("Il biologo direbbe che la cellula è viva.", False),
])
def test_announced_delegations_are_found(text, expected):
    assert cc.announces_delegation(text) is expected


def test_announced_delegation_gets_one_note_across_turns(services):
    services.settings.agent.agent_claim_check = False      # the legacy note (the claim check withdraws first)
    services.settings.agent.harness_delegation = "off"     # on: the user's "usa l'agente" makes CarlEgid delegate
    runner, fake = offline_runner(services, [services.tools.get("delegate_task")])
    turn(services, runner, fake, [ANNOUNCED, ANNOUNCED], message="Usa l'agente biologo")
    assert len(fake.calls) == 2 and len(delegation_notes(fake)) == 1     # one note, the second answer closes
    assert "delegate_task" in delegation_notes(fake)[0] and "find_tools" not in delegation_notes(fake)[0]
    first, second = fake.calls
    assert second[:len(first)] == first                                  # a prefix-extension (prompt cache)
    fake.calls.clear()
    turn(services, runner, fake, [DONE], message="grazie")                # the next turn: no note
    assert delegation_notes(fake) == [] and len(fake.calls) == 1


def test_no_delegation_note_after_a_real_call_or_without_the_tool(services):
    services.settings.agent.agent_claim_check = False
    runner, fake = offline_runner(services, [services.tools.get("read_file")])
    turn(services, runner, fake, [ANNOUNCED, DONE], message="Usa l'agente biologo")
    assert delegation_notes(fake) == [] and len(fake.calls) == 1
    runner, fake = offline_runner(services, [services.tools.get("delegate_task")])
    turn(services, runner, fake, [calls_of(("delegate_task", {"task": "x"})), ANNOUNCED, DONE],
         message="Usa l'agente biologo")
    assert delegation_notes(fake) == []
