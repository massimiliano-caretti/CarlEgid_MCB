"""A chat's summary never carries the model's reasoning, and a stuck embedding of a turn's short texts costs one short
wait (never a stray </think> in the system prompt, nor one long wait after the other before the first word)."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.llm.backends import embed_guard
from engine.llm.backends.ollama_client import OllamaClient, OllamaError
from engine.memory.short_term_memory import without_reasoning


@pytest.mark.parametrize("stored, expected", [
    ("We need to summarize.\n</think>\n- Trip to Bologna", "- Trip to Bologna"),
    ("<think>plan</think>- Trip", "- Trip"),
    ("- Trip\n<think>never closed", "- Trip"),
    ("- Trip to Bologna", "- Trip to Bologna"),
    ("", ""),
])
def test_only_the_summary_is_left(stored, expected):
    assert without_reasoning(stored) == expected


def test_a_stuck_short_embedding_is_one_wait_then_the_text_search_answers(monkeypatch):
    calls = []

    def stuck(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("stuck", request=request)

    client = OllamaClient("http://ollama.test")
    monkeypatch.setattr(client, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(stuck)))

    async def run():
        with pytest.raises(httpx.TimeoutException):
            await client.embed("bge-m3", ["one request"])
        with pytest.raises(OllamaError, match="paused"):
            await client.embed("bge-m3", ["another request"])
        monkeypatch.setattr(embed_guard.time, "monotonic", lambda: client.embed_guard.paused_until + 1)
        with pytest.raises(httpx.TimeoutException):               # the pause ends
            await client.embed("bge-m3", ["a later request"])

    asyncio.run(run())
    assert len(calls) == 2
