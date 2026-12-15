"""
A63-05: multiplexed /v1/responses on a WebSocket, through the real route (fake models, no Ollama).
Off by default (the handshake is refused). On: the SSE events with the same order and shape plus stream ids and
cursors, two streams side by side, one cancelled while the other goes on, a dropped client resuming from its cursor
without a second model call, steering an agent turn at its next safe point, forks, the caller's own streams only,
and the bounds.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from engine.api.compat import responses_streams
from engine.api.compat.responses_store import Caller
from engine.api.compat.responses_streams import STREAMS, Stream
from engine.security.auth.api_keys import KEY_PREFIX
from tests.unit.api.compat.test_responses_stateful import CODEX_STREAM_EVENTS, bearer, user_key
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, parse_sse, text_chunks

URL = "ws://127.0.0.1/v1/responses"     # the Host of this computer (the gate's DNS-rebinding check)
HTTP_URL = "/v1/responses"
STEER_PREFIX = "[Message sent while you were working] "


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    for stream in list(STREAMS._streams.values()):
        STREAMS.forget(stream)


def switch_on(client, **extra):
    section = client.app_ref.state.services.settings.integrations.setdefault("openai_api", {})
    section.update({"responses_websocket": True, **extra})


def gated_model(client, monkeypatch, gates: dict[str, threading.Event]) -> list[str]:
    """A local model that writes "<prompt>:start", waits for the prompt's gate (if any), then " end"."""
    calls: list[str] = []

    async def chat_stream(model, messages, tools=None, think=None, options=None):
        prompt = messages[-1]["content"]
        calls.append(prompt)
        yield {"message": {"content": f"{prompt}:start"}}
        gate = gates.get(prompt)
        while gate is not None and not gate.is_set():
            await asyncio.sleep(0.01)
        yield {"message": {"content": " end"}}
        yield {"done": True, "done_reason": "stop", "prompt_eval_count": 3, "eval_count": 2, "message": {}}

    monkeypatch.setattr(client.app_ref.state.services.ollama, "chat_stream", chat_stream)
    return calls


def read_until(ws, stop, limit: int = 400) -> list[dict]:
    frames = []
    for _ in range(limit):
        frames.append(ws.receive_json())
        if stop(frames[-1]):
            return frames
    raise AssertionError(f"no end after {limit} frames: {frames[-3:]}")


def ended(stream_id: str | None = None):
    return lambda frame: frame["type"] == "stream.ended" and stream_id in (None, frame["stream_id"])


def of(frames: list[dict], stream_id: str) -> list[dict]:
    return [frame for frame in frames if frame.get("stream_id") == stream_id and "cursor" in frame]


def text_of(frames: list[dict]) -> str:
    return "".join(frame["delta"] for frame in frames if frame["type"] == "response.output_text.delta")


def create(ws, prompt: str, request_id: str | None = None, **fields) -> str:
    ws.send_json({"type": "response.create", "model": LOCAL_MODEL, "input": prompt,
                  **({"request_id": request_id} if request_id else {}), **fields})
    frame = ws.receive_json()
    assert frame["type"] == "stream.created" and frame["cursor"] == 0, frame
    return frame["stream_id"]


# --------------------------------------------------------------------------- #
# Off, the handshake, the SSE shape
# --------------------------------------------------------------------------- #

def test_off_by_default_the_handshake_is_refused(app_client):
    with pytest.raises(WebSocketDisconnect) as refused:
        with app_client.websocket_connect(URL):
            pass
    assert refused.value.code == 4404
    app_client.fake.scripts = [text_chunks("Hi", " there")]          # the HTTP route is untouched
    events = parse_sse(app_client.post(HTTP_URL, json={"model": LOCAL_MODEL, "input": "hi", "stream": True}).text)
    assert [name for name, _ in events] == CODEX_STREAM_EVENTS


def test_a_browser_page_and_a_wrong_key_are_refused(app_client):
    switch_on(app_client)
    for headers, code in (({"origin": "https://example.org"}, 4403), (bearer(KEY_PREFIX + "wrong"), 4401)):
        with pytest.raises(WebSocketDisconnect) as refused:
            with app_client.websocket_connect(URL, headers=headers):
                pass
        assert refused.value.code == code


def test_sse_events_keep_their_order_and_shape_on_the_websocket(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("Hi", " there"), text_chunks("Hi", " there")]
    sse = parse_sse(app_client.post(HTTP_URL, json={"model": LOCAL_MODEL, "input": "hi", "stream": True}).text)
    with app_client.websocket_connect(URL) as ws:
        stream_id = create(ws, "hi", request_id="r-1")
        frames = read_until(ws, ended(stream_id))
    events = [frame for frame in frames if frame["type"] != "stream.ended"]
    assert [frame["type"] for frame in events] == [name for name, _ in sse] == CODEX_STREAM_EVENTS
    for frame, (_, payload) in zip(events, sse):
        assert set(frame) - {"stream_id", "cursor"} == set(payload)
        assert frame["sequence_number"] == payload["sequence_number"]
    assert [frame["cursor"] for frame in frames] == list(range(1, len(frames) + 1))
    assert frames[-1]["status"] == "completed"
    final = events[-1]["response"]
    assert final["output"][0]["content"][0]["text"] == "Hi there" and final["store"] is False


# --------------------------------------------------------------------------- #
# Two streams, cancellation, reconnect
# --------------------------------------------------------------------------- #

def test_two_streams_run_side_by_side_and_cancelling_one_leaves_the_other(app_client, monkeypatch):
    switch_on(app_client)
    gates = {"A": threading.Event(), "B": threading.Event()}
    calls = gated_model(app_client, monkeypatch, gates)
    with app_client.websocket_connect(URL) as ws:
        for prompt in ("A", "B"):
            ws.send_json({"type": "response.create", "model": LOCAL_MODEL, "input": prompt, "request_id": prompt})
        ids: dict[str, str] = {}
        started: set[str] = set()

        def both_started(frame):
            if frame["type"] == "stream.created":
                ids[frame["request_id"]] = frame["stream_id"]
            if frame["type"] == "response.output_text.delta":
                started.add(frame["stream_id"])
            return len(started) == 2

        read_until(ws, both_started)                                # both are running at once
        first, second = ids["A"], ids["B"]
        assert started == {first, second}
        ws.send_json({"type": "response.cancel", "stream_id": first})
        cancelled = read_until(ws, ended(first))
        assert [f["type"] for f in of(cancelled, first)][-2:] == ["stream.cancelled", "stream.ended"]
        assert of(cancelled, first)[-1]["status"] == "cancelled"
        ws.send_json({"type": "response.cancel", "stream_id": first})     # idempotent: nothing more happens
        gates["B"].set()
        rest = read_until(ws, ended(second))
        assert of(rest, first) == []
        done = next(frame for frame in rest if frame["type"] == "response.completed")
        assert done["stream_id"] == second and of(rest, second)[-1]["status"] == "completed"
        assert done["response"]["output"][0]["content"][0]["text"] == "B:start end"
    assert sorted(calls) == ["A", "B"]


def test_a_dropped_client_resumes_from_its_cursor_without_a_second_run(app_client, monkeypatch):
    switch_on(app_client)
    gate = threading.Event()
    calls = gated_model(app_client, monkeypatch, {"slow": gate})
    with app_client.websocket_connect(URL) as ws:
        stream_id = create(ws, "slow")
        before = read_until(ws, lambda frame: frame["type"] == "response.output_text.delta")
    cursor = before[-1]["cursor"]
    gate.set()                                                      # it goes on with nobody connected
    for _ in range(200):
        if not STREAMS._streams[stream_id].running:
            break
        time.sleep(0.02)
    with app_client.websocket_connect(URL) as ws:
        ws.send_json({"type": "stream.resume", "stream_id": stream_id, "cursor": cursor})
        resumed = ws.receive_json()
        assert resumed["type"] == "stream.resumed" and resumed["cursor"] == cursor
        after = read_until(ws, ended(stream_id))
    assert [frame["cursor"] for frame in after] == list(range(cursor + 1, cursor + 1 + len(after)))
    assert text_of(before + after) == "slow:start end" and after[-1]["status"] == "completed"
    assert calls == ["slow"]                                        # the model ran once


def test_a_cursor_older_than_the_ring_gets_a_snapshot():
    stream = Stream(Caller("a"), {"model": LOCAL_MODEL}, ring_size=3)
    for index in range(5):
        stream.push({"type": "response.output_text.delta", "delta": str(index)})
    assert stream.since(0, 10) == ([], 0, True)
    frames, cursor, gap = stream.since(1, 10)
    assert not gap and cursor == 4 and [json.loads(f)["delta"] for f in frames] == ["2", "3", "4"]
    snapshot = json.loads(stream.snapshot())
    assert snapshot["type"] == "stream.snapshot" and snapshot["cursor"] == 4 and snapshot["status"] == "running"


def test_a_stream_nobody_comes_back_for_is_cancelled_and_forgotten(app_client, monkeypatch):
    switch_on(app_client, responses_websocket_resume_s=0)
    gated_model(app_client, monkeypatch, {"never": threading.Event()})
    with app_client.websocket_connect(URL) as ws:
        stream_id = create(ws, "never")
        read_until(ws, lambda frame: frame["type"] == "response.output_text.delta")
        stream = STREAMS._streams[stream_id]
    for _ in range(200):
        if stream.status == "cancelled" and stream_id not in STREAMS._streams:
            break
        time.sleep(0.02)
    assert stream.status == "cancelled" and stream_id not in STREAMS._streams


# --------------------------------------------------------------------------- #
# Steering, forks, ownership, bounds
# --------------------------------------------------------------------------- #

def test_a_steer_reaches_the_next_safe_point_and_is_acknowledged(app_client, monkeypatch):
    switch_on(app_client)
    runner = app_client.app_ref.state.chat_runner
    inbox: list[tuple[str, str]] = []

    def interject(conversation_id, text, attachment_ids=None):
        inbox.append((conversation_id, text))
        return True

    async def stream_turn(turn, detach_on_disconnect=True):
        yield f"data: {json.dumps({'type': 'token', 'text': 'Working'})}\n\n"
        while len(inbox) < 2:                                       # the loop reaches a safe point later
            await asyncio.sleep(0.01)
        message = {"id": "m1", "role": "user", "content": STEER_PREFIX + inbox[0][1]}
        yield f"data: {json.dumps({'type': 'user_interjection', 'message': message})}\n\n"
        yield f"data: {json.dumps({'type': 'token', 'text': ' turned left'})}\n\n"
        yield 'data: {"type": "done"}\n\n'

    monkeypatch.setattr(runner, "stream_turn", stream_turn)
    monkeypatch.setattr(runner, "interject", interject)
    with app_client.websocket_connect(URL) as ws:
        ws.send_json({"type": "response.create", "model": "carlegid", "input": "walk"})
        stream_id = ws.receive_json()["stream_id"]
        read_until(ws, lambda frame: frame["type"] == "response.output_text.delta")
        ws.send_json({"type": "response.steer", "stream_id": stream_id, "text": "go left", "steer_id": "s1"})
        ws.send_json({"type": "response.steer", "stream_id": stream_id, "text": "and stop", "steer_id": "s2"})
        frames = read_until(ws, ended(stream_id))
        kinds = [(f["type"], f.get("steer_id")) for f in frames if f["type"].startswith("response.steer")]
        assert kinds == [("response.steer.accepted", "s1"), ("response.steer.accepted", "s2"),
                         ("response.steer.applied", "s1"), ("response.steer.not_applied", "s2")]
        applied = next(f["cursor"] for f in frames if f["type"] == "response.steer.applied")
        later = next(f["cursor"] for f in frames if f.get("delta") == " turned left")
        assert applied < later and inbox[0][0] == STREAMS._streams[stream_id].conversation_id
        ws.send_json({"type": "response.steer", "stream_id": stream_id, "text": "too late"})
        assert ws.receive_json()["error"]["code"] == "stream_finished"
        gate = threading.Event()
        gated_model(app_client, monkeypatch, {"x": gate})
        local = create(ws, "x")                                     # a local model: no safe point to steer at
        ws.send_json({"type": "response.steer", "stream_id": local, "text": "go"})
        refused = read_until(ws, lambda frame: frame["type"] == "error")[-1]
        assert refused["error"]["code"] == "steer_unsupported" and refused["stream_id"] == local
        gate.set()
        read_until(ws, ended(local))


def test_a_fork_starts_from_what_its_caller_can_read(app_client):
    switch_on(app_client)
    app_client.fake.scripts = [text_chunks("Paris."), text_chunks("Rome.")]
    with app_client.websocket_connect(URL) as ws:
        source = create(ws, "Capital of France?", instructions="Be brief.")
        read_until(ws, ended(source))
        ws.send_json({"type": "response.fork", "stream_id": source, "input": "And of Italy?", "request_id": "f1"})
        created = ws.receive_json()
        assert created["type"] == "stream.created" and created["forked_from"] == source and created["request_id"] == "f1"
        fork = read_until(ws, ended(created["stream_id"]))
    assert text_of(fork) == "Rome."
    sent = app_client.fake.calls[-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert [m["content"] for m in sent] == ["Be brief.", "Capital of France?", "Paris.", "And of Italy?"]


def test_only_the_owner_resumes_steers_cancels_or_forks_a_stream(app_client, monkeypatch):
    switch_on(app_client)
    gate = threading.Event()
    gated_model(app_client, monkeypatch, {"mine": gate})
    alice, bob = user_key(app_client, "alice"), user_key(app_client, "bob")
    scoped = user_key(app_client, "alice", scope="chat")
    with app_client.websocket_connect(URL, headers=bearer(alice)) as ws:
        stream_id = create(ws, "mine")
        read_until(ws, lambda frame: frame["type"] == "response.output_text.delta")
        for headers in (bearer(bob), bearer(scoped), {}):         # another account, another key, the local client
            with app_client.websocket_connect(URL, headers=headers) as other:
                for message in ({"type": "stream.resume", "cursor": -1}, {"type": "response.cancel"},
                                {"type": "response.steer", "text": "x"}, {"type": "response.fork", "input": "x"}):
                    other.send_json({**message, "stream_id": stream_id})
                    assert other.receive_json()["error"]["code"] == "not_found"
        assert STREAMS._streams[stream_id].running
        gate.set()
        assert read_until(ws, ended(stream_id))[-1]["status"] == "completed"


def test_bounds_and_malformed_messages(app_client, monkeypatch):
    switch_on(app_client, responses_websocket_streams=1)
    gate = threading.Event()
    gated_model(app_client, monkeypatch, {"one": gate})
    with app_client.websocket_connect(URL) as ws:
        stream_id = create(ws, "one")
        checks = [({"type": "response.create", "model": LOCAL_MODEL, "input": "two"}, "too_many_streams"),
                  ({"type": "nope"}, "unknown_type"), ([1, 2], "invalid_message"),
                  ({"type": "stream.resume", "stream_id": stream_id, "cursor": 10_000}, "invalid_cursor"),
                  ({"type": "response.steer", "stream_id": stream_id, "text": ""}, "invalid_value"),
                  ({"type": "response.fork", "stream_id": stream_id, "input": 5}, "invalid_message")]
        for message, code in checks:
            ws.send_json(message)
            assert read_until(ws, lambda frame: frame["type"] == "error")[-1]["error"]["code"] == code
        ws.send_text("{not json")
        assert read_until(ws, lambda frame: frame["type"] == "error")[-1]["error"]["code"] == "invalid_message"
        gate.set()
        read_until(ws, ended(stream_id))
        ws.send_json({"type": "response.create", "model": LOCAL_MODEL, "input": "x", "background": True})
        assert read_until(ws, lambda frame: frame["type"] == "error")[-1]["error"]["code"] == "unsupported_parameter"
    assert responses_streams.mux_settings(app_client.app_ref.state.services).max_streams == 1


def test_a_stored_stream_is_read_back_over_http(app_client):
    switch_on(app_client, stored_responses=True)
    app_client.fake.scripts = [text_chunks("kept")]
    with app_client.websocket_connect(URL) as ws:
        stream_id = create(ws, "remember", store=True)
        frames = read_until(ws, ended(stream_id))
    final = next(f for f in frames if f["type"] == "response.completed")["response"]
    assert final["store"] is True and final["background"] is False
    stored = app_client.get(f"/v1/responses/{final['id']}").json()
    assert stored["status"] == "completed" and stored["output"][0]["content"][0]["text"] == "kept"
