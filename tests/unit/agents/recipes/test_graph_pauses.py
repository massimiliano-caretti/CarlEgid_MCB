"""
A script graph's pause in the web interface (engine/agents/recipes/graph_pauses.py, PC-6.2), with the real services:
while its dialog waits it is listed by GET /api/graphs/pending (the caller's own pauses only, with the JSON Schemas of
its editable keys) and one bell notice says so (in the interface only: nothing pushed to the devices); both go when
the dialog is answered, expires or is withdrawn. A notice left by a stopped engine is removed at the first use.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from engine.agents.recipes import graph_interrupt, graph_pauses
from engine.api.routes.integrations import agents as routes
from engine.assistant.scheduler.task_store import TaskStore
from engine.security.auth.access_policy import Access
from engine.security.permissions import permission_manager
from tests.unit.agents.recipes.test_graph_interrupt import OWNER, body

TYPES = {"plan": {"type": "string"}, "tries": {"type": "integer"}, "secret": {"type": "string"}}


@pytest.fixture(autouse=True)
def bell(services):
    """The scheduler's notification store (the engine makes the scheduler at start-up)."""
    services.scheduler = SimpleNamespace(tasks=TaskStore(services.database))


def notices(services) -> list[dict]:
    return [item for item in services.scheduler.tasks.notifications(None) if item["title_key"] == graph_pauses.NOTICE_TITLE]


async def listed(services, access: Access = OWNER) -> list[dict]:
    return (await routes.graph_pauses(access, services))["pauses"]


async def run_pause(services, request, on_dialog):
    """The route's events; `on_dialog(event)` runs (awaited) when the dialog appears, while it waits."""
    response = await routes.graph_interrupt(request, OWNER, services)
    events = []
    async for chunk in response.body_iterator:
        event = json.loads(chunk[len("data: "):])
        events.append(event)
        if event["type"] == "permission_request" and await on_dialog(event) == "withdraw":
            await response.body_iterator.aclose()
            break
    return events


def test_a_waiting_pause_is_listed_with_its_notice_and_both_go_when_it_is_answered(services):
    chat = services.conversations.create_conversation()["id"]
    pushed: list = []
    services.scheduler.tasks.on_notify = lambda *args: pushed.append(args)
    seen: dict = {}

    async def while_waiting(event):
        seen["pauses"], seen["notices"] = await listed(services), notices(services)
        seen["other"] = await listed(services, Access(user={"id": "someone-else", "role": "user"}, local=False))
        services.permissions.resolve(event["request_id"], "allow_once", "user", {"edits": {"plan": "v2"}})

    request = body(chat, editable=["plan", "tries"], state={"plan": "v1", "tries": 1}, types=TYPES)
    events = asyncio.run(run_pause(services, request, while_waiting))

    pause = seen["pauses"][0]
    assert len(seen["pauses"]) == 1 and seen["other"] == []
    assert (pause["request_id"], pause["conversation_id"], pause["graph"], pause["node"], pause["when"]) == (
        events[0]["request_id"], chat, "fix", "apply", "before")
    assert pause["state"] == {"plan": "v1", "tries": 1} and pause["editable"] == ["plan", "tries"]
    assert pause["types"] == {"plan": {"type": "string"}, "tries": {"type": "integer"}}   # only the editable keys
    assert 590 < pause["expires_in_s"] <= permission_manager.PERMISSION_TIMEOUT_S and pause["chat_title"]
    notice = seen["notices"][0]
    assert len(seen["notices"]) == 1 and notice["conversation_id"] == chat and notice["read"] is False
    assert notice["title_params"] == {"graph": "fix"} and notice["body_key"].startswith("Graph {graph}: approve step")
    assert pushed == []                                    # in the interface only: a push cannot be taken back
    assert events[-2]["content"] == {"edits": {"plan": "v2"}} and events[-2]["allowed"] is True
    assert asyncio.run(listed(services)) == [] and notices(services) == []


def test_a_withdrawn_or_expired_pause_leaves_the_list_and_the_bell(services, monkeypatch):
    chat = services.conversations.create_conversation()["id"]
    counts: list = []

    async def withdraw(event):
        counts.append((len(await listed(services)), len(notices(services))))
        return "withdraw"                                  # the script went away

    async def scenario():
        await run_pause(services, body(chat), withdraw)
        await asyncio.sleep(0.05)
        return await listed(services), notices(services)

    assert asyncio.run(scenario()) == ([], []) and counts == [(1, 1)]

    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.05)

    async def nobody(event):
        counts.append((len(await listed(services)), len(notices(services))))

    events = asyncio.run(run_pause(services, body(chat), nobody))
    assert events[-2]["answered"] is False and events[-2]["by"] == "expired" and counts[-1] == (1, 1)
    assert asyncio.run(listed(services)) == [] and notices(services) == []


def test_a_notice_left_by_a_stopped_engine_is_removed_at_the_first_use(services, monkeypatch):
    chat = services.conversations.create_conversation()["id"]
    tasks = services.scheduler.tasks
    tasks.notify(None, graph_pauses.notice_title("old"), "left behind", chat, push=False, coalesce=False)
    tasks.notify(None, "Something else", "kept", chat, push=False)
    monkeypatch.setattr(graph_pauses, "_swept", type(graph_pauses._swept)())     # a new engine process
    assert len(notices(services)) == 1
    assert asyncio.run(listed(services)) == [] and notices(services) == []
    assert [item["body"] for item in tasks.notifications(None)] == ["kept"]
    assert graph_pauses.notice_title("x").key == graph_pauses.NOTICE_TITLE


def test_types_are_bounded_and_never_audited(services):
    chat = services.conversations.create_conversation()["id"]
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes.graph_interrupt(body(chat, types={"plan": {"enum": ["x" * 30_000]}}), OWNER, services))
    assert caught.value.status_code == 413
    arguments = graph_interrupt.dialog_arguments("g", "r", "n", "before", "", {}, ["plan"], TYPES)
    assert arguments["types"] == {"plan": {"type": "string"}}
    assert "types" not in graph_interrupt.dialog_arguments("g", "r", "n", "before", "", {}, [], TYPES)

    async def answer(event):
        services.permissions.resolve(event["request_id"], "deny", "user", {"reason": "no"})

    asyncio.run(run_pause(services, body(chat, types=TYPES), answer))
    shown = json.loads(services.audit.list(None, tool="graph_interrupt")[0]["arguments"])
    assert "types" not in shown and "state" not in shown


def test_notify_returns_the_id_and_coalesces_only_when_asked(services):
    tasks = services.scheduler.tasks
    first = tasks.notify(None, graph_pauses.notice_title("g"), "a", None, push=False, coalesce=False)
    second = tasks.notify(None, graph_pauses.notice_title("g"), "b", None, push=False, coalesce=False)
    assert first != second and len(notices(services)) == 2
    assert tasks.notify(None, graph_pauses.notice_title("g"), "c", None, push=False) in (first, second)
    tasks.delete_notification(first)
    assert [item["id"] for item in notices(services)] == [second]
