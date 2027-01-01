"""After a dialog nobody answered, the next ones of the chat wait less, until a sign of the person
(engine/security/permissions/answer_wait.py). Three unanswered dialogs were half an hour of waiting."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.agents.away.turn import user_wrote
from engine.security.permissions import answer_wait, permission_manager
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENIED, PermissionManager

FULL, SHORT = 0.6, 0.05


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", FULL)
    monkeypatch.setattr(answer_wait, "AWAY_WAIT_S", SHORT)
    return PermissionManager({"run_shell": "ask"})


async def _quiet(event):
    return None


async def _ask(manager, chat="c", tool="run_shell", answer=None):
    """(allowed, report, seconds waited)"""
    async def emit(event):
        if answer and event.type == "permission_request":
            manager.resolve(event.data["request_id"], answer)
    report, start = {}, time.monotonic()
    allowed = await manager.request(chat, tool, {"command": "ls"}, "ls", emit, always_ask=True, report=report)
    return allowed, report, time.monotonic() - start


def test_the_second_unanswered_dialog_waits_less_and_is_still_refused(manager):
    async def scenario():
        first, second = await _ask(manager), await _ask(manager)
        assert first[2] >= FULL * 0.9 and second[2] < FULL * 0.9
        for allowed, report, _ in (first, second):
            assert allowed is False and report["by"] == "expired" and report["answered"] is False
        assert manager.answers.seconds("another", "run_shell", FULL) == FULL          # the other chats: as before
    asyncio.run(scenario())


def test_a_sign_of_the_person_gives_the_whole_time_back(manager):
    async def scenario():
        async def silent():
            await _ask(manager)
            assert manager.answers.seconds("c", "run_shell", FULL) == SHORT
        await silent()
        assert (await _ask(manager, answer=ALLOW_ONCE))[0] is True                    # an answer
        assert manager.answers.seconds("c", "run_shell", FULL) == FULL
        await silent()
        manager.begin_turn("c")                                                       # a new turn
        assert manager.answers.seconds("c", "run_shell", FULL) == FULL
        await silent()
        user_wrote(SimpleNamespace(permissions=manager), "c", None, "sono qui")       # a message while it works
        assert manager.answers.seconds("c", "run_shell", FULL) == FULL
    asyncio.run(scenario())


def test_a_destructive_confirmation_follows_the_same_wait(manager):
    async def scenario():
        await _ask(manager)
        start = time.monotonic()
        outcome = await manager.confirm_destructive("c", "delete_file", {"path": "x"}, "x", {}, _quiet)
        assert outcome == DENIED and time.monotonic() - start < FULL * 0.9
        assert not manager.waiting("c")
    asyncio.run(scenario())


def test_a_pause_made_for_a_person_keeps_its_whole_time(manager):
    asyncio.run(_ask(manager))
    assert manager.answers.seconds("c", "graph_interrupt", FULL) == FULL


def test_a_stopped_chat_leaves_nothing_pending(manager):
    async def scenario():
        task = asyncio.create_task(_ask(manager))
        await asyncio.sleep(0.05)
        manager.cancel_conversation("c")
        allowed, report, _ = await task
        assert allowed is False and report["by"] == "stopped" and not manager.waiting("c")
        task = asyncio.create_task(_ask(manager))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not manager.waiting("c")
    asyncio.run(scenario())
