"""
A63-07: /v1/batches and the API's lifecycle webhooks, through the real routes (fake models, no Ollama, no network).
Off by default (404, nothing written). On: JSONL in (inline or multipart), one request at a time below a person's
chat turn, mixed successes and failures, partial output, cancel, cross-account 404, a restart that keeps the finished
results and never runs a request with a stored result again, and a webhook receiver that fails then succeeds
(the retry re-sends the stored event, the model is never called again).
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import contextmanager

import httpx
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from engine.api.compat import batch_worker, event_outbox
from engine.api.compat.batch_store import BATCH_ID, store_for
from engine.api.media_studio.jobs import GUEST
from engine.integrations.webhooks import DELIVERY_HEADER, SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL

RESPONSES, CHAT = "/v1/responses", "/v1/chat/completions"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

class EchoModel:
    """Answers "echo: <the last user text>"; a text in `block` waits until cancelled (a request cut mid-run)."""

    def __init__(self, block: set[str] | None = None):
        self.block = block or set()
        self.prompts: list[str] = []

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        text = str(messages[-1].get("content") or "")
        self.prompts.append(text)
        if text in self.block:
            await asyncio.sleep(3600)
        yield {"message": {"content": f"echo: {text}"}}
        yield {"done": True, "done_reason": "stop", "prompt_eval_count": 3, "eval_count": 2, "message": {}}


def use_models(services, monkeypatch, echo: EchoModel) -> None:
    model = ModelInfo(name=LOCAL_MODEL, capabilities=["completion", "tools"], context_length=32768,
                      size_bytes=4_000_000_000)

    async def list_models():
        return [model]

    async def get(name):
        return model if name == LOCAL_MODEL else None

    async def options_for(model_info, requested_ctx, min_ctx=0):
        return {"num_ctx": 8192}

    monkeypatch.setattr(services.models, "list_models", list_models)
    monkeypatch.setattr(services.models, "get", get)
    monkeypatch.setattr(services.memory_planner, "options_for", options_for)
    monkeypatch.setattr(services.ollama, "chat_stream", echo.chat_stream)


def switch_on(services, **extra) -> None:
    services.settings.integrations.setdefault("openai_api", {}).update({"batches": True, **extra})


def line(custom_id: str, text: str, model: str = LOCAL_MODEL, url: str = RESPONSES) -> dict:
    body = {"model": model, "input": text} if url == RESPONSES else {"model": model, "messages": [{"role": "user", "content": text}]}
    return {"custom_id": custom_id, "method": "POST", "url": url, "body": body}


def jsonl(lines: list[dict]) -> str:
    return "".join(json.dumps(item) + "\n" for item in lines)


def create(client, lines: list[dict], endpoint: str = RESPONSES, headers=None):
    return client.post("/v1/batches", json={"endpoint": endpoint, "completion_window": "24h", "input": jsonl(lines)},
                       headers=headers or {})


def wait_for(condition, what: str, tries: int = 300):
    for _ in range(tries):
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError(f"still waiting for {what}")


def wait_status(client, batch_id: str, done=("completed", "failed", "cancelled", "expired"), headers=None) -> dict:
    return wait_for(lambda: (b := client.get(f"/v1/batches/{batch_id}", headers=headers or {}).json())
                    .get("status") in done and b, f"batch {batch_id}")


def output(client, batch_id: str, headers=None) -> list[dict]:
    answer = client.get(f"/v1/batches/{batch_id}/output", headers=headers or {})
    assert answer.status_code == 200, answer.text
    return [json.loads(text) for text in answer.text.splitlines() if text.strip()]


def bearer(client, name: str, scope: str = "full", target: str | None = None) -> dict:
    services = client.app_ref.state.services
    user = services.users.find_by_username(name) or services.users.register(name, "segreta123-test-passphrase")
    return {"Authorization": f"Bearer {services.api_keys.create(user['id'], name, scope, target)[1]}"}


@contextmanager
def engine(monkeypatch, echo: EchoModel):
    """One engine on the test's data folder (create_app); leaving the block stops it as a stop of CarlEgid does."""
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50010)) as client:
        use_models(app.state.services, monkeypatch, echo)
        switch_on(app.state.services)
        client.app_ref = app
        yield client


# --------------------------------------------------------------------------- #
# Off by default
# --------------------------------------------------------------------------- #

def test_off_by_default_every_route_is_404_and_nothing_is_written(app_client):
    services = app_client.app_ref.state.services
    assert create(app_client, [line("a", "hi")]).status_code == 404
    for path in ("/v1/batches", "/v1/batches/batch_" + "a" * 32, "/v1/batches/batch_" + "a" * 32 + "/output"):
        assert app_client.get(path).status_code == 404
    assert app_client.post("/v1/batches/batch_" + "a" * 32 + "/cancel", json={}).status_code == 404
    assert not store_for(services).root.exists() and not event_outbox.root_of(services).exists()


# --------------------------------------------------------------------------- #
# On: input checks, mixed results, partial output, accounts
# --------------------------------------------------------------------------- #

def test_a_wrong_line_refuses_the_whole_batch_with_its_number(app_client):
    switch_on(app_client.app_ref.state.services)
    cases = [
        ([line("a", "x"), line("a", "y")], "line 2", "custom_id"),
        ([line("a", "x"), line("b", "y", url=CHAT)], "line 2", "url"),
        ([line("a", "x", model="carlegid")], "line 1", "agent"),
        ([{**line("a", "x"), "body": {"model": LOCAL_MODEL, "input": "x", "stream": True}}], "line 1", "stream"),
        ([{**line("a", "x"), "body": {"model": LOCAL_MODEL, "input": "x", "previous_response_id": "resp_1"}}],
         "line 1", "previous_response_id"),
    ]
    for lines, where, word in cases:
        refused = create(app_client, lines)
        assert refused.status_code == 400, refused.text
        message = refused.json()["error"]["message"]
        assert where in message and word in message, message
    by_file = app_client.post("/v1/batches", json={"endpoint": RESPONSES, "input_file_id": "file-1"})
    assert by_file.status_code == 400 and by_file.json()["error"]["param"] == "input_file_id"
    window = app_client.post("/v1/batches", json={"endpoint": RESPONSES, "completion_window": "1h",
                                                  "input": jsonl([line("a", "x")])})
    assert window.status_code == 400 and window.json()["error"]["param"] == "completion_window"
    assert app_client.get("/v1/batches").json()["data"] == []           # nothing was created


def test_mixed_successes_and_failures_reconcile_in_the_output(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    echo = EchoModel()
    use_models(services, monkeypatch, echo)
    switch_on(services)
    created = create(app_client, [line("first", "one"), line("missing", "two", model="no-such:1b"),
                                  line("third", "three")])
    assert created.status_code == 200, created.text
    batch = created.json()
    assert BATCH_ID.match(batch["id"]) and batch["object"] == "batch" and batch["endpoint"] == RESPONSES
    assert batch["request_counts"] == {"total": 3, "completed": 0, "failed": 0}
    assert not {"account", "key_id", "scope", "owner", "attempts"} & set(batch)
    done = wait_status(app_client, batch["id"])
    assert done["status"] == "completed" and done["completed_at"] and done["request_counts"] == \
        {"total": 3, "completed": 2, "failed": 1}
    lines = output(app_client, batch["id"])
    assert [item["custom_id"] for item in lines] == ["first", "missing", "third"]      # the input's order
    assert [item["response"]["status_code"] for item in lines] == [200, 404, 200]
    assert lines[0]["response"]["body"]["output"][0]["content"][0]["text"] == "echo: one"
    assert lines[1]["response"]["body"]["error"]["code"] == "model_not_found" and lines[1]["error"] is None
    assert echo.prompts == ["one", "three"]                                            # the model ran twice
    listed = app_client.get("/v1/batches").json()
    assert [item["id"] for item in listed["data"]] == [batch["id"]]


def test_chat_completions_lines_by_multipart_upload(app_client, monkeypatch):
    from engine.api.compat import openai

    services = app_client.app_ref.state.services
    switch_on(services)
    seen = []

    async def fake_forward(body, services):                  # Ollama's OpenAI endpoint, faked
        seen.append(body)
        text = body["messages"][-1]["content"]
        return JSONResponse({"id": "chatcmpl-1", "object": "chat.completion", "model": body["model"],
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": f"echo: {text}"},
                                          "finish_reason": "stop"}]})

    monkeypatch.setattr(openai, "forward_to_ollama", fake_forward)
    data = jsonl([line("a", "alpha", url=CHAT), line("b", "beta", url=CHAT)])
    created = app_client.post("/v1/batches", data={"endpoint": CHAT, "completion_window": "24h"},
                              files={"file": ("requests.jsonl", data.encode(), "application/jsonl")})
    assert created.status_code == 200, created.text
    done = wait_status(app_client, created.json()["id"])
    assert done["request_counts"] == {"total": 2, "completed": 2, "failed": 0}
    lines = output(app_client, done["id"])
    assert [item["response"]["body"]["choices"][0]["message"]["content"] for item in lines] == ["echo: alpha", "echo: beta"]
    assert all(body["stream"] is False for body in seen)


def test_another_account_and_a_scoped_key_get_404(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    use_models(services, monkeypatch, EchoModel())
    switch_on(services)
    alice = bearer(app_client, "alice")
    created = create(app_client, [line("a", "hi")], headers=alice)
    assert created.status_code == 200, created.text
    batch_id = created.json()["id"]
    wait_status(app_client, batch_id, headers=alice)
    for headers in (bearer(app_client, "bob"), {}, bearer(app_client, "alice", scope="chat")):
        assert app_client.get(f"/v1/batches/{batch_id}", headers=headers).status_code == 404
        assert app_client.get(f"/v1/batches/{batch_id}/output", headers=headers).status_code == 404
        assert app_client.post(f"/v1/batches/{batch_id}/cancel", json={}, headers=headers).status_code == 404
        assert app_client.get("/v1/batches", headers=headers).json()["data"] == []
    agent_only = bearer(app_client, "alice", scope="project", target="p1")
    assert create(app_client, [line("a", "hi")], headers=agent_only).status_code == 403


# --------------------------------------------------------------------------- #
# Priority and cancellation
# --------------------------------------------------------------------------- #

class Residency:
    turn_active = True


def test_a_persons_chat_turn_goes_first(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    echo = EchoModel()
    use_models(services, monkeypatch, echo)
    switch_on(services)
    residency = Residency()
    monkeypatch.setattr(services, "residency", residency)
    monkeypatch.setattr(batch_worker, "POLL_S", 0.02)
    batch_id = create(app_client, [line("a", "hi")]).json()["id"]
    time.sleep(0.4)
    waiting = app_client.get(f"/v1/batches/{batch_id}").json()
    assert waiting["status"] == "in_progress" and waiting["request_counts"]["completed"] == 0 and echo.prompts == []
    residency.turn_active = False                                       # the chat turn ended
    assert wait_status(app_client, batch_id)["request_counts"]["completed"] == 1


def test_cancel_keeps_the_finished_results_and_is_idempotent(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    echo = EchoModel(block={"slow"})
    use_models(services, monkeypatch, echo)
    switch_on(services)
    batch_id = create(app_client, [line("a", "fast"), line("b", "slow"), line("c", "never")]).json()["id"]
    wait_for(lambda: echo.prompts == ["fast", "slow"], "the second request to start")
    assert [item["custom_id"] for item in output(app_client, batch_id)] == ["a"]        # partial output
    cancelled = app_client.post(f"/v1/batches/{batch_id}/cancel", json={}).json()
    assert cancelled["status"] in ("cancelling", "cancelled")
    done = wait_status(app_client, batch_id, done=("cancelled",))
    assert done["cancelled_at"] and done["request_counts"] == {"total": 3, "completed": 1, "failed": 2}
    lines = output(app_client, batch_id)
    assert lines[0]["response"]["status_code"] == 200
    assert [item["error"]["code"] for item in lines[1:]] == ["batch_cancelled", "batch_cancelled"]
    assert app_client.post(f"/v1/batches/{batch_id}/cancel", json={}).json()["status"] == "cancelled"
    assert echo.prompts == ["fast", "slow"]                             # "never" never ran
    finished = create(app_client, [line("d", "fast")]).json()["id"]
    wait_status(app_client, finished)
    assert app_client.post(f"/v1/batches/{finished}/cancel", json={}).status_code == 400


# --------------------------------------------------------------------------- #
# Restart
# --------------------------------------------------------------------------- #

def test_a_restart_keeps_finished_results_and_never_runs_them_again(isolated_settings, monkeypatch):
    first = EchoModel(block={"cut"})
    with engine(monkeypatch, first) as client:
        batch_id = create(client, [line("ok", "one"), line("bad", "two", model="no-such:1b"), line("cut", "cut"),
                                   line("last", "four")]).json()["id"]
        wait_for(lambda: first.prompts == ["one", "cut"], "the third request to start")
        before = output(client, batch_id)
    # the engine stopped under the third request: two results on disk, its attempt counted, no result for it
    assert [item["custom_id"] for item in before] == ["ok", "bad"]
    second = EchoModel()
    with engine(monkeypatch, second) as client:
        done = wait_status(client, batch_id)
        after = output(client, batch_id)
    assert done["status"] == "completed" and done["request_counts"] == {"total": 4, "completed": 3, "failed": 1}
    assert after[:2] == before                                          # the stored results, untouched
    assert [item["custom_id"] for item in after] == ["ok", "bad", "cut", "last"]
    assert second.prompts == ["cut", "four"]                            # only the requests without a result ran


def test_a_request_cut_twice_is_failed_not_run_a_third_time(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    echo = EchoModel()
    use_models(services, monkeypatch, echo)
    switch_on(services)
    store = store_for(services)
    now = int(time.time())
    record = {"id": "batch_" + "c" * 32, "object": "batch", "endpoint": RESPONSES, "status": "in_progress",
              "created_at": now, "expires_at": now + 86400, "request_counts": {"total": 2, "completed": 0, "failed": 0},
              "account": GUEST, "key_id": None, "scope": "full", "owner": True, "attempts": {"0": 2}}
    store.create(record, [line("cut", "cut"), line("next", "next")])
    done = wait_status(app_client, record["id"])                        # the read starts the worker
    lines = output(app_client, record["id"])
    assert lines[0]["error"]["code"] == "interrupted" and lines[1]["response"]["status_code"] == 200
    assert done["request_counts"] == {"total": 2, "completed": 1, "failed": 1} and echo.prompts == ["next"]


# --------------------------------------------------------------------------- #
# Webhooks
# --------------------------------------------------------------------------- #

def test_webhook_retry_resends_the_stored_event_and_never_reruns_the_model(app_client, monkeypatch):
    from engine.core.platform import http_client

    services = app_client.app_ref.state.services
    echo = EchoModel()
    use_models(services, monkeypatch, echo)
    switch_on(services, event_webhooks=["receiver"])
    services.settings.integrations["webhooks"] = {"enabled": True, "max_attempts": 1, "timeout_s": 5}
    endpoint, secret = services.webhooks.create("receiver", "http://127.0.0.1:9/hook", allow_lan=True)
    received = []

    def receiver(request: httpx.Request) -> httpx.Response:                # fails once, then accepts
        received.append(request)
        return httpx.Response(500 if len(received) == 1 else 200)

    monkeypatch.setattr(http_client, "make_client",
                        lambda *args, **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(receiver)))
    batch_id = create(app_client, [line("a", "hi")]).json()["id"]
    wait_status(app_client, batch_id)
    path = event_outbox.root_of(services) / f"{event_outbox.event_id('batch.completed', batch_id)}.json"
    first_try = wait_for(lambda: path.exists() and json.loads(path.read_text())["deliveries"][endpoint["id"]]
                         .get("last"), "the first delivery")
    assert first_try == "HTTP 500" and len(received) == 1
    assert app_client.portal.call(event_outbox.flush, services) == 0          # not due yet: nothing sent
    later = time.time() + event_outbox.BACKOFF_S[0] + 1
    assert app_client.portal.call(event_outbox.flush, services, None, later) == 1
    assert app_client.portal.call(event_outbox.flush, services, None, later + 3600) == 0   # delivered: never again
    assert len(received) == 2 and received[0].content == received[1].content
    event = json.loads(received[1].content)
    assert event["type"] == "batch.completed" and event["data"] == {"id": batch_id, "status": "completed"}
    assert set(event) == {"id", "delivery_id", "object", "type", "created_at", "data"}
    for request in received:
        assert request.headers[DELIVERY_HEADER] == event["id"]
        assert verify_signature(secret, request.headers[TIMESTAMP_HEADER], request.headers[SIGNATURE_HEADER],
                                request.content)
    assert echo.prompts == ["hi"]                                       # the retries never ran the model
    state = json.loads(path.read_text())["deliveries"][endpoint["id"]]
    assert state["state"] == "delivered" and state["attempts"] == 2


def test_events_only_when_opted_in_and_for_background_responses(app_client, monkeypatch):
    services = app_client.app_ref.state.services
    use_models(services, monkeypatch, EchoModel())
    switch_on(services, stored_responses=True)
    monkeypatch.setattr(event_outbox, "kick", lambda services: None)    # nothing sent here: only what is written
    batch_id = create(app_client, [line("a", "hi")]).json()["id"]
    wait_status(app_client, batch_id)
    assert not event_outbox.root_of(services).exists()                  # not opted in: nothing written
    services.settings.integrations["webhooks"] = {"enabled": True}
    endpoint, _ = services.webhooks.create("receiver", "http://127.0.0.1:9/hook", allow_lan=True)
    services.settings.integrations["openai_api"]["event_webhooks"] = [endpoint["id"]]
    queued = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "later", "store": True,
                                                    "background": True}).json()
    path = event_outbox.root_of(services) / f"{event_outbox.event_id('response.completed', queued['id'])}.json"
    record = wait_for(lambda: path.exists() and json.loads(path.read_text()), "the response event")
    assert record["payload"]["data"] == {"id": queued["id"], "status": "completed"}
    assert record["deliveries"] == {endpoint["id"]: {"state": "pending", "attempts": 0, "next_at": 0.0, "last": ""}}
    other = create(app_client, [line("b", "hi")], headers=bearer(app_client, "alice")).json()["id"]
    wait_status(app_client, other, headers=bearer(app_client, "alice"))
    assert not (event_outbox.root_of(services) / f"{event_outbox.event_id('batch.completed', other)}.json").exists()
