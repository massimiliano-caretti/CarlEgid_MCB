"""
CRIT-8 and CRIT-9 (owner 2026-12-19, P1), the Python SDK against the fake engine of tests/clients/local_engine_fake.py
(plain HTTP, the real carlegid_client transport):
  - CRIT-8: a stream cut after a text chunk, with no final "done", is INCOMPLETE: is_error, incomplete, the reason;
    the SDK follows the turn again (GET /api/chat/{id}/stream, as the web page reconnects) and a turn followed to its
    end is complete, its text not repeated;
  - CRIT-9: the evidence of a turn is the evidence of THAT turn: the run id the engine names in the turn's stream
    (history event, engine side), never the chat's latest run. An incomplete new turn is never credited with the
    previous run's three passed tests; the engine sends the run id of each turn.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.clients.local_engine_fake import BenchEngine
from tests.support import in_memory_engine  # noqa: F401  (puts integrations/python-client on the path)

from carlegid_client import CarlEgidClient as HttpClient
from carlegid_sdk import CarlEgidClient, CarlEgidOptions
from carlegid_sdk import turn_result as sdk_turn

START = [{"type": "conversation", "conversation": {"id": "c1"}},
         {"type": "history", "messages": [{"id": "u2", "role": "user", "content": "Fix it", "seq": 3}],
          "partial": True, "after_seq": 2, "run_id": "r2"},
         {"type": "message_start", "message_id": "m2", "model": "qwen3"},
         {"type": "token", "text": "Looking at "}]
PREVIOUS = {"run": {"id": "r1", "source": "store", "status": "finished"}, "state": {"files_changed": ["calc.py"]},
            "summary": {}, "timeline": [{"kind": "test", "command": "pytest -q", "passed": 3, "failed": 0, "ok": True}]}


@pytest.fixture()
def fake():
    engines: list[BenchEngine] = []

    def make(script, **kwargs) -> BenchEngine:
        engine = BenchEngine(script, **kwargs)
        engines.append(engine)
        return engine

    yield make
    for engine in engines:
        engine.close()


def _turn(engine, prompt="Fix it"):
    async def run():
        options = CarlEgidOptions(base_url=engine.url, resume="c1")
        async with CarlEgidClient(options, transport=HttpClient(engine.url)) as client:
            await client.query(prompt)
            messages = [message async for message in client.receive_response()]
            measured = await sdk_turn.turn_result(client.transport, "c1", client.last_events)
            return messages[-1], measured
    return asyncio.run(run())


def test_a_stream_cut_after_a_text_chunk_is_incomplete(fake):
    engine = fake(START, runs=[{"id": "r1", "source": "store"}], views={"r1": PREVIOUS})
    result, _ = _turn(engine)
    assert result.incomplete is True and result.is_error is True and result.interrupted is False, result
    assert "before the end of the turn" in result.error and result.result == "Looking at "


def test_a_cut_stream_is_followed_again_to_its_end(fake):
    rest = [{"type": "resume", "after_seq": 2}, {"type": "token", "text": "Looking at "},
            {"type": "token", "text": "calc.py: fixed."},
            {"type": "message_end", "message": {"id": "m2", "content": "Looking at calc.py: fixed."}},
            {"type": "done"}]
    engine = fake(START, resume=rest, runs=[{"id": "r1", "source": "store"}, {"id": "r2", "source": "store"}],
                  views={"r1": PREVIOUS, "r2": {**PREVIOUS, "run": {"id": "r2", "source": "store", "status": "finished"},
                                                "timeline": []}})
    result, measured = _turn(engine)
    assert result.incomplete is False and result.is_error is False, result
    assert result.result == "Looking at calc.py: fixed."
    assert ("GET", "/api/chat/c1/stream", None) in engine.requests
    assert measured.run_id == "r2" and measured.tests is None             # r2's own evidence: no test ran


def test_an_incomplete_turn_is_never_credited_with_the_previous_runs_tests(fake):
    engine = fake(START, runs=[{"id": "r1", "source": "store"}], views={"r1": PREVIOUS})
    _, measured = _turn(engine)
    assert measured.tests is None and measured.files_changed == [], measured.to_dict()
    assert measured.run_id is None and measured.turn_id == "r2" and measured.incomplete is True
    assert not any(path == "/api/runs/c1/run/r1" for _, path, _ in engine.requests)


def test_the_engine_names_the_run_of_each_turn_in_its_history_event():
    from engine.core import stream_events

    event = stream_events.history([{"id": "u1", "role": "user", "seq": 1}], full=False, run_id="r9")
    assert event.data["run_id"] == "r9" and event.data["partial"] is True
    assert "run_id" not in stream_events.history([{"id": "u1"}], full=True).data
