"""
I218 P1-1b engine/api/disconnect.py: a non-streaming request whose client hangs up stops its work at once (event
driven: the ASGI "http.disconnect" message), and a client that stays gets the work's result / error unchanged.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from starlette.requests import Request

from engine.api.disconnect import CLIENT_GONE_STATUS, ClientGone, answer_unless_disconnected, unless_disconnected


def _request(body: dict, hang_up_after: float | None) -> Request:
    """A POST whose client sends the body, then disconnects after `hang_up_after` s (None: stays to the end)."""
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}
        if hang_up_after is None:
            await asyncio.Event().wait()
        await asyncio.sleep(hang_up_after)
        return {"type": "http.disconnect"}

    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}, receive)


class Work:
    def __init__(self, seconds: float, result="answer", error: Exception | None = None):
        self.seconds, self.result, self.error, self.cancelled = seconds, result, error, False

    async def __call__(self):
        try:
            await asyncio.sleep(self.seconds)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.error:
            raise self.error
        return self.result


def test_a_client_that_hangs_up_stops_the_work_at_once():
    async def scenario():
        request = _request({"x": 1}, hang_up_after=0.05)
        await request.json()
        work = Work(30)
        started = asyncio.get_running_loop().time()
        with pytest.raises(ClientGone):
            await unless_disconnected(request, work())
        return work, asyncio.get_running_loop().time() - started

    work, elapsed = asyncio.run(scenario())
    assert work.cancelled and elapsed < 1


def test_a_client_that_stays_gets_the_result_or_the_error():
    async def scenario(work):
        request = _request({"x": 1}, hang_up_after=None)
        await request.json()
        return await unless_disconnected(request, work())

    assert asyncio.run(scenario(Work(0.01))) == "answer"
    with pytest.raises(ValueError):
        asyncio.run(scenario(Work(0.01, error=ValueError("model down"))))


def test_the_route_reply_is_an_empty_499():
    async def scenario():
        request = _request({}, hang_up_after=0.01)
        await request.json()
        return await answer_unless_disconnected(request, Work(30)())

    assert asyncio.run(scenario()).status_code == CLIENT_GONE_STATUS


def test_the_anthropic_endpoint_stops_the_local_model_when_the_client_leaves(monkeypatch):
    from engine.api.compat import anthropic

    work = Work(30)
    monkeypatch.setattr(anthropic, "check_api_key", lambda *a, **k: None)
    monkeypatch.setattr(anthropic, "check_raw_model_access", lambda *a, **k: None)
    monkeypatch.setattr(anthropic, "forward_to_model", lambda body, services: work())

    async def scenario():
        request = _request({"model": "m", "messages": [{"role": "user", "content": "hi"}]}, hang_up_after=0.05)
        return await anthropic.create_message(request, services=None, runner=None)

    reply = asyncio.run(scenario())
    assert reply.status_code == CLIENT_GONE_STATUS and work.cancelled
