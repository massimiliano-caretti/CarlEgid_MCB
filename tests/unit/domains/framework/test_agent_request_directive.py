"""
How delegate_task is shown to the model (engine/tools/orchestration/delegation.py) and the directive turn note for an
explicit agent request (engine/domains/framework/on_demand.py, agent.agent_request_directive).

  - the delegate_task / delegate_parallel schemas: one static text (the `agent` argument is an exact agent name, a
    literal example call), byte-identical in every turn of every chat;
  - the user explicitly asks for an agent ("usa l'agente di matematica", "@physics"): the agents section says to call
    delegate_task with that agent now; any other offer keeps the soft line; every agents section ends with a call;
  - the claim check's note shows the same literal call;
  - a turn without agents is byte-identical with the setting on and off; off = the notes as before.
"""

from __future__ import annotations

import json

from engine.domains.framework import on_demand
from engine.domains.framework.on_demand import CALL_EXAMPLE, DIRECTIVE_LINE, Decision, Offer, turn_note
from engine.tools.orchestration.delegation import AGENT_PROPERTY, DelegateParallelTool, DelegateTaskTool
from tests.unit.agents.loop.test_loop_agent_claim import LIVE, PLAIN, REQUEST, _chat, _claim_notes, _turn, answer
from tests.unit.domains.framework.test_framework_on_demand import _requests

TASK_DESCRIPTION = (
    'Hands a task to an agent that carries it out with its own tools and returns a report. Example: '
    'delegate_task({"agent": "mathematics", "task": "..."})'
)
AGENT_DESCRIPTION = "Agent: coder, researcher, documents, media, computer, email, or one under \"Agents available\""      # explorer gone (D49)
EXPLICIT = "usa l'agente di matematica per gli autovalori della matrice [[1,0,2],[0,3,0],[2,0,1]]"
UNRELATED = "grazie, va bene così"


def _offer(name, reason):
    return Offer(name, "domain", reason, "x", summary=f"{name} things")


def _old_note(decision):
    """The section as it was before the directive (the setting off must give exactly this)."""
    lines = "\n".join(f"- {o.name}: {o.summary}" for o in decision.offered)
    text = ("## Agents available for this request (delegate_task)\nThese agents fit this request; delegate to one of "
            "them with delegate_task (a complete, self-contained task) when the request needs its expertise or its "
            "tools, otherwise answer as usual.\n" + lines)
    asked = [o.name for o in decision.offered if o.reason in (on_demand.R_MENTION, on_demand.R_NAMED)]
    if asked:
        text += "\n" + " ".join(f'The user asked for the "{name}" agent: delegate this request to it.' for name in asked)
    return text


# --------------------------------------------------------------------------- #
# The schema (static, the same in every turn)
# --------------------------------------------------------------------------- #

def test_schema_text_is_static_and_names_the_agent_argument():
    task = DelegateTaskTool().schema()
    assert task == DelegateTaskTool().schema()                                   # nothing per instance / per turn
    function = task["function"]
    assert function["description"] == TASK_DESCRIPTION
    assert function["parameters"]["properties"]["agent"] == {"type": "string", "description": AGENT_DESCRIPTION}
    assert "enum" not in function["parameters"]["properties"]["agent"]
    items = DelegateParallelTool().schema()["function"]["parameters"]["properties"]["tasks"]["items"]
    assert items["properties"]["agent"] is AGENT_PROPERTY or items["properties"]["agent"] == AGENT_PROPERTY


def test_schemas_identical_across_turns_and_chats(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    schemas = []
    for message in (EXPLICIT, REQUEST, UNRELATED):
        start = len(seen)
        _turn(runner, fake, chat, message, [answer(PLAIN)])
        schemas += [item["schemas"] for item in _requests(seen, start)]
    other = services.conversations.create_conversation(model=chat.get("model"))
    start = len(seen)
    _turn(runner, fake, other, EXPLICIT, [answer(PLAIN)])
    schemas += [item["schemas"] for item in _requests(seen, start)]
    assert len(set(schemas)) == 1
    assert json.dumps(TASK_DESCRIPTION)[1:-1] in schemas[0]


# --------------------------------------------------------------------------- #
# The turn-note section
# --------------------------------------------------------------------------- #

def test_directive_only_for_explicit_requests_and_mentions():
    trigger = Decision([_offer("mathematics", on_demand.R_TRIGGER)])
    named = Decision([_offer("mathematics", on_demand.R_NAMED), _offer("physics", on_demand.R_TRIGGER)])
    mention = Decision([_offer("physics", on_demand.R_MENTION)])

    soft = turn_note(trigger, directive=True, explicit=False)
    assert "do not answer yourself first" not in soft
    assert soft == _old_note(trigger) + "\n" + CALL_EXAMPLE.format(name="mathematics")
    assert soft.endswith('Call: delegate_task({"agent": "mathematics", "task": "..."})')

    asked = turn_note(trigger, directive=True, explicit=True)                    # "usa un agente": the top offer
    assert DIRECTIVE_LINE.format(name="mathematics") in asked

    words = turn_note(named, directive=True, explicit=True)
    assert DIRECTIVE_LINE.format(name="mathematics") in words and "delegate this request to it" not in words
    assert words.endswith(CALL_EXAMPLE.format(name="mathematics"))
    # Named in words without an explicit request ("cosa ne pensa l'agente di matematica?"): the soft line as before
    assert "do not answer yourself first" not in turn_note(named, directive=True, explicit=False)

    assert DIRECTIVE_LINE.format(name="physics") in turn_note(mention, directive=True)   # a mention is explicit

    two = Decision([_offer("chemistry", on_demand.R_NAMED), _offer("biology", on_demand.R_NAMED)])
    both = turn_note(two, directive=True, explicit=True)
    assert 'agent="chemistry" / "biology"' in both and "delegate_parallel" in both


def test_directive_off_is_the_section_as_before():
    for decision in (Decision([_offer("mathematics", on_demand.R_TRIGGER)]),
                     Decision([_offer("mathematics", on_demand.R_NAMED)]),
                     Decision([_offer("physics", on_demand.R_MENTION)])):
        assert turn_note(decision) == turn_note(decision, directive=False, explicit=True) == _old_note(decision)
    assert turn_note(Decision(), directive=True, explicit=True) == ""


def test_explicit_detector_reads_requests_not_questions():
    from engine.agents.loop.harness_delegation import explicit_request

    assert explicit_request(EXPLICIT) and explicit_request("ask the physics agent about this")
    assert explicit_request("@physics quanto vale g?", frozenset({"physics"}))
    assert not explicit_request("quanto fa 2+2?") and not explicit_request("cosa sono gli agenti?")


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model)
# --------------------------------------------------------------------------- #

def _everything(item):
    return json.dumps(item["messages"], ensure_ascii=False)


def test_chat_explicit_request_gets_the_directive_other_turns_do_not(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, EXPLICIT, [answer(PLAIN)])
    explicit = _everything(_requests(seen, start)[0])
    assert 'call delegate_task with agent=\\"mathematics\\"' in explicit
    assert 'Call: delegate_task({\\"agent\\": \\"mathematics\\", \\"task\\": \\"...\\"})' in explicit

    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(PLAIN)])                           # offered, not asked for
    # this turn's own note (the first turn's message, with its directive, may still be in the history)
    offered = json.dumps([m for m in _requests(seen, start)[0]["messages"]
                          if m["role"] == "user" and REQUEST in str(m["content"])][-1], ensure_ascii=False)
    assert "- mathematics:" in offered and "do not answer yourself first" not in offered
    assert 'Call: delegate_task({\\"agent\\": \\"mathematics\\"' in offered


def test_chat_turn_without_agents_is_byte_identical_on_and_off(services, tmp_path, monkeypatch, frozen_clock):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, UNRELATED, [answer("Prego!")])
    on = _requests(seen, start)[0]
    assert "Agents available" not in _everything(on)

    services.settings.agent.agent_request_directive = False
    other = services.conversations.create_conversation(model=chat.get("model"))
    start = len(seen)
    _turn(runner, fake, other, UNRELATED, [answer("Prego!")])
    off = _requests(seen, start)[0]
    assert off["schemas"] == on["schemas"]
    assert _everything(off).replace(other["id"], "<chat>") == _everything(on).replace(chat["id"], "<chat>")


def test_chat_directive_off_keeps_the_old_note(services, tmp_path, monkeypatch):
    services.settings.agent.agent_request_directive = False
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, EXPLICIT, [answer(PLAIN)])
    text = _everything(_requests(seen, start)[0])
    assert "- mathematics:" in text and "do not answer yourself first" not in text and "Call: delegate_task" not in text


def test_claim_note_shows_the_call_and_off_does_not(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(PLAIN)])
    notes = _claim_notes(seen, start)
    assert len(notes) == 1 and 'Call: delegate_task({"agent": "mathematics", "task": "..."})' in notes[0]

    services.settings.agent.agent_request_directive = False
    runner, fake, seen, chat = _chat(services, tmp_path / "off", monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(LIVE), answer(PLAIN)])
    notes = _claim_notes(seen, start)
    assert len(notes) == 1 and "Call: delegate_task(" not in notes[0]
