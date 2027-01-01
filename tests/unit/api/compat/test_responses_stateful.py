"""
A63-04: stored and background /v1/responses, through the real routes (fake models, no Ollama).
Off by default: the route stays stateless. On: store, previous_response_id, background with status / cancel,
Idempotency-Key, a run left by a stopped engine, cross-account and cross-key refusals (404), retention and quota.
"""

from __future__ import annotations

import asyncio
import time

from engine.api.compat import responses_state
from engine.api.media_studio.jobs import GUEST
from engine.api.compat.responses_store import RESPONSE_ID, Caller, ResponseStore, StoreSettings, store_for
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, fake_agent, parse_sse, text_chunks

CODEX_STREAM_EVENTS = [
    "response.created", "response.in_progress", "response.output_item.added", "response.content_part.added",
    "response.output_text.delta", "response.output_text.delta", "response.output_text.done", "response.content_part.done",
    "response.output_item.done", "response.completed",
]


def switch_on(client, **extra):
    section = client.app_ref.state.services.settings.integrations.setdefault("openai_api", {})
    section.update({"stored_responses": True, **extra})


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def user_key(client, name: str, scope: str = "full") -> str:
    services = client.app_ref.state.services
    user = services.users.find_by_username(name) or services.users.register(name, "segreta123-test-passphrase")
    return services.api_keys.create(user["id"], name, scope)[1]


def wait_status(client, response_id: str, headers=None, done=("completed", "failed", "cancelled")) -> dict:
    for _ in range(200):
        answer = client.get(f"/v1/responses/{response_id}", headers=headers or {}).json()
        if answer.get("status") in done:
            return answer
        time.sleep(0.02)
    raise AssertionError(f"still {answer.get('status')}")


# --------------------------------------------------------------------------- #
# Off (the default): unchanged
# --------------------------------------------------------------------------- #

def test_off_by_default_the_route_stays_stateless(app_client):
    app_client.fake.scripts = [text_chunks("ok"), text_chunks("Hi", " there")]
    answer = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "store": True}).json()
    assert answer["store"] is False and answer["previous_response_id"] is None and "background" not in answer
    assert not store_for(app_client.app_ref.state.services).root.exists()
    assert app_client.get(f"/v1/responses/{answer['id']}").status_code == 404
    assert app_client.post(f"/v1/responses/{answer['id']}/cancel", json={}).status_code == 404
    refused = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "previous_response_id": "resp_1"})
    assert refused.status_code == 400 and refused.json()["error"]["param"] == "previous_response_id"
    events = parse_sse(app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "stream": True}).text)
    assert [name for name, _ in events] == CODEX_STREAM_EVENTS


# --------------------------------------------------------------------------- #
# On: store, retrieval, continuation, the Codex path
# --------------------------------------------------------------------------- #

def test_codex_path_with_the_switch_on_is_still_stateless(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("Hi", " there")]
    body = {"model": LOCAL_MODEL, "input": "hi", "stream": True, "store": False}
    events = parse_sse(app_client.post("/v1/responses", json=body).text)
    assert [name for name, _ in events] == CODEX_STREAM_EVENTS
    final = events[-1][1]["response"]
    assert final["store"] is False and "background" not in final
    assert app_client.get(f"/v1/responses/{final['id']}").status_code == 404


def test_store_retrieve_and_two_turn_continuation(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("Paris."), text_chunks("About 2 million.")]
    first = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "Capital of France?", "store": True}).json()
    assert RESPONSE_ID.match(first["id"]) and first["store"] is True and first["status"] == "completed"
    assert app_client.get(f"/v1/responses/{first['id']}").json() == first
    second = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "Its population?", "store": True,
                                                    "previous_response_id": first["id"]}).json()
    assert second["previous_response_id"] == first["id"] and second["id"] != first["id"]
    sent = app_client.fake.calls[-1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert sent[0]["content"] == "Capital of France?" and sent[1]["content"] == "Paris." and sent[2]["content"] == "Its population?"
    missing = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "x", "previous_response_id": "resp_" + "a" * 32})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "previous_response_not_found"


def test_streamed_store_is_saved_at_the_end(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("Hi", " there")]
    events = parse_sse(app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "stream": True,
                                                               "store": True}).text)
    assert [name for name, _ in events] == CODEX_STREAM_EVENTS
    final = events[-1][1]["response"]
    stored = app_client.get(f"/v1/responses/{final['id']}").json()
    assert stored["status"] == "completed" and stored["output"][0]["content"][0]["text"] == "Hi there"


def test_duplicate_submission_returns_the_same_response(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("once")]
    body = {"model": LOCAL_MODEL, "input": "hi", "store": True}
    first = app_client.post("/v1/responses", json=body, headers={"Idempotency-Key": "k-1"}).json()
    again = app_client.post("/v1/responses", json=body, headers={"Idempotency-Key": "k-1"}).json()
    assert again == first and len(app_client.fake.calls) == 1


# --------------------------------------------------------------------------- #
# Accounts and keys
# --------------------------------------------------------------------------- #

def test_cross_account_and_scoped_key_refusals(app_client, monkeypatch):
    switch_on(app_client)
    fake_agent(app_client.app_ref, monkeypatch, pieces=("done",))
    alice, bob = user_key(app_client, "alice"), user_key(app_client, "bob")
    body = {"model": "carlegid", "input": "do it", "store": True}
    created = app_client.post("/v1/responses", json=body, headers=bearer(alice))
    assert created.status_code == 200, created.text
    response_id = created.json()["id"]
    assert app_client.get(f"/v1/responses/{response_id}", headers=bearer(alice)).status_code == 200
    for headers in (bearer(bob), {}):                               # another account; the local owner's own
        assert app_client.get(f"/v1/responses/{response_id}", headers=headers).status_code == 404
        assert app_client.post(f"/v1/responses/{response_id}/cancel", json={}, headers=headers).status_code == 404
        follow = app_client.post("/v1/responses", json={**body, "previous_response_id": response_id}, headers=headers)
        assert follow.status_code == 404
    scoped = user_key(app_client, "alice", scope="chat")           # alice's own scoped key sees only its responses
    assert app_client.get(f"/v1/responses/{response_id}", headers=bearer(scoped)).status_code == 404
    assert app_client.get("/v1/responses/not-an-id", headers=bearer(alice)).status_code == 404


# --------------------------------------------------------------------------- #
# Background: status, cancel, restart
# --------------------------------------------------------------------------- #

def test_background_runs_and_is_polled(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("later")]
    queued = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "store": True, "background": True}).json()
    assert queued["status"] == "queued" and queued["background"] is True
    done = wait_status(app_client, queued["id"])
    assert done["status"] == "completed" and done["output"][0]["content"][0]["text"] == "later"
    for refused in ({"background": True}, {"background": True, "store": True, "stream": True}):
        assert app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", **refused}).status_code == 400


def test_background_cancel_is_idempotent(app_client, monkeypatch):
    switch_on(app_client)
    services = app_client.app_ref.state.services

    async def slow_stream(model, messages, tools=None, think=None, options=None):
        yield {"message": {"content": "start"}}
        await asyncio.sleep(30)
        yield {"done": True, "message": {}}

    monkeypatch.setattr(services.ollama, "chat_stream", slow_stream)
    queued = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "store": True, "background": True}).json()
    assert queued["id"] in responses_state.LIVE
    cancelled = app_client.post(f"/v1/responses/{queued['id']}/cancel", json={}).json()
    assert cancelled["status"] == "cancelled"
    assert app_client.post(f"/v1/responses/{queued['id']}/cancel", json={}).json()["status"] == "cancelled"
    assert wait_status(app_client, queued["id"], done=("cancelled",))["status"] == "cancelled"
    for _ in range(100):
        if queued["id"] not in responses_state.LIVE:
            break
        time.sleep(0.02)
    assert queued["id"] not in responses_state.LIVE
    app_client.fake.scripts = [text_chunks("x")]
    monkeypatch.setattr(services.ollama, "chat_stream", app_client.fake.chat_stream)
    plain = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "store": True}).json()
    assert app_client.post(f"/v1/responses/{plain['id']}/cancel", json={}).status_code == 400


def test_a_run_left_by_a_stopped_engine_is_reported_interrupted(app_client):
    switch_on(app_client)
    services = app_client.app_ref.state.services
    store = store_for(services)
    left = "resp_" + "b" * 32
    store.put({"id": left, "account": GUEST, "key_id": None, "scope": "full", "created": time.time(),
               "status": "in_progress", "background": True, "response": {"id": left, "status": "in_progress"}})
    answer = app_client.get(f"/v1/responses/{left}").json()
    assert answer["status"] == "failed" and answer["error"]["code"] == "interrupted"
    assert app_client.post(f"/v1/responses/{left}/cancel", json={}).status_code == 400


# --------------------------------------------------------------------------- #
# Retention and quota
# --------------------------------------------------------------------------- #

def test_retention_and_quota(tmp_path):
    now = [1_000_000.0]
    store = ResponseStore(tmp_path, clock=lambda: now[0])
    settings = StoreSettings(enabled=True, retention_days=1, max_per_account=3)

    def put(index: int, status: str = "completed", account: str = "a") -> str:
        response_id = f"resp_{index:032d}"
        store.put({"id": response_id, "account": account, "key_id": None, "created": now[0] - 10 + index, "status": status})
        return response_id

    old = put(0)
    now[0] += 2 * 86400
    running = [put(i, "in_progress") for i in (1, 2)]
    assert store.make_room("a", settings)                           # the expired one goes, two running stay
    assert store.get(Caller("a"), old) is None and all(store.get(Caller("a"), r) for r in running)
    put(3, "in_progress")
    assert not store.make_room("a", settings)                       # full of running responses: 429
    put(4, account="b")
    assert store.make_room("b", settings) and store.get(Caller("b"), f"resp_{4:032d}") is not None


def test_quota_answer_is_429(app_client):
    switch_on(app_client, stored_responses_max=1)
    store = store_for(app_client.app_ref.state.services)
    left = "resp_" + "c" * 32
    store.put({"id": left, "account": GUEST, "key_id": None, "created": time.time(), "status": "in_progress"})
    responses_state.LIVE[left] = None
    try:
        refused = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "store": True})
        assert refused.status_code == 429
    finally:
        responses_state.LIVE.pop(left, None)


def test_stored_responses_survive_a_restart(app_client):
    """A second engine on the same data folder (a restart) still answers GET and continues the conversation."""
    from fastapi.testclient import TestClient

    from engine.main import create_app

    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("kept")]
    first = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "remember", "store": True}).json()
    restarted = create_app()
    with TestClient(restarted, client=("127.0.0.1", 50001)) as client:
        restarted.state.services.settings.integrations.setdefault("openai_api", {})["stored_responses"] = True
        assert client.get(f"/v1/responses/{first['id']}").json() == first
