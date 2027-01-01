"""
Explicit prompt-cache retention on /v1/chat/completions (A63-08, engine/llm/engines/cache_retention.py): off by default
the field goes to the backend as before; on, each engine honors only what it can as configured (a 400 otherwise), the
field is taken out of the forwarded body, residency and engine never change, and the retention is reported apart
from the backend's measured hits, scoped to one account and one model.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

from engine.llm.engines import LLAMACPP, OLLAMA, cache_retention as cr


def settings(keep_alive="30m", on=True):
    return SimpleNamespace(ollama=SimpleNamespace(keep_alive=keep_alive),
                           integrations={"openai_api": {"prompt_cache_retention": on}})


# --------------------------------------------------------------------------- #
# The capability table and the check
# --------------------------------------------------------------------------- #

def test_each_engine_advertises_only_what_it_can_honor():
    assert cr.supported(OLLAMA, settings("30m")) == ["in_memory", "5m", "30m"]
    assert cr.supported(OLLAMA, settings("12h")) == ["in_memory", "5m", "30m", "1h", "12h"]
    assert cr.supported(OLLAMA, settings("-1")) == list(cr.RETENTIONS)                  # kept forever: every one
    assert cr.supported(OLLAMA, settings("0")) == ["in_memory"]                         # unloaded at once
    assert cr.supported(OLLAMA, settings("nonsense")) == ["in_memory"]                  # unreadable: no promise
    assert cr.supported(LLAMACPP, settings("-1")) == ["in_memory"]                      # slots: no duration
    assert cr.supported(cr.AGENT, settings("-1")) == ["in_memory"]


def test_supported_and_unsupported_values_are_handled_explicitly():
    assert cr.check("30m", OLLAMA, settings("30m")).seconds == 1800
    assert cr.check("in_memory", LLAMACPP, settings()).seconds == 0
    with pytest.raises(cr.RetentionError) as unsupported:
        cr.check("12h", OLLAMA, settings("30m"))
    assert unsupported.value.code == "unsupported_prompt_cache_retention"
    assert "in_memory, 5m, 30m" in str(unsupported.value) and "keep_alive" in str(unsupported.value)
    with pytest.raises(cr.RetentionError) as slot:
        cr.check("5m", LLAMACPP, settings("-1"))
    assert slot.value.code == "unsupported_prompt_cache_retention"
    for bad in ("forever", 30, None, "24H"):
        with pytest.raises(cr.RetentionError) as unknown:
            cr.check(bad, OLLAMA, settings("-1"))
        assert unknown.value.code == "unknown_prompt_cache_retention"
        assert unknown.value.body()["error"]["param"] == "prompt_cache_retention"


def test_switch_reads_the_settings_dict_and_only_true_turns_it_on():
    assert cr.enabled(settings(on=True)) and not cr.enabled(settings(on=False))
    assert not cr.enabled(SimpleNamespace(integrations={})) and not cr.enabled(settings(on="yes"))


def test_the_ledger_is_scoped_to_account_and_model_and_forgets_expired_windows():
    now = [1000.0]
    ledger = cr.Ledger(clock=lambda: now[0])
    thirty = cr.Retention("30m", OLLAMA, 1800)
    first = ledger.open("a", "m1", thirty)
    assert first["renewed"] is False and first["expires_at"] == 2800 and first["retained_for_s"] == 1800
    assert first["survives_restart"] is False and "cached_tokens" not in first                 # not the hits
    assert ledger.open("a", "m1", thirty)["renewed"] is True
    assert ledger.open("b", "m1", thirty)["renewed"] is False                                    # another account
    assert ledger.open("a", "m2", thirty)["renewed"] is False                                    # another model
    now[0] += 1801                                                                               # past its end
    assert ledger.open("a", "m1", thirty)["renewed"] is False
    in_memory = ledger.open("a", "m1", cr.Retention("in_memory", OLLAMA, 0))
    assert in_memory["expires_at"] is None and in_memory["retained_for_s"] is None
    assert cr.Ledger(clock=lambda: now[0]).open("a", "m1", thirty)["renewed"] is False          # a restart: nothing
    small = cr.Ledger(clock=lambda: now[0], size=2)
    for name in ("x", "y", "z"):
        small.open("a", name, thirty)
    assert small.open("a", "x", thirty)["renewed"] is False                                      # the oldest went


def test_accounts_differ_by_user_and_key():
    owner = cr.account_of(None)
    one = cr.account_of(SimpleNamespace(user_id="u1", key_id="k1"))
    assert owner == "owner" and one != cr.account_of(SimpleNamespace(user_id="u2", key_id="k1"))
    assert cr.account_of(SimpleNamespace(user_id=None, key_id="k1")) != cr.account_of(
        SimpleNamespace(user_id=None, key_id="k2"))


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings, monkeypatch):
    from engine.api.compat import openai as routes
    from engine.main import create_app

    app = create_app()
    sent: list[dict] = []

    async def fake_ollama(body, services):
        sent.append(dict(body))
        if body.get("stream"):
            async def chunks():
                yield b"data: {}\n\n"
            return StreamingResponse(chunks(), media_type="text/event-stream")
        return JSONResponse({"object": "chat.completion", "choices": [],
                             "usage": {"prompt_tokens": 9, "prompt_tokens_details": {"cached_tokens": 4}}})

    monkeypatch.setattr(routes, "forward_to_ollama", fake_ollama)
    monkeypatch.setattr(routes, "served_by_llamacpp", lambda services, body: body.get("model") == "gguf")

    async def fake_llamacpp(body, services):
        sent.append(dict(body))
        return JSONResponse({"usage": {"prompt_tokens": 3}})

    monkeypatch.setattr(routes, "_to_llamacpp", fake_llamacpp)
    monkeypatch.setattr(cr, "LEDGER", cr.Ledger())
    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        test_client.app_ref, test_client.sent = app, sent
        app.state.services.settings.ollama.keep_alive = "30m"
        yield test_client


def switch(client, on: bool):
    client.app_ref.state.services.settings.integrations.setdefault("openai_api", {})["prompt_cache_retention"] = on


def test_off_by_default_the_field_is_forwarded_as_before(client):
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "prompt_cache_retention": "24h"}
    answer = client.post("/v1/chat/completions", json=body)
    assert answer.status_code == 200 and client.sent[-1] == body
    assert "prompt_cache_retention" not in answer.json()["usage"] and cr.HEADER.lower() not in answer.headers


def test_without_the_field_the_default_path_is_unchanged_when_on(client):
    switch(client, True)
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    answer = client.post("/v1/chat/completions", json=body)
    assert client.sent[-1] == body and answer.json()["usage"] == {"prompt_tokens": 9,
                                                                   "prompt_tokens_details": {"cached_tokens": 4}}
    assert cr.HEADER.lower() not in answer.headers


def test_on_a_supported_value_is_reported_apart_from_the_hits(client):
    switch(client, True)
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "prompt_cache_retention": "30m"}
    answer = client.post("/v1/chat/completions", json=body)
    assert answer.status_code == 200
    assert "prompt_cache_retention" not in client.sent[-1]                       # the backend never sees it
    usage = answer.json()["usage"]
    assert usage["prompt_tokens_details"] == {"cached_tokens": 4}               # the measured hits, untouched
    report = usage["prompt_cache_retention"]
    assert report["requested"] == "30m" and report["engine"] == OLLAMA and report["renewed"] is False
    assert answer.headers[cr.HEADER].startswith("30m; engine=ollama; expires_at=")
    again = client.post("/v1/chat/completions", json=body).json()["usage"]["prompt_cache_retention"]
    assert again["renewed"] is True
    streamed = client.post("/v1/chat/completions", json={**body, "stream": True})
    assert streamed.status_code == 200 and streamed.headers[cr.HEADER].startswith("30m; engine=ollama")
    assert client.app_ref.state.services.settings.ollama.keep_alive == "30m"   # residency unchanged


def test_on_an_unsupported_value_is_a_clear_400_and_nothing_is_sent(client):
    switch(client, True)
    longer = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "prompt_cache_retention": "12h"}
    answer = client.post("/v1/chat/completions", json=longer)
    assert answer.status_code == 400 and client.sent == []
    error = answer.json()["error"]
    assert error["code"] == "unsupported_prompt_cache_retention" and "in_memory, 5m, 30m" in error["message"]
    slot = client.post("/v1/chat/completions", json={**longer, "model": "gguf", "prompt_cache_retention": "5m"})
    assert slot.status_code == 400 and client.sent == []                        # llama-server: no other engine tried
    unknown = client.post("/v1/chat/completions", json={**longer, "prompt_cache_retention": "forever"})
    assert unknown.json()["error"]["code"] == "unknown_prompt_cache_retention"
    kept = client.post("/v1/chat/completions", json={**longer, "model": "gguf", "prompt_cache_retention": "in_memory"})
    assert kept.status_code == 200 and kept.json()["usage"]["prompt_cache_retention"]["engine"] == LLAMACPP


def test_the_agent_honors_in_memory_only(client, monkeypatch):
    switch(client, True)
    runner = client.app_ref.state.chat_runner

    async def stream_turn(turn, detach_on_disconnect=True):
        yield f"data: {json.dumps({'type': 'token', 'text': 'ok'})}\n\n"
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(runner, "stream_turn", stream_turn)
    body = {"model": "carlegid", "messages": [{"role": "user", "content": "hi"}], "prompt_cache_retention": "30m"}
    assert client.post("/v1/chat/completions", json=body).status_code == 400
    answer = client.post("/v1/chat/completions", json={**body, "prompt_cache_retention": "in_memory"})
    assert answer.status_code == 200 and answer.json()["usage"]["prompt_cache_retention"]["engine"] == cr.AGENT


def test_the_engines_table_lists_retentions_only_when_on(client, monkeypatch):
    import asyncio

    from engine.llm.engines.registry import selector_of

    selector = selector_of(client.app_ref.state.services)

    async def row(*args):
        return {"name": args[0] if args else OLLAMA}

    async def no_vram():
        return {}

    monkeypatch.setattr(selector, "_ollama_row", row)
    monkeypatch.setattr(selector, "_llamacpp_row", lambda: {"name": LLAMACPP})
    monkeypatch.setattr(selector, "_server_row", row)
    monkeypatch.setattr(selector, "_vram_by_pid", no_vram)
    switch(client, False)
    assert all("prompt_cache_retention" not in found for found in asyncio.run(selector.engines()))
    switch(client, True)
    by_name = {found["name"]: found["prompt_cache_retention"] for found in asyncio.run(selector.engines())}
    assert by_name[OLLAMA] == ["in_memory", "5m", "30m"] and by_name[LLAMACPP] == ["in_memory"]
    assert all(value == ["in_memory"] for name, value in by_name.items() if name not in (OLLAMA,))
