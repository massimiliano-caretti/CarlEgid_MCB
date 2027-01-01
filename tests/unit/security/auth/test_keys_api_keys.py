"""
I25: per-user API keys with scope and expiry (engine/security/auth/api_keys.py, engine/api/compat/common.py,
engine/api/routes/system/api_keys.py).

Store (hash + prefix, shown once, expiry, revoke, last used, deleted user), the settings api_key unchanged, every
scope on the /v1 routes, cross-user access, and the agent turn of a read-only / no-memory key through the real
ChatRunner (multi-turn). No real model is called.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from engine.security.auth.api_keys import KEY_PREFIX, PREFIX_CHARS, ApiKeyStore, key_hash
from engine.storage.temporary_chat import chat_folder
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, fake_agent, set_api_key, text_chunks

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
INTERNET = ("8.8.8.8", 50002)
AGENT_BODY = {"model": "carlegid", "messages": [{"role": "user", "content": "hello"}]}


def run(coro):
    return asyncio.run(coro)


def lan(app):
    return TestClient(app, client=LAN)


def register(client, username, password="segreta123-test-passphrase"):
    response = client.post("/api/auth/register", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def new_key(client, headers=None, **body):
    response = client.post("/api/api-keys", json=body, headers=headers or {})
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def test_store_keeps_only_hash_and_prefix_and_verifies(services):
    store = services.api_keys
    record, key = store.create(None, "laptop", "full")
    assert key.startswith(KEY_PREFIX) and record["prefix"] == key[:PREFIX_CHARS]
    assert "key_hash" not in record and key not in str(store.list(None))
    row = services.database.query("SELECT key_hash FROM api_keys WHERE id = ?", (record["id"],))[0]
    assert row["key_hash"] == key_hash(key) and key not in row["key_hash"]
    caller = store.verify(key)
    assert caller is not None and caller.user_id is None and caller.owner and caller.scope == "full"
    assert store.get(record["id"], None)["last_used"] is not None
    assert store.verify(key[:-1] + ("a" if key[-1] != "a" else "b")) is None
    assert store.verify("not-a-key") is None and store.verify("") is None
    assert store.revoke(record["id"], None) and store.verify(key) is None


def test_store_expiry_targets_and_deleted_user(services):
    store = services.api_keys
    user = services.users.register("alice", "segreta123-test-passphrase")
    _, key = store.create(user["id"], "", "full", expires_in_days=1)
    assert store.verify(key).user_id == user["id"]
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    with services.database.transaction() as conn:
        conn.execute("UPDATE api_keys SET expires_at = ?", (past,))
    assert store.verify(key) is None and store.list(user["id"])[0]["expired"] is True
    with pytest.raises(ValueError):
        store.create(user["id"], "", "project")                    # needs a target
    with pytest.raises(ValueError):
        store.create(user["id"], "", "full", target="x")           # takes none
    with pytest.raises(ValueError):
        store.create(user["id"], "", "everything")
    _, other = store.create(user["id"], "", "read_only")
    services.users.delete(user["id"])
    assert store.verify(other) is None                              # the user no longer exists


def test_store_without_users_never_accepts_a_user_key(services):
    store = ApiKeyStore(services.database)                          # no user store: user keys cannot be resolved
    user = services.users.register("bob", "segreta123-test-passphrase")
    _, key = store.create(user["id"], "", "full")
    assert store.verify(key) is None


# --------------------------------------------------------------------------- #
# The settings api_key and local clients: unchanged
# --------------------------------------------------------------------------- #

def test_settings_key_and_local_clients_are_unchanged(app_client, monkeypatch):
    app = app_client.app_ref
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY).status_code == 200        # local, no key
    assert lan(app).get("/v1/models").status_code == 401                                        # network, no key
    set_api_key(app, "s3cret")
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=bearer("s3cret")).status_code == 200
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=bearer("wrong")).status_code == 401
    assert lan(app).get("/v1/models", headers=bearer("s3cret")).status_code == 200
    # The turns of the settings key are exactly the old ones: guest, no scope fields set
    for turn in seen:
        assert turn.user_id is None and not turn.restricted and turn.fixed_tools is None
        assert turn.read_only is False and turn.use_memory is True and turn.project_id is None
        assert turn.knowledge_collection is None and turn.documents_only is False


def test_unknown_or_revoked_user_key_is_refused_even_locally(app_client):
    app = app_client.app_ref
    assert app_client.get("/v1/models", headers=bearer(KEY_PREFIX + "x" * 43)).status_code == 401
    created = new_key(app_client, name="k", scope="full")
    assert app_client.get("/v1/models", headers=bearer(created["key"])).status_code == 200
    assert app_client.delete(f"/api/api-keys/{created['record']['id']}").status_code == 200
    assert app_client.get("/v1/models", headers=bearer(created["key"])).status_code == 401
    assert lan(app).get("/v1/models", headers=bearer(created["key"])).status_code == 401


def test_internet_is_refused_whatever_the_key(app_client):
    created = new_key(app_client, scope="full")
    internet = TestClient(app_client.app_ref, client=INTERNET)
    assert internet.get("/v1/models", headers=bearer(created["key"])).status_code == 403


# --------------------------------------------------------------------------- #
# Scopes on the /v1 routes
# --------------------------------------------------------------------------- #

def test_network_user_key_runs_restricted_turns_as_that_user(app_client, monkeypatch):
    app = app_client.app_ref
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    register(app_client, "owner")                                   # first local account = admin
    user, headers = register(lan(app), "net")
    created = new_key(lan(app), headers, name="phone", scope="full")
    assert created["record"]["scope"] == "full" and "key" in created
    assert lan(app).get("/api/api-keys", headers=headers).json()["keys"][0]["prefix"] == created["key"][:PREFIX_CHARS]
    response = lan(app).post("/v1/chat/completions", json=AGENT_BODY, headers=bearer(created["key"]))
    assert response.status_code == 200, response.text
    turn = seen[-1]
    assert turn.user_id == user["id"] and turn.restricted and not turn.computer_access and not turn.full_access
    conversation = app.state.services.conversations.get_conversation(turn.conversation_id)
    assert conversation["user_id"] == user["id"]
    # The key is not a session: the interface routes stay closed to it
    assert lan(app).get("/api/conversations", headers=bearer(created["key"])).status_code == 401


def test_chat_scope_allows_only_the_local_models(app_client, monkeypatch):
    app = app_client.app_ref
    fake_agent(app, monkeypatch)
    created = new_key(app_client, scope="chat")
    headers = bearer(created["key"])
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=headers).status_code == 403
    assert app_client.post("/v1/messages", json={**AGENT_BODY, "max_tokens": 10},
                           headers={"x-api-key": created["key"]}).status_code == 403
    app_client.fake.scripts = [text_chunks("hi")]
    body = {"model": LOCAL_MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]}
    assert app_client.post("/v1/messages", json=body, headers={"x-api-key": created["key"]}).status_code == 200


def test_no_tools_read_only_scopes_shape_the_turn(app_client, monkeypatch):
    app = app_client.app_ref
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    for scope in ("no_tools", "read_only"):
        created = new_key(app_client, scope=scope)
        assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=bearer(created["key"])).status_code == 200
    no_tools, read_only = seen[-2], seen[-1]
    assert no_tools.fixed_tools == [] and not no_tools.read_only
    assert read_only.read_only and read_only.fixed_tools is None
    # Two keys never share a chat, even with the same first message
    assert no_tools.conversation_id != read_only.conversation_id


def test_project_scope_stays_in_its_project_and_follows_membership(app_client, monkeypatch):
    app = app_client.app_ref
    services = app.state.services
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    _, owner_headers = register(app_client, "owner")
    member, member_headers = register(lan(app), "member")
    project = app_client.post("/api/projects", json={"name": "Thesis"}, headers=owner_headers).json()
    # Not a member yet: no key for that project
    assert lan(app).post("/api/api-keys", json={"scope": "project", "target": project["id"]},
                         headers=member_headers).status_code == 404
    services.projects.add_member(project["id"], member["id"])
    created = new_key(lan(app), member_headers, scope="project", target=project["id"])
    other_chat = lan(app).post("/api/conversations", json={}, headers=member_headers).json()
    headers = {**bearer(created["key"]), "x-carlegid-conversation": other_chat["id"]}
    assert lan(app).post("/v1/chat/completions", json=AGENT_BODY, headers=headers).status_code == 200
    turn = seen[-1]
    assert turn.project_id == project["id"] and turn.conversation_id != other_chat["id"]   # outside the project: not reused
    assert services.conversations.get_conversation(turn.conversation_id)["project_id"] == project["id"]
    services.projects.remove_member(project["id"], member["id"])
    assert lan(app).post("/v1/chat/completions", json=AGENT_BODY, headers=bearer(created["key"])).status_code == 403


def test_collection_scope_is_documents_only_without_tools_or_memories(app_client, monkeypatch):
    app = app_client.app_ref
    services = app.state.services
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    collection = services.knowledge.create_collection("Contracts", None)
    created = new_key(app_client, scope="collection", target=collection["id"])
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=bearer(created["key"])).status_code == 200
    turn = seen[-1]
    assert turn.knowledge_collection == collection["id"] and turn.documents_only and turn.fixed_tools == []
    assert turn.use_memory is False
    # Another user's collection cannot be named (not even when shared with them)
    _, headers = register(app_client, "first")
    _, lan_headers = register(lan(app), "second")
    assert lan(app).post("/api/api-keys", json={"scope": "collection", "target": collection["id"]},
                         headers=lan_headers).status_code == 404


def test_trigger_key_opens_nothing_else(app_client):
    app = app_client.app_ref
    task = app.state.services.scheduler.tasks.create(None, "Nightly", "agent_task", "do it", "manual", {})
    created = new_key(app_client, scope="trigger", target=task["id"])
    headers = bearer(created["key"])
    assert app_client.get("/v1/models", headers=headers).status_code == 403
    assert app_client.post("/v1/chat/completions", json=AGENT_BODY, headers=headers).status_code == 403
    targets = app_client.get("/api/api-keys/targets").json()
    assert [t["id"] for t in targets["trigger"]] == [task["id"]]


# --------------------------------------------------------------------------- #
# Cross-user access to the key routes
# --------------------------------------------------------------------------- #

def test_keys_are_private_to_their_user(app_client):
    app = app_client.app_ref
    register(app_client, "owner")
    _, alice = register(lan(app), "alice")
    _, bob = register(lan(app), "bob")
    alice_key = new_key(lan(app), alice, name="a", scope="full")
    assert lan(app).get("/api/api-keys", headers=bob).json()["keys"] == []
    assert lan(app).delete(f"/api/api-keys/{alice_key['record']['id']}", headers=bob).status_code == 404
    assert lan(app).get("/api/api-keys").status_code == 401                         # no guest from the network
    assert app_client.get("/api/api-keys").json()["keys"] == []                     # the guest's keys are its own
    assert lan(app).get("/v1/models", headers=bearer(alice_key["key"])).status_code == 200
    bob_task = app.state.services.scheduler.tasks.create(None, "Owner's", "agent_task", "x", "manual", {})
    assert lan(app).post("/api/api-keys", json={"scope": "trigger", "target": bob_task["id"]},
                         headers=bob).status_code == 404                            # not their automation
    assert lan(app).post("/api/api-keys", json={"scope": "full", "expires_in_days": 99999},
                         headers=bob).status_code == 400
    assert lan(app).post("/api/api-keys", json={"scope": "root"}, headers=bob).status_code == 400


def test_a_key_never_reaches_another_users_chat(app_client, monkeypatch):
    app = app_client.app_ref
    seen = []
    fake_agent(app, monkeypatch, seen=seen)
    register(app_client, "owner")
    alice, alice_headers = register(lan(app), "alice")
    _, bob_headers = register(lan(app), "bob")
    bob_chat = lan(app).post("/api/conversations", json={}, headers=bob_headers).json()
    key = new_key(lan(app), alice_headers, scope="full")["key"]
    headers = {**bearer(key), "x-carlegid-conversation": bob_chat["id"]}
    assert lan(app).post("/v1/chat/completions", json=AGENT_BODY, headers=headers).status_code == 200
    assert seen[-1].conversation_id != bob_chat["id"] and seen[-1].user_id == alice["id"]


def test_deleting_an_account_deletes_its_keys(services):
    from engine.security.auth.account_cleanup import PERSONAL_TABLES

    assert "api_keys" in PERSONAL_TABLES


# --------------------------------------------------------------------------- #
# The agent turn through the real ChatRunner (multi-turn)
# --------------------------------------------------------------------------- #

def test_multi_turn_read_only_key_then_normal_turn(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.modes.intent_enforcement import READ_ONLY_TURN_NOTE
    from tests.unit.agents.modes.test_intent_enforcement import all_text, recording_runner
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain, write_call

    runner, fake = recording_runner(services)
    request = "add a docstring to safe_div in calc.py"

    async def turn(conversation_id, read_only, script):
        fake.scripts = script
        before_calls, before_tools = len(fake.calls), len(fake.tool_lists)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=request,
                                                                model=MODEL, language="en", verification="light",
                                                                read_only=read_only)))
        return events, fake.calls[before_calls:], fake.tool_lists[before_tools:]

    async def scenario():
        events1, calls1, tools1 = await turn(None, True, [write_call("calc.py", "x = 1\n"),
                                                          {"message": {"content": "I cannot write."}, "done": True}])
        conversation_id = events1[0]["conversation"]["id"]
        events2, calls2, tools2 = await turn(conversation_id, False, [write_call("calc.py", "x = 2\n"),
                                                                      {"message": {"content": "Written."}, "done": True}])
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation_id, (events1, events2), (calls1, calls2), (tools1, tools2)

    conversation_id, events, calls, tools = run(scenario())
    for turn_events in events:
        assert turn_events[-1]["type"] == "done" and not [e for e in turn_events if e["type"] == "error"]
    assert tools[0] and all("write_file" not in names for names in tools[0])
    assert READ_ONLY_TURN_NOTE in all_text(calls[0])
    assert tools[1] and all("write_file" in names for names in tools[1])               # the next turn is normal
    assert (chat_folder(services.settings.paths.workspace_dir, conversation_id, "workspace") / "calc.py").read_text() == "x = 2\n"


def test_multi_turn_without_memory_then_with_memory(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.modes.test_intent_enforcement import all_text, recording_runner
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain

    runner, fake = recording_runner(services)
    services.long_term_memory.index_text = lambda user_id: "- [fact] MEMORY-INDEX-MARKER"

    async def turn(conversation_id, use_memory):
        fake.scripts = [{"message": {"content": "Answer."}, "done": True}]
        before = len(fake.calls)
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message="what is new?",
                                                                model=MODEL, language="en", use_memory=use_memory)))
        return events, fake.calls[before:]

    async def scenario():
        events1, calls1 = await turn(None, False)
        events2, calls2 = await turn(events1[0]["conversation"]["id"], True)
        await asyncio.gather(*runner._background, return_exceptions=True)
        return calls1, calls2

    calls1, calls2 = run(scenario())
    assert "MEMORY-INDEX-MARKER" not in all_text(calls1)
    assert "MEMORY-INDEX-MARKER" in all_text(calls2)                                    # default: unchanged


def test_scoped_key_restrictions_survive_a_resume(services):
    """A read-only / no-memory API turn interrupted and continued keeps its restrictions (they can only tighten)."""
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.runs.turn_journal import TurnJournal, turn_options

    journal = TurnJournal(services.database)
    conversation = services.conversations.create_conversation()
    original = ChatTurnRequest(conversation_id=conversation["id"], message="list the files", read_only=True,
                               use_memory=False)
    journal.record_handoff(conversation["id"], None, "list the files", turn_options(original))
    resumed = journal.prepare_resume(ChatTurnRequest(conversation_id=conversation["id"], message="continua"))
    assert resumed.resume and resumed.read_only is True and resumed.use_memory is False

    other = services.conversations.create_conversation()
    journal.record_handoff(other["id"], None, "list the files", turn_options(ChatTurnRequest(conversation_id=other["id"])))
    plain = journal.prepare_resume(ChatTurnRequest(conversation_id=other["id"], message="continua"))
    assert plain.resume and plain.read_only is False and plain.use_memory is True
    # A current restriction is never loosened by the stored options
    tight = journal.prepare_resume(ChatTurnRequest(conversation_id=other["id"], message="continua", read_only=True))
    assert tight.read_only is True
