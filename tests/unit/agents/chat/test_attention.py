"""
A chat that needs the person tells them outside the page (engine/agents/chat/attention.py, T20): a permission asked,
an ask_user question, a turn woken by a background task that ended. The bell / push notification only when nobody
watches the turn; the person's agent.notify_command for the owner's chats, run with CARLEGID_EVENT / CARLEGID_CHAT /
CARLEGID_TITLE in its environment and never with the title (model text) in its command line; no secrets passed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.chat import attention
from engine.agents.chat.attention import AttentionNotifier, run_notify_command
from engine.core import stream_events
from engine.core.background_tasks import background

DUMP = 'printf "%s|%s|%s|%s\\n" "$CARLEGID_EVENT" "$CARLEGID_CHAT" "$CARLEGID_TITLE" "${MY_API_TOKEN:-none}" >> out.txt'
NASTY = "$(touch pwned) `touch pwned2`; touch pwned3 && echo \"x\" | 'q'"


def test_the_command_gets_the_event_in_its_environment_and_never_runs_the_title(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "s3cret")
    code, _ = asyncio.run(run_notify_command(DUMP, attention.PERMISSION, "chat-1", NASTY, tmp_path))
    assert code == 0
    assert (tmp_path / "out.txt").read_text() == f"permission|chat-1|{NASTY}|none\n"
    assert not any((tmp_path / name).exists() for name in ("pwned", "pwned2", "pwned3"))


def test_the_desktop_bus_is_kept_and_secrets_are_not():
    env = attention.command_environment({"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/bus", "GITHUB_TOKEN": "t",
                                         "HOME": "/home/x", "DB_PASSWORD": "p"})
    assert env == {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/bus", "HOME": "/home/x"}


def notifier(services, tmp_path, command=""):
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(
        notify=lambda user_id, title, body, conversation_id: sent.append((user_id, str(title), body, conversation_id))))
    services.settings.agent.notify_command = command
    return AttentionNotifier(services), sent


async def finish_commands():
    await asyncio.gather(*background.pending(), return_exceptions=True)


def test_a_permission_nobody_watches_is_pushed_and_runs_the_command(services, tmp_path):
    data = services.settings.paths.data_dir / "notify"
    notice, sent = notifier(services, tmp_path, command=DUMP)
    chat = services.conversations.create_conversation(title="Deploy the site")
    request = SimpleNamespace(user_id=None, restricted=False, temporary=False, background_task=None, chat_message=None)
    unwatched = SimpleNamespace(subscriber_count=0)
    forwarded = []

    async def emit(event):
        forwarded.append(event.type)

    async def scenario():
        watched = notice.wrap(chat["id"], request, unwatched, emit)
        await watched(stream_events.permission_request("r1", "run_shell", {"command": "ls"}, "Run: ls"))
        await watched(stream_events.token("hello"))
        await finish_commands()

    asyncio.run(scenario())
    assert forwarded == ["permission_request", "token"]
    assert sent == [(None, "🔐 Permission needed: Deploy the site", "Run: ls", chat["id"])]
    assert (data / "out.txt").read_text() == f"permission|{chat['id']}|Deploy the site|none\n"


def test_a_watched_question_runs_only_the_command_and_a_network_user_gets_no_command(services, tmp_path):
    data = services.settings.paths.data_dir / "notify"
    notice, sent = notifier(services, tmp_path, command=DUMP)
    chat = services.conversations.create_conversation(title="Plans")
    owner = SimpleNamespace(user_id=None, restricted=False, temporary=False, background_task=None, chat_message=None)
    watching = SimpleNamespace(subscriber_count=1)

    async def emit(event):
        return None

    async def scenario():
        await notice.wrap(chat["id"], owner, watching, emit)(
            stream_events.tool_result("c1", "ask_user", "Which colour?", True))
        network = SimpleNamespace(user_id="u2", restricted=True, temporary=False, background_task=None,
                                  chat_message=None)
        await notice.wrap(chat["id"], network, SimpleNamespace(subscriber_count=0), emit)(
            stream_events.tool_result("c2", "ask_user", "Which size?", True))
        await notice.wrap(chat["id"], owner, watching, emit)(stream_events.tool_result("c3", "read_file", "x", True))
        await finish_commands()

    asyncio.run(scenario())
    assert (data / "out.txt").read_text() == f"question|{chat['id']}|Plans|none\n"     # not for the network user
    assert sent == [("u2", "❓ A question for you: Plans", "Which size?", chat["id"])]   # pushed: nobody watched


def test_a_temporary_chat_tells_nothing_and_no_command_is_the_default(services, tmp_path):
    notice, sent = notifier(services, tmp_path)
    temporary = services.conversations.create_conversation(title="Scratch", temporary=True)
    notice.needs_user(attention.PERMISSION, temporary["id"], None, "Run: ls", unattended=True)
    chat = services.conversations.create_conversation(title="Normal")
    notice.needs_user(attention.QUESTION, chat["id"], None, "Why?", unattended=True)
    assert [item[1] for item in sent] == ["❓ A question for you: Normal"]
    assert not (services.settings.paths.data_dir / "notify").exists()     # no command: nothing run


def test_a_woken_turn_that_ended_is_told(services, tmp_path):
    notice, sent = notifier(services, tmp_path)
    chat = services.conversations.create_conversation(title="Builds")
    notice.background_turn_done(chat["id"])                                # no answer yet: nothing
    services.conversations.add_message(chat["id"], "assistant", "The build passes now.")
    notice.background_turn_done(chat["id"])
    assert sent == [(None, "⚙️ Background work done: Builds", "The build passes now.", chat["id"])]
