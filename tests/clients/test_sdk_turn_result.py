"""
carlegid_sdk.TurnResult (integrations/python-client/carlegid_sdk/turn_result.py, TODO_LIST S1) against the fake engine
of tests/clients/local_engine_fake.py (plain HTTP, the real carlegid_client transport):
  - every field filled from the stream and the Run page: answer, files changed, diff, the last test run and all of
    them, resources (tokens and model seconds of the recorded calls, wall time, the peak VRAM the caller sampled),
    trace names, the run id and status;
  - what the engine did not report is None, never 0: no traces route -> traces None; no recorded model call ->
    the stream's activity numbers, else None; no test run -> tests None; no run at all -> an empty result;
  - CarlEgidClient.measure(): one turn, then its TurnResult; the transport's download() reads a trace file as bytes.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.clients.local_engine_fake import BenchEngine
from tests.support import in_memory_engine  # noqa: F401  (puts integrations/python-client on the path)

from carlegid_client import CarlEgidClient as HttpClient
from carlegid_sdk import CarlEgidClient, CarlEgidOptions, TurnResult
from carlegid_sdk import turn_result as sdk_turn

SCRIPT = [{"type": "conversation", "conversation": {"id": "c1"}},
          {"type": "message_start", "message_id": "m1", "model": "qwen3"},
          {"type": "tool_call", "call_id": "t1", "name": "edit_file", "arguments": {"path": "calc.py"}},
          {"type": "tool_result", "call_id": "t1", "name": "edit_file", "ok": True, "output": "edited"},
          {"type": "token", "text": "Fixed "}, {"type": "token", "text": "it."},
          {"type": "message_end", "message": {"id": "m1", "content": "Fixed it.", "model": "qwen3"}},
          {"type": "activity", "phase": "done",
           "turn": {"elapsed_s": 4.2, "prompt_tokens": 900, "output_tokens": 40, "steps": 2}},
          {"type": "done"}]
DIFF = "--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
VIEW = {"run": {"id": "r1", "source": "store", "status": "finished", "model": "qwen3"},
        "state": {"files_changed": ["calc.py"]},
        "summary": {"model_calls": 2, "prompt_tokens": 1800, "eval_tokens": 90, "model_seconds": 3.5},
        "timeline": [{"kind": "model_call", "prompt_tokens": 900},
                     {"kind": "patch", "path": "calc.py", "diff": DIFF},
                     {"kind": "test", "command": "pytest -q", "passed": 3, "failed": 1, "ok": False},
                     {"kind": "test", "command": "pytest -q", "passed": 4, "failed": 0, "ok": True}]}


@pytest.fixture()
def fake():
    engines: list[BenchEngine] = []

    def make(**kwargs) -> BenchEngine:
        engine = BenchEngine(kwargs.pop("script", SCRIPT), **kwargs)
        engines.append(engine)
        return engine

    yield make
    for engine in engines:
        engine.close()


def test_every_field_is_filled_from_the_stream_and_the_run_page(fake):
    engine = fake(view=VIEW, traces={"turn-1.jsonl": b'{"a": 1}\n'})
    transport = HttpClient(engine.url)
    result = sdk_turn.collect(transport, "c1", SCRIPT, wall_s=5.0, peak_vram_mb=6100)
    assert isinstance(result, TurnResult)
    assert (result.conversation_id, result.run_id, result.status, result.text) == ("c1", "r1", "finished", "Fixed it.")
    assert result.files_changed == ["calc.py"] and result.diff == DIFF
    assert result.tests == {"command": "pytest -q", "passed": 4, "failed": 0, "ok": True}
    assert [run["failed"] for run in result.test_runs] == [1, 0]
    assert result.resources == {"wall_s": 5.0, "prompt_tokens": 1800, "eval_tokens": 90, "model_seconds": 3.5,
                                "peak_vram_mb": 6100}
    assert result.traces == ["turn-1.jsonl"] and result.error is None and len(result.events) == len(SCRIPT)
    assert sdk_turn.trace_file(transport, "c1", "turn-1.jsonl") == b'{"a": 1}\n'
    plain = result.to_dict()
    assert "events" not in plain and "run" not in plain and json.dumps(plain)
    assert ("GET", "/api/runs/c1/run/r1", None) in engine.requests


def test_what_the_engine_did_not_report_is_none_not_zero(fake):
    view = {**VIEW, "summary": {"model_calls": 0, "prompt_tokens": 0, "eval_tokens": 0, "model_seconds": 0},
            "timeline": [{"kind": "patch", "tool": "apply_patch", "files": ["a.py", "b.py"], "diff": ""}], "state": {}}
    engine = fake(view=view, traces=None)
    result = sdk_turn.collect(HttpClient(engine.url), "c1", SCRIPT)
    assert result.traces is None and result.tests is None and result.test_runs == []
    assert result.files_changed == ["a.py", "b.py"] and result.diff == ""
    # no recorded model call: the stream's own activity numbers, never the summary's zeros
    assert result.resources == {"wall_s": 4.2, "prompt_tokens": 900, "eval_tokens": 40, "model_seconds": None,
                                "peak_vram_mb": None}
    bare = sdk_turn.collect(HttpClient(engine.url), "c1", [])
    assert bare.resources == {"wall_s": None, "prompt_tokens": None, "eval_tokens": None, "model_seconds": None,
                              "peak_vram_mb": None}


def test_no_run_and_no_engine_give_an_empty_result(fake):
    engine = fake(view=None, traces={})
    result = sdk_turn.collect(HttpClient(engine.url), "c1", [])
    assert result.run is None and result.run_id is None and result.files_changed == [] and result.traces == []
    engine.close()
    gone = sdk_turn.collect(HttpClient(engine.url, timeout=2), "c1", [])           # nothing raised, nothing invented
    assert gone.run is None and gone.traces is None


def test_the_last_stored_run_is_chosen():
    listing = {"runs": [{"id": "r1", "source": "store"}, {"id": "msg-9", "source": "transcript"},
                        {"id": "r2", "source": "store"}]}
    assert sdk_turn.latest_run_id(listing) == "r2"
    assert sdk_turn.latest_run_id(listing, source=None) == "r2"
    assert sdk_turn.latest_run_id({"runs": [{"id": "msg-1", "source": "transcript"}]}) is None
    assert sdk_turn.latest_run_id(None) is None


def test_measure_runs_one_turn_and_returns_its_turn_result(fake, tmp_path):
    engine = fake(view=VIEW, traces={})

    async def run():
        options = CarlEgidOptions(base_url=engine.url, resume="c1")
        async with CarlEgidClient(options, transport=HttpClient(engine.url)) as client:
            return await client.measure("Fix calc.py", peak_vram_mb=5000)

    result = asyncio.run(run())
    assert result.text == "Fixed it." and result.files_changed == ["calc.py"] and result.tests["passed"] == 4
    assert result.resources["peak_vram_mb"] == 5000 and result.resources["wall_s"] == 4.2
    assert [e["type"] for e in result.events] == [e["type"] for e in SCRIPT]
    assert any(method == "POST" and path == "/api/chat" for method, path, _ in engine.requests)
