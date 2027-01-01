"""
POST /api/graphs/interrupt (engine/agents/recipes/graph_interrupt.py, PC-6.2): a script graph's pause as a permission
dialog of the caller's chat, with the real services. The route streams the dialog and then the decision (with the
dialog's content), the audit log keeps it (agent "graph"), the dialog is always asked (an "always allow" of the chat
never covers the next pause), a chat whose person is away holds it for the return card (no decision) and the card's
approval answers the same pause when the graph asks again, a client that goes away withdraws the dialog, another
person's chat is not reachable, an oversized state is refused.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

from engine.api.routes.integrations import agents as routes
from engine.security.auth.access_policy import Access

OWNER = Access(user=None, local=True)


def body(conversation_id: str, **values) -> routes.GraphInterruptBody:
    fields = {"conversation_id": conversation_id, "graph": "fix", "run_id": "r1", "node": "apply",
              "question": "Apply the plan?", "state": {"plan": "v1"}, "editable": ["plan"], **values}
    return routes.GraphInterruptBody(**fields)


async def stream(services, request, answer=None, content=None, read_first_only=False):
    """The route's events; `answer` decides the dialog when it appears (None: nobody answers)."""
    response = await routes.graph_interrupt(request, OWNER, services)
    events = []
    async for chunk in response.body_iterator:
        event = json.loads(chunk[len("data: "):])
        events.append(event)
        if event["type"] == "permission_request":
            if read_first_only:
                await response.body_iterator.aclose()
                return events
            if answer is not None:
                asyncio.get_running_loop().call_soon(services.permissions.resolve, event["request_id"], answer,
                                                     "user", content)
    return events


def test_the_pause_is_a_dialog_and_the_stream_ends_with_its_decision(services):
    chat = services.conversations.create_conversation()["id"]
    events = asyncio.run(stream(services, body(chat), "allow_once", {"edits": {"plan": "v2"}}))
    assert [event["type"] for event in events] == ["permission_request", "permission_resolved", "graph_decision",
                                                   "done"]
    dialog = events[0]
    assert dialog["tool"] == "graph_interrupt" and dialog["arguments"]["state"] == {"plan": "v1"}
    assert dialog["summary"] == "Graph fix: approve step apply before it runs. Apply the plan?"
    assert events[2] == {"type": "graph_decision", "allowed": True, "answered": True, "decision": "allow_once",
                         "by": "user", "content": {"edits": {"plan": "v2"}}}
    row = services.audit.list(None, tool="graph_interrupt")[0]
    assert (row["outcome"], row["agent"], row["decided_by"], row["conversation_id"]) == ("ok", "graph", "user", chat)
    assert "state" not in json.loads(row["arguments"]) and json.loads(row["arguments"])["node"] == "apply"


def test_a_refusal_and_an_always_allow_that_is_never_remembered(services):
    chat = services.conversations.create_conversation()["id"]
    refused = asyncio.run(stream(services, body(chat, when="after"), "deny", {"reason": "not now"}))
    assert refused[0]["summary"].startswith("Graph fix: review the result of step apply.")
    assert refused[2]["allowed"] is False and refused[2]["decision"] == "deny"
    assert refused[2]["content"] == {"reason": "not now"}
    assert services.audit.list(None, tool="graph_interrupt")[0]["outcome"] == "denied"
    asyncio.run(stream(services, body(chat), "allow_always"))
    services.permissions.set_full_access(chat, True)
    again = asyncio.run(stream(services, body(chat), "allow_once"))
    assert again[0]["type"] == "permission_request"        # asked again: nothing approved it silently


def test_a_person_away_holds_the_pause_and_the_return_card_answers_it(services):
    chat = services.conversations.create_conversation()["id"]
    held: list[dict] = []
    services.permissions.away.desk = type("Desk", (), {"hold_permission": lambda self, cid, item: held.append(item)})()
    services.permissions.away.set(chat, True)
    events = asyncio.run(stream(services, body(chat)))
    assert [event["type"] for event in events] == ["graph_decision", "done"]
    assert events[0]["answered"] is False and events[0]["by"] == "away" and held[0]["tool"] == "graph_interrupt"
    services.permissions.away.approve(held[0]["call"])     # the owner's click on the return card
    again = asyncio.run(stream(services, body(chat)))
    assert again[0]["allowed"] is True and again[0]["answered"] is True and again[0]["by"] == "away_batch"


def test_a_client_that_goes_away_withdraws_the_dialog(services):
    chat = services.conversations.create_conversation()["id"]

    async def scenario():
        events = await stream(services, body(chat), read_first_only=True)
        await asyncio.sleep(0.05)
        return events, services.permissions.waiting(chat)

    events, waiting = asyncio.run(scenario())
    assert events[0]["type"] == "permission_request" and waiting == []


def test_another_persons_chat_and_an_oversized_state_are_refused(services):
    other = services.conversations.create_conversation(user_id="someone-else")["id"]
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes.graph_interrupt(body(other), OWNER, services))
    assert caught.value.status_code == 404
    chat = services.conversations.create_conversation()["id"]
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes.graph_interrupt(body(chat, state={"big": "x" * 30_000}), OWNER, services))
    assert caught.value.status_code == 413
