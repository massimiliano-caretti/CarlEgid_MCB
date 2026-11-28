"""/api/chat-active/all (owner only): every user's running turns, the check before a restart (2026-11-08: the plain
/chat-active asked without a session saw none of the owner's turns)."""

import asyncio

from engine.api.routes.chat import chat as route


class Runner:
    def __init__(self):
        self.asked = []

    def active_conversations(self, user_id=None, all_users=True):
        self.asked.append((user_id, all_users))
        return ["owner-chat", "other-chat"] if all_users else []


def test_the_owner_sees_every_users_running_turn():
    runner = Runner()
    assert asyncio.run(route.active_chats(user_id=None, runner=runner)) == {"conversation_ids": []}
    assert asyncio.run(route.every_active_chat(runner=runner)) == {"conversation_ids": ["owner-chat", "other-chat"]}
    assert runner.asked == [(None, False), (None, True)]


def test_the_route_is_owner_only():
    found = [r for r in route.router.routes if getattr(r, "path", "").endswith("/chat-active/all")]
    assert found and any("require_owner" in repr(d.dependency) for d in found[0].dependencies)


class StoppingRunner(Runner):
    def __init__(self):
        super().__init__()
        self.stopped = []

    def stop(self, conversation_id):
        self.stopped.append(conversation_id)
        return conversation_id != "other-chat"             # its turn ended in between: nothing to stop


def test_the_owner_stops_every_running_turn_at_once():
    runner = StoppingRunner()
    assert asyncio.run(route.stop_every_chat(runner=runner)) == {"conversation_ids": ["owner-chat"]}
    assert runner.stopped == ["owner-chat", "other-chat"] and runner.asked == [(None, True)]


def test_the_stop_of_every_chat_is_owner_only():
    found = [r for r in route.router.routes if getattr(r, "path", "").endswith("/chat-active/all/stop")]
    assert found and "POST" in found[0].methods
    assert any("require_owner" in repr(d.dependency) for d in found[0].dependencies)
