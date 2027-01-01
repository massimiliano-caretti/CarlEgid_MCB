"""
"/context": context use broken down by part (engine/agents/chat/context_usage.py, GET /api/conversations/{id}/context).

  - the parts of a request are recognised by the prompt builders' headers and add up to the request's estimate;
  - through the real ChatRunner (two turns, scripted model): the breakdown is the one of a request the main model
    actually received, the recorded list is the very list sent (nothing copied into it, nothing changed);
  - the route: the chat's owner reads it; another user (network) gets 404; without a turn since the start of the
    engine only the stored conversation's estimate is given.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from engine.agents.chat import context_usage
from engine.llm.context.context_builder import TURN_NOTE_LABEL, estimate_tokens


def test_parts_follow_the_headers_and_add_up():
    system = ("You are CarlEgid.\n\n## Environment\n- System: Linux\n\n## Long-term memory index\n- name: x\n\n"
              "## Summary of the earlier part of the conversation [recalled]\nWe spoke about cats.")
    note = ("[Context updated for this step]\n\n## Time orientation\nnow\n\n## From the user's documents (excerpts)\n"
            "[1] a.pdf\nsome text " * 3 + "\n\n## Memories relevant to this request\n### cats [user]\nlikes cats")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "an answer", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]},
        {"role": "tool", "content": "file text " * 20},
        {"role": "user", "content": f"second question\n\n{TURN_NOTE_LABEL}\n{note}"},
    ]
    snapshot = context_usage.RequestSnapshot(messages, 900, 8192, "m", "now")
    result = context_usage.breakdown_of(snapshot)
    parts = {part["id"]: part["tokens"] for part in result["parts"]}
    assert set(parts) == set(context_usage.PARTS)
    assert parts["tools"] == 900
    assert parts["memories"] > 0 and parts["documents"] > 0 and parts["turn_context"] > 0 and parts["system"] > 0
    assert parts["tool_results"] == estimate_tokens(messages[3])                       # what the tool gave back
    assert result["total"] == sum(estimate_tokens(m) for m in messages) + 900          # nothing lost or counted twice
    assert result["free"] == 8192 - result["total"]


def test_records_the_request_actually_sent(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_agents_turns import new_chat, setup, turn

    context_usage._snapshots.clear()
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    sent: list[list[dict]] = []
    stream = services.ollama.chat_stream

    def chat_stream(model, messages, tools=None, *args, **kwargs):
        sent.append((messages, json.dumps(messages, sort_keys=True), tools))
        return stream(model, messages, tools, *args, **kwargs)

    services.ollama.chat_stream = chat_stream
    conversation = new_chat(services, project)
    for text in ("what does average do in calc.py?", "and median?"):
        turn(services, runner, fake, conversation, text)
    snapshot = context_usage.latest(conversation["id"])
    assert snapshot is not None and snapshot.model
    match = [item for item in sent if item[0] == snapshot.messages]
    assert match, "the breakdown must come from a request the model received"
    messages, before, tools = match[-1]
    assert json.dumps(messages, sort_keys=True) == before                  # the request was not changed
    assert "and median?" in json.dumps(snapshot.messages)                  # the latest turn
    result = context_usage.breakdown(conversation["id"])
    tools_tokens = len(json.dumps(tools, ensure_ascii=False)) // 3 if tools else 0
    assert result["total"] == sum(estimate_tokens(m) for m in snapshot.messages) + tools_tokens
    assert result["num_ctx"] == 8192 and result["available"] is True


def test_route_is_for_the_chat_owner_only(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        luigi = local.post("/api/auth/register", json={"username": "luigi", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        headers = {"Authorization": f"Bearer {mario}"}
        chat = network.post("/api/conversations", json={}, headers=headers).json()
        services = app.state.services
        services.conversations.add_message(chat["id"], "user", "hello there")
        context_usage.forget(chat["id"])
        cold = network.get(f"/api/conversations/{chat['id']}/context", headers=headers)
        assert cold.status_code == 200 and cold.json()["available"] is False and cold.json()["conversation"] > 0
        context_usage.record(chat["id"], [{"role": "system", "content": "SECRET PROMPT"}], 10, 4096, "m")
        warm = network.get(f"/api/conversations/{chat['id']}/context", headers=headers)
        assert warm.status_code == 200 and warm.json()["available"] is True
        assert "SECRET PROMPT" not in warm.text                                   # numbers only, never the prompt
        other = network.get(f"/api/conversations/{chat['id']}/context", headers={"Authorization": f"Bearer {luigi}"})
        assert other.status_code == 404
        assert local.get(f"/api/conversations/{chat['id']}/context").status_code == 404     # not the owner's own chat
        network.delete(f"/api/conversations/{chat['id']}", headers=headers)
        assert context_usage.latest(chat["id"]) is None                          # forgotten with the chat
