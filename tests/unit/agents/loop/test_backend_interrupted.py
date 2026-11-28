"""Live 2026-10-24 00:03: llama-server closed the connection mid-answer and the turn ended with no answer."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop.common import MALFORMED_CALL_NOTE
from engine.llm.backends.interruptions import BackendInterrupted
from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner


def test_a_backend_that_stops_mid_answer_is_asked_again_and_paused(services):
    runner, fake = offline_runner(services, [])
    services.ollama.dispatch = SimpleNamespace(_cooldown_until={})
    plain = fake.chat_stream
    broken = {"done": False}

    def chat_stream(model, messages, tools=None, think=None, options=None, **kwargs):
        if broken["done"]:
            return plain(model, messages, tools, think, options, **kwargs)
        broken["done"] = True

        async def stream():
            yield {"message": {"content": "Sto per rispond"}, "done": False}
            raise BackendInterrupted(model, "llama-server error during the answer: peer closed connection")
        return stream()

    services.ollama.chat_stream = chat_stream
    whole = {"message": {"content": "Ecco la risposta completa."}, "done": True}
    events = turn(services, runner, fake, [whole], message="ciao, rispondimi")
    assert not [e for e in events if e.get("type") == "error"]
    cid = next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")
    saved = [m["content"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant" and m["content"]]
    assert saved == ["Ecco la risposta completa."]
    assert services.ollama.dispatch._cooldown_until                  # llama.cpp paused for this model


def test_a_parse_error_on_the_retry_after_an_interruption_is_still_recovered(services):
    """Review 2026-10-29: the retry after an interruption raised a tool-call parse error out of the turn."""
    runner, fake = offline_runner(services, [])
    services.ollama.dispatch = SimpleNamespace(_cooldown_until={})
    plain = fake.chat_stream
    failures = ["interrupted", "parse"]

    def chat_stream(model, messages, tools=None, think=None, options=None, **kwargs):
        if not failures:
            return plain(model, messages, tools, think, options, **kwargs)
        failure = failures.pop(0)

        async def stream():
            if failure == "interrupted":
                yield {"message": {"content": "Sto per rispond"}, "done": False}
                raise BackendInterrupted(model, "llama-server error during the answer: peer closed connection")
            raise RuntimeError("XML syntax error on line 3: element <function> closed by </parameter>")
            yield {}
        return stream()

    services.ollama.chat_stream = chat_stream
    whole = {"message": {"content": "Ecco la risposta completa."}, "done": True}
    events = turn(services, runner, fake, [whole], message="ciao, rispondimi")
    assert not [e for e in events if e.get("type") == "error"]
    cid = next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")
    saved = [m["content"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant" and m["content"]]
    assert saved == ["Ecco la risposta completa."] and failures == []
    assert any(MALFORMED_CALL_NOTE in str(m.get("content")) for request in fake.calls for m in request)
