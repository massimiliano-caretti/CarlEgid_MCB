"""
Where a turn's time went (C4, engine/agents/runs/phase_split.py):
  - Ollama's final chunk (prompt_eval_count / prompt_eval_duration / eval_count / eval_duration, ns) and llama-server's
    timings (prompt_n / prompt_ms / predicted_n / predicted_ms, mapped into the same fields by the OpenAI bridge) give
    prefill and decode seconds, tokens and tokens/s;
  - a backend that reports no split leaves prefill / decode unknown (None), its calls' time in model_unsplit_s;
  - the activity ledger gives waiting, permission and the total; the rest is CarlEgid's overhead; without a ledger
    they are unknown;
  - the trace file ends with a "phases" record; the timeline route and the Run page return it.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.agents.runs import phase_split
from engine.agents.runs.phase_ledger import PhaseLedger
from engine.agents.runs.turn_trace import TurnTrace
from engine.llm.backends.llamacpp.openai_bridge import StreamMapper

MESSAGES = [{"role": "user", "content": "x"}]
OLLAMA_FINAL = {"done": True, "done_reason": "stop", "prompt_eval_count": 1200, "prompt_eval_duration": 600_000_000,
                "eval_count": 300, "eval_duration": 6_000_000_000, "load_duration": 0, "total_duration": 6_700_000_000}


def _call(trace: TurnTrace, final: dict | None, wall_s: float, new_tokens: int | None = None) -> None:
    trace.record_call(model="m", options={"num_ctx": 8192}, messages=MESSAGES, tools=None, final=final,
                      first_token_s=0.7, wall_s=wall_s, prefill_new_tokens=new_tokens)


class _Tracker:
    """The two things ledger_times reads of an activity tracker: its ledger and its clock."""

    def __init__(self, ledger: PhaseLedger, now: float):
        self.ledger, self._clock = ledger, lambda: now


def test_ollama_timings_split_prefill_and_decode():
    totals = phase_split.PhaseTotals()
    totals.add_call(OLLAMA_FINAL["prompt_eval_count"], OLLAMA_FINAL["eval_count"], OLLAMA_FINAL, 6.9)
    totals.add_tool("read_file", 0.4)
    totals.add_tool("read_file", 0.6)
    totals.add_tool("run_tests", 3.0)
    phases = totals.summary()
    assert phases["prefill_s"] == 0.6 and phases["decode_s"] == 6.0 and phases["model_unsplit_s"] == 0
    assert phases["prompt_tokens"] == 1200 and phases["decoded_tokens"] == 300
    assert phases["prefill_tokens_per_s"] == 2000.0 and phases["decode_tokens_per_s"] == 50.0
    assert phases["tools_s"] == 4.0
    assert phases["by_tool"] == [{"name": "run_tests", "calls": 1, "seconds": 3.0},
                               {"name": "read_file", "calls": 2, "seconds": 1.0}]
    # no ledger: waiting, permission, total and overhead are unknown, never guessed
    assert phases["waiting_s"] is None and phases["total_s"] is None and phases["overhead_s"] is None


def test_llama_server_timings_split_prefill_and_decode():
    bridge = StreamMapper("qwen")
    bridge.feed({"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}],
                 "timings": {"prompt_n": 200, "prompt_ms": 250.0, "cache_n": 800, "predicted_n": 64,
                             "predicted_ms": 1600.0}})
    final = bridge.final()
    trace = TurnTrace(None, "chat", "off")
    _call(trace, final, 2.0, new_tokens=final["prompt_new_tokens"])
    phases = trace.phases()
    assert phases["prefill_s"] == 0.25 and phases["decode_s"] == 1.6
    assert phases["prompt_tokens"] == 1000 and phases["prompt_new_tokens"] == 200      # the cache held 800
    assert phases["prefill_tokens_per_s"] == 800.0                                     # tokens really read / s
    assert phases["decode_tokens_per_s"] == 40.0 and phases["unsplit_calls"] == 0


def test_a_backend_without_the_split_is_unknown():
    trace = TurnTrace(None, "chat", "off")
    _call(trace, {"prompt_eval_count": 500, "eval_count": 80, "done": True}, 4.0)      # a remote API: counts only
    _call(trace, None, 1.5)                                                           # a call that failed
    phases = trace.phases()
    assert phases["prefill_s"] is None and phases["decode_s"] is None
    assert phases["prefill_tokens_per_s"] is None and phases["decode_tokens_per_s"] is None
    assert phases["model_unsplit_s"] == 5.5 and phases["unsplit_calls"] == 2 and phases["model_calls"] == 2
    assert phases["prompt_tokens"] == 500 and phases["decoded_tokens"] == 80
    _call(trace, OLLAMA_FINAL, 6.9)                       # a split call later: known for it, the rest stays unsplit
    phases = trace.phases()
    assert phases["prefill_s"] == 0.6 and phases["unsplit_calls"] == 2 and phases["model_unsplit_s"] == 5.5


def test_the_ledger_gives_waiting_permission_total_and_overhead():
    ledger = PhaseLedger("queued", 0.0)
    ledger.switch("waiting_gpu", 1.0)
    ledger.switch("loading_model", 3.0)
    ledger.switch("reading_prompt", 5.0)
    ledger.switch("tool:shell", 12.0)
    ledger.switch("waiting_permission", 13.0)
    ledger.switch("tool:shell", 17.0)
    ledger.switch("done", 20.0)
    trace = TurnTrace(None, "chat", "off")
    trace.activity = _Tracker(ledger, now=99.0)            # "done" time is not part of the turn
    _call(trace, OLLAMA_FINAL, 6.9)
    trace.tool("shell", {"command": "ls"}, True, 4.0, 10)
    phases = trace.phases()
    assert phases["total_s"] == 20.0 and phases["waiting_s"] == 5.0 and phases["permission_s"] == 4.0
    # 20 - (5 waiting + 0.6 prefill + 6 decode + 4 tools + 4 permission)
    assert phases["overhead_s"] == 0.4


def test_overhead_never_goes_negative():
    totals = phase_split.PhaseTotals()
    totals.add_call(10, 10, None, 9.0)
    assert totals.summary(total_s=5.0, waiting_s=1.0, permission_s=0.0)["overhead_s"] == 0.0


def test_the_trace_file_ends_with_the_phases_and_old_files_are_rebuilt(tmp_path):
    trace = TurnTrace(tmp_path, "chat", "always")
    _call(trace, OLLAMA_FINAL, 6.9, new_tokens=1000)
    trace.tool("read_file", {"path": "a.py"}, True, 0.5, 120)
    path = trace.flush()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert records[-1]["type"] == "phases" and records[-1]["prefill_s"] == 0.6 and records[-1]["tools_s"] == 0.5
    trace.event("late_check", "after the loop")          # the second flush (end-of-turn checks): a newer phases line
    _call(trace, OLLAMA_FINAL, 6.9)
    trace.flush()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert phase_split.of_records(records)["model_calls"] == 2
    older = [r for r in records if r["type"] != "phases"]                # a file written before C4
    rebuilt = phase_split.of_records(older)
    assert rebuilt["model_calls"] == 2 and rebuilt["decode_s"] == 12.0 and rebuilt["total_s"] is None
    assert phase_split.of_records([{"type": "sample"}]) is None


def test_the_timeline_route_returns_the_phases(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from engine.api.dependencies import get_services, require_owner
    from engine.api.routes.chat import traces as traces_route

    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)))
    trace = TurnTrace(tmp_path / "traces", "chat1", "always")
    _call(trace, OLLAMA_FINAL, 6.9)
    trace.flush()
    app = FastAPI()
    app.include_router(traces_route.router)
    app.dependency_overrides[get_services] = lambda: services
    app.dependency_overrides[require_owner] = lambda: None
    body = TestClient(app).get("/api/traces/chat1/latest/timeline").json()
    assert body["phases"]["decode_s"] == 6.0 and body["phases"]["decode_tokens_per_s"] == 50.0
    assert all("messages" not in record for record in body["records"])


@pytest.mark.parametrize("kept", ["kept", "missing", "malformed"])
def test_the_run_page_returns_the_phases(services, kept):
    from engine.agents.runs import task_store as runs
    from engine.api.routes.chat.runs import run_view

    services.task_store = store = runs.TaskStore(services.database)
    chat = services.conversations.create_conversation()
    run_id = store.begin_run(chat["id"], None, request_text="hello")
    recorder = runs.TaskRecorder(store, run_id, chat["id"])
    trace = TurnTrace(None, chat["id"], "off")
    trace.add_observer(recorder)
    _call(trace, OLLAMA_FINAL, 6.9)
    trace.tool("read_file", {"path": "a.py"}, True, 0.5, 10)
    if kept != "missing":                                       # malformed: an imported (untrusted) task state
        recorder.set_part("phases", trace.phases() if kept == "kept" else {"total_s": "a lot"})
    recorder.finish(runs.FINISHED)
    phases = run_view(services, chat["id"], run_id)["phases"]
    if kept == "kept":                                          # kept with the run: the backend's split
        assert phases["prefill_s"] == 0.6 and phases["decode_s"] == 6.0
    else:                                                       # older run: from its timeline, the split unknown
        assert phases["prefill_s"] is None and phases["model_unsplit_s"] == 6.9 and phases["unsplit_calls"] == 1
    assert phases["model_calls"] == 1
