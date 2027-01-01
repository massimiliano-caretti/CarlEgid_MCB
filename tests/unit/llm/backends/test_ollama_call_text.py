"""The text of a tool call Ollama's parser holds back is asked for as log-probabilities (agent.cut_write_resume)."""

from __future__ import annotations

import asyncio
import json

import httpx

from engine.llm.backends.ollama_client import OllamaClient


def _payload(options):
    sent = []

    def handler(request):
        if request.url.path == "/api/chat":
            sent.append(json.loads(request.content))
            return httpx.Response(200, text=json.dumps({"message": {"content": ""}, "done": True}) + "\n")
        return httpx.Response(200, json={"models": []})

    async def go():
        client = OllamaClient("http://127.0.0.1:1")
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client._client = lambda: http
        async for _ in client.chat_stream("m", [{"role": "user", "content": "x"}], options=options):
            pass

    asyncio.run(go())
    return sent[0]


def test_the_option_becomes_the_documented_field_and_never_reaches_the_options():
    asked = _payload({"num_ctx": 4096, "num_predict": 100, "call_text": True})
    assert asked["logprobs"] is True and "call_text" not in asked["options"]


def test_without_it_the_request_is_as_before():
    assert "logprobs" not in _payload({"num_ctx": 4096, "num_predict": 100})
