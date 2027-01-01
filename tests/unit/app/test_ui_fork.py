"""
Fork a chat into a new chat (POST /api/conversations/{id}/fork, ConversationStore.fork_conversation):

  - the copy goes up to the end of the chosen message's turn (a tool call is never separated from its result), with
    the same folder and settings, the working memory, and a "(fork)" title;
  - the source chat is never changed (messages, ids, title, settings);
  - another user cannot fork someone else's chat; a missing message is 404; a running chat is 409.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient


def _chat_with_two_turns(services, user_id=None, folder=None):
    store = services.conversations
    chat = store.create_conversation(model="m", user_id=user_id, title="Budget")
    store.update_conversation(chat["id"], code_folder=folder, plan_mode=True, profile="concise")
    first = store.add_message(chat["id"], "user", "first")
    call = store.add_message(chat["id"], "assistant", "", tool_calls=[{"id": "c1", "function": {"name": "read_file",
                                                                                               "arguments": {}}}])
    store.add_message(chat["id"], "tool", "file text", tool_call_id="c1", tool_name="read_file", tool_ok=True)
    answer = store.add_message(chat["id"], "assistant", "answer one", attachments=[{"id": "f1", "name": "a.png"}])
    store.add_message(chat["id"], "user", "second")
    store.add_message(chat["id"], "assistant", "answer two")
    return store.get_conversation(chat["id"]), first, call, answer


def test_fork_point_extends_to_the_end_of_the_turn(services):
    chat, first, call, answer = _chat_with_two_turns(services)
    messages = services.conversations.list_messages(chat["id"])
    assert services.conversations.fork_point(messages, first["id"]) == 3        # user + call + result + answer
    assert services.conversations.fork_point(messages, call["id"]) == 3
    assert services.conversations.fork_point(messages, messages[-1]["id"]) == len(messages) - 1
    assert services.conversations.fork_point(messages, "missing") is None


def test_fork_copies_history_and_settings_and_never_touches_the_source(isolated_settings, tmp_path):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        chat, _, call, answer = _chat_with_two_turns(services, folder=str(tmp_path))
        services.working_memory.set(chat["id"], "step 2 of 3")
        before = json.dumps([services.conversations.get_conversation(chat["id"]),
                             services.conversations.list_messages(chat["id"])], sort_keys=True)
        response = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": call["id"]})
        assert response.status_code == 200, response.text
        fork = response.json()
        assert fork["id"] != chat["id"] and fork["copied"] == 4 and fork["title"] == "Budget (fork)"
        for field in ("model", "profile", "code_folder", "plan_mode", "project_id", "user_id"):
            assert fork[field] == chat[field], field
        copied = services.conversations.list_messages(fork["id"])
        source = services.conversations.list_messages(chat["id"])
        assert [m["content"] for m in copied] == [m["content"] for m in source[:4]]
        assert [m["role"] for m in copied] == ["user", "assistant", "tool", "assistant"]
        assert copied[1]["tool_calls"] == source[1]["tool_calls"] and copied[2]["tool_call_id"] == "c1"
        assert copied[3]["attachments"] == answer["attachments"]
        assert not {m["id"] for m in copied} & {m["id"] for m in source}       # new ids
        assert services.working_memory.get(fork["id"]) == "step 2 of 3"
        after = json.dumps([services.conversations.get_conversation(chat["id"]),
                            services.conversations.list_messages(chat["id"])], sort_keys=True)
        assert after == before                                                  # the source is unchanged
        named = local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": answer["id"], "title": " Plan  B "})
        assert named.json()["title"] == "Plan B"
        assert local.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": "nope"}).status_code == 404


def test_fork_access_and_busy_chat(isolated_settings, monkeypatch):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        luigi = local.post("/api/auth/register", json={"username": "luigi", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        services = app.state.services
        chat, first, _, _ = _chat_with_two_turns(services, user_id=mario["user"]["id"])
        mine = {"Authorization": f"Bearer {mario['token']}"}
        other = network.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]},
                             headers={"Authorization": f"Bearer {luigi}"})
        assert other.status_code == 404
        runner = app.state.chat_runner
        monkeypatch.setattr(runner, "is_busy", lambda conversation_id: True)
        assert network.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]},
                            headers=mine).status_code == 409
        monkeypatch.setattr(runner, "is_busy", lambda conversation_id: False)
        fork = network.post(f"/api/conversations/{chat['id']}/fork", json={"message_id": first["id"]}, headers=mine)
        assert fork.status_code == 200 and fork.json()["user_id"] == mario["user"]["id"]
