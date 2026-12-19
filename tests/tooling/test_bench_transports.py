"""
The coding bench's two transports (TODO_LIST S1): --transport httpx (the reference, scripts/bench/coding_bench_turns.py)
and --transport sdk (scripts/bench/coding_bench_sdk.py, carlegid_sdk) give the same row for the same fake turn:
  - the same stream stats and events log (permission requests approved once, tool errors, phases), the same requests
    sent to the engine, the same run numbers, run.json and trace files; the SDK path adds turn.json (its TurnResult);
  - a v1 task row and a v2 engine turn are identical but for the wall time;
  - the budget stop, the rollback check and the follow-up answers behave the same; a turn the engine never answers
    is a read_timeout on the SDK path too.
Fake engine over real HTTP (tests/clients/local_engine_fake.py BenchEngine), no model, no GPU.
"""

from __future__ import annotations

import importlib
import json
import shutil

import httpx
import pytest

from tests.clients.local_engine_fake import BenchEngine
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
bench = importlib.import_module("run_coding_bench")
turns = importlib.import_module("coding_bench_turns")
sdk_bench = importlib.import_module("coding_bench_sdk")
hygiene = importlib.import_module("bench_hygiene")

SCRIPT = [{"type": "conversation", "conversation": {"id": "c1"}},
          {"type": "message_start", "message_id": "m1"},
          {"type": "activity", "phase": "thinking", "label": "Thinking"},
          {"type": "activity", "phase": "thinking", "label": "Thinking"},
          {"type": "tool_call", "call_id": "t1", "name": "run_shell", "arguments": {"command": "pytest"}},
          {"type": "permission_request", "request_id": "p1", "tool": "run_shell"},
          {"type": "tool_result", "call_id": "t1", "name": "run_shell", "ok": False, "output": "1 failed"},
          {"type": "tool_call", "call_id": "t2", "name": "edit_file", "arguments": {"path": "a.py"}},
          {"type": "tool_result", "call_id": "t2", "name": "edit_file", "ok": True, "output": "ok"},
          {"type": "token", "text": "Done."},
          {"type": "error", "message": "a recoverable error"},
          {"type": "message_end", "message": {"id": "m1", "content": "Done.", "stats": {"x": 1}}},
          {"type": "activity", "phase": "done", "turn": {"elapsed_s": 3.0, "prompt_tokens": 700, "output_tokens": 30,
                                                         "phases": {"act": 2.0}}},
          {"type": "done"}]
VIEW = {"run": {"id": "r1", "source": "store", "status": "finished", "model": "qwen3:1.7b"},
        "state": {"files_changed": ["a.py"], "verification": {"fix_rounds": 1, "findings": [
            {"severity": "high", "blocking": True}], "summary": {"new_warnings_on_changed_lines": 0}},
            "claims": {"claimed_done": True, "supported": 2, "unsupported": 0, "contradicted": 0}},
        "summary": {"model_calls": 2, "prompt_tokens": 1400, "eval_tokens": 60, "model_seconds": 2.5},
        "timeline": [{"kind": "decision", "type": "tool_call_telemetry", "invalid": 1},
                     {"kind": "patch", "path": "a.py", "diff": "--- a/a.py\n+++ b/a.py\n"},
                     {"kind": "test", "command": "pytest", "passed": 2, "failed": 0, "ok": True}]}
TRACES = {"turn-1.jsonl": b'{"kind": "model_call"}\n', "bad name.txt": b"skipped"}


@pytest.fixture()
def engines():
    made: list[BenchEngine] = []

    def make(**kwargs) -> BenchEngine:
        kwargs.setdefault("view", VIEW)
        kwargs.setdefault("traces", TRACES)
        engine = BenchEngine(kwargs.pop("script", SCRIPT), **kwargs)
        made.append(engine)
        return engine

    yield make
    for engine in made:
        engine.close()


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(3600, connect=10))


def _untimed(events: list[dict]) -> list[dict]:
    return [{k: v for k, v in event.items() if k != "t"} for event in events]


def _requests(engine: BenchEngine) -> list[tuple]:
    return [(method, path, body or None) for method, path, body in engine.requests]


def test_the_stream_gives_the_same_stats_events_and_requests(engines):
    body = {"conversation_id": "c1", "message": "fix it", "autonomous": True}
    reference, other = engines(), engines()
    log_a: list[dict] = []
    log_b: list[dict] = []
    with _client() as client:
        stats_a = turns.stream_turn(client, reference.url, body, events_log=log_a)
    stats_b = sdk_bench.engine(other.url).stream_turn(body, events_log=log_b)
    assert stats_a == stats_b
    assert stats_a["permissions"] == 1 and stats_a["tool_errors"] == 1 and stats_a["tools"] == {"run_shell": 1,
                                                                                                  "edit_file": 1}
    assert _untimed(log_a) == _untimed(log_b) and len(log_a) == 11         # the repeated phase logged once, then "done"
    assert _requests(reference) == _requests(other)
    assert ("POST", "/api/permissions/p1", {"decision": "allow_once"}) in _requests(other)


def test_the_run_data_and_artifacts_are_the_same(engines, tmp_path):
    reference, other = engines(), engines()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with _client() as client:
        numbers_a = turns.collect_run_data(client, reference.url, "c1", tmp_path / "a")
    numbers_b = sdk_bench.engine(other.url).collect_run_data("c1", tmp_path / "b", wall_s=3.1, peak_vram_mb=4000)
    assert numbers_a == numbers_b
    assert numbers_a["trace_files"] == 1 and numbers_a["fix_rounds"] == 1 and numbers_a["invalid_calls"] == 1
    for name in ("run.json", "traces/turn-1.jsonl"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    assert not (tmp_path / "a" / "turn.json").exists()
    turn = json.loads((tmp_path / "b" / "turn.json").read_text(encoding="utf-8"))
    assert turn["files_changed"] == ["a.py"] and turn["tests"]["passed"] == 2 and turn["traces"] == list(TRACES)
    assert turn["resources"]["peak_vram_mb"] == 4000 and turn["resources"]["prompt_tokens"] == 1400


def test_a_v1_task_row_is_identical_on_both_transports(engines, tmp_path, monkeypatch):
    monkeypatch.setattr("coding_bench_turns.run_hidden_checks", lambda task_dir, work_dir: (True, "1 passed"))
    rows, sent = [], []
    task_dir = tmp_path / "01_task"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "repo" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (task_dir / "task.yaml").write_text("title: T\nprompt: do it\n", encoding="utf-8")
    for transport in ("httpx", "sdk"):
        engine = engines()
        shutil.rmtree(tmp_path / "run", ignore_errors=True)            # the same working copy path for both
        with _client() as client:
            rows.append(bench.run_task(client, engine.url, task_dir, tmp_path / "run", "m", transport=transport))
        sent.append(_requests(engine))
    for row in rows:
        row.pop("seconds")
        row.pop("timing")
    assert rows[0] == rows[1] and rows[0]["passed"] and rows[0]["claimed_done"] is True
    assert sent[0] == sent[1] and ("DELETE", "/api/conversations/c1", None) in sent[0]


def test_a_v2_engine_turn_is_identical_on_both_transports(engines, tmp_path, monkeypatch):
    class Sampler:
        def start(self):
            return self

        def stop(self):
            return 1000, 2000

    monkeypatch.setattr("coding_bench_turns.ResourceSampler", Sampler)
    task = bench.load_tasks("v2", ["01"])[0]
    results = {}
    for transport in ("httpx", "sdk"):
        engine = engines()
        artifacts = tmp_path / transport
        artifacts.mkdir()
        with _client() as client:
            stats, numbers, _elapsed, budget = bench._engine_turn(
                client, engine.url, task, tmp_path / "work", artifacts, bench.RunOptions(model="m", transport=transport),
                keep_conversation=True)
        events = [json.loads(line) for line in (artifacts / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        results[transport] = (stats, numbers, budget, _untimed(events), _requests(engine))
    assert results["httpx"] == results["sdk"]
    stats = results["sdk"][0]
    assert stats["conversation_id"] == "c1" and stats["peak_vram_mb"] == 2000
    assert (tmp_path / "sdk" / "turn.json").is_file()


def test_the_budget_stop_is_the_same(engines):
    body = {"conversation_id": "c1", "message": "fix it"}
    reference, other = engines(hold=True), engines(hold=True)
    with _client() as client:
        stats_a = turns.stream_turn(client, reference.url, body, budget_s=0.3)
    stats_b = sdk_bench.engine(other.url).stream_turn(body, budget_s=0.3)
    assert stats_a == stats_b and stats_a["timed_out"] is True
    assert hygiene.stop_reason(stats_b, {"stop_status": "user_stop"}) == "budget_stop"
    assert ("POST", "/api/chat/c1/stop", None) in _requests(other)


def test_a_turn_the_engine_never_answers_is_a_read_timeout_on_the_sdk_path(engines):
    engine = engines(script=[{"type": "message_start"}], hold=True)
    calls = sdk_bench.SdkEngine(sdk_bench.CarlEgidClient(engine.url), read_timeout_s=0.6)
    stats = calls.stream_turn({"conversation_id": "c1", "message": "fix it"})
    assert stats["read_timeout"] is True and stats["timed_out"] is False
    assert stats["errors"] == ["ReadTimeout: no event for 0.6 s"] and hygiene.stop_reason(stats) == "read_timeout"


def test_the_rollback_check_and_the_answers_are_the_same(engines, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.py").write_text("x = 1\n", encoding="utf-8")
    before = bench.snapshot_files(work)
    messages = [{"role": "user", "content": "task"}, {"role": "assistant", "content": "done"},
                {"role": "user", "content": "and now?"}, {"role": "assistant", "content": "  all good  "}]
    reference = engines(checkpoints=[{"id": 2}, {"id": 1}], messages=messages)
    other = engines(checkpoints=[{"id": 2}, {"id": 1}], messages=messages)
    with _client() as client:
        calls = turns.engine_for(client, reference.url)
        result_a = (calls.rollback_check("c1", work, before), calls.answers("c1"))
    calls = turns.engine_for(None, other.url, "sdk")
    result_b = (calls.rollback_check("c1", work, before), calls.answers("c1"))
    assert result_a == result_b == (True, [{"question": "and now?", "answer": "all good"}])
    assert _requests(reference) == _requests(other)
    assert ("POST", "/api/conversations/c1/checkpoints/1/restore", None) in _requests(other)
    empty = engines(checkpoints=[])
    assert turns.engine_for(None, empty.url, "sdk").rollback_check("c1", work, before) is None


def test_the_switch_defaults_to_the_reference_transport():
    parser = bench.build_parser()
    assert parser.parse_args([]).transport == "httpx"
    assert parser.parse_args(["--transport", "sdk"]).transport == "sdk"
    assert bench.RunOptions().transport == "httpx"
    assert isinstance(turns.engine_for(None, "http://engine"), turns.HttpxEngine)


def test_an_abandoned_sdk_stream_is_closed_at_its_next_event():
    """After a read timeout (or the grace after a stop) the reader thread stops queueing and closes the stream, as the
    httpx path closes its response: no orphan connection left reading a turn nobody follows."""
    import threading

    gate, closed = threading.Event(), threading.Event()
    queued: list[dict] = []

    class Transport:
        def stream(self, path, body):
            try:
                yield {"type": "message_start"}
                gate.wait(10)
                queued.append({"type": "token", "text": "late"})
                yield {"type": "token", "text": "late"}
                yield {"type": "message_end"}
                queued.append({"type": "message_end"})          # only when the stream was followed to its end
            finally:
                closed.set()

        def request(self, method, path, body=None):
            return None

    calls = sdk_bench.SdkEngine(Transport(), read_timeout_s=0.6)
    stats = calls.stream_turn({"conversation_id": "c9", "message": "fix it"})
    assert stats["read_timeout"] is True and not closed.is_set()
    gate.set()
    assert closed.wait(5)
    assert len(queued) == 1                      # the stream stopped after the first late event
