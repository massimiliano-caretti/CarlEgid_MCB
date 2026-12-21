"""
G2.5 (docs/BENCH_OPENHANDS.md, "Fairness"), without GPU, Docker or models: both arms graded at the cap
(scripts/bench/cap_snapshot.py, CarlEgid's --grade-at-cap on both transports, OpenHands' pause), the same starting
context and its record, per-call prompt-reading and decoding times for both arms, the proxy's bounded trajectory, and
the ca0-fair23 plan with its dry-run length.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

import httpx
import pytest

from engine.maintenance.evaluation import plans
from tests.clients.local_engine_fake import BenchEngine
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
cap_snapshot = importlib.import_module("cap_snapshot")
proxy = importlib.import_module("ollama_openai_proxy")
oh = importlib.import_module("openhands_runs")
campaign = importlib.import_module("coding_vs_openhands")
record = importlib.import_module("bench_run_record")
bench = importlib.import_module("run_coding_bench")
turns = importlib.import_module("coding_bench_turns")
sdk_bench = importlib.import_module("coding_bench_sdk")

HOLD = [{"type": "conversation", "conversation": {"id": "c1"}}, {"type": "message_start", "message_id": "m1"}]


def _tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): p.read_text() for p in sorted(root.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------------- #
# The copy at the cap
# --------------------------------------------------------------------------- #

def test_writes_after_the_cap_are_listed_and_put_back(tmp_path):
    work = tmp_path / "work"
    (work / "pkg").mkdir(parents=True)
    (work / "pkg" / "a.py").write_text("a = 1\n")
    (work / "b.py").write_text("b = 1\n")
    (work / "gone.py").write_text("x\n")
    (work / ".carlegid").mkdir()
    (work / ".carlegid" / "state").write_text("tool\n")
    at_cap_tree = {**_tree(work)}
    cap = cap_snapshot.CapSnapshot(work, tmp_path / "cap")
    assert cap.restore() == [] and cap.writes_after() == []            # nothing taken: nothing put back
    cap.take()
    cap.take()                                                          # once only
    (work / "pkg" / "a.py").write_text("a = 2  # after the cap\n")
    (work / "gone.py").unlink()
    (work / "new" / "deep").mkdir(parents=True)
    (work / "new" / "deep" / "late.py").write_text("late\n")
    (work / "b.py").unlink()
    (work / "b.py").mkdir()                                             # a folder where a file was
    (work / "b.py" / "inner.txt").write_text("x\n")
    (work / ".carlegid" / "state").write_text("tool changed\n")        # the tool's own folder: not graded, kept
    changed = cap.restore()
    assert changed == ["b.py", "b.py/inner.txt", "gone.py", "new/deep/late.py", "pkg/a.py"]
    after = _tree(work)
    assert after.pop(".carlegid/state") == "tool changed\n"
    at_cap_tree.pop(".carlegid/state")
    assert after == at_cap_tree and not (work / "new").exists() and not (tmp_path / "cap").exists()


def test_a_failed_copy_is_reported_and_nothing_is_put_back(tmp_path):
    cap = cap_snapshot.CapSnapshot(tmp_path / "missing", tmp_path / "cap")
    cap.take()
    assert not cap.taken and "failed" in cap.problem and cap.restore() == []


class Sampler:
    def start(self):
        return self

    def stop(self):
        return 1000, 2000


@pytest.mark.parametrize("transport", ["httpx", "sdk"])
def test_carlegid_grade_at_cap_puts_back_what_the_turn_wrote_after_the_stop(transport, tmp_path, monkeypatch):
    monkeypatch.setattr("coding_bench_turns.ResourceSampler", Sampler)
    original = cap_snapshot.CapSnapshot.take
    seen: list[int] = []
    engine = BenchEngine(HOLD, hold=True, view={"run": {"id": "r1", "status": "stopped"}}, traces={})

    def take_then_write(self):                                         # the engine still writes after the cap
        seen.append(len(engine.requests))
        original(self)
        (self.folder / "late.py").write_text("written after the cap\n")

    monkeypatch.setattr(cap_snapshot.CapSnapshot, "take", take_then_write)
    if transport == "sdk":
        monkeypatch.setattr(sdk_bench.SdkEngine, "stop_grace_s", 2.0, raising=False)
    task = bench.load_tasks("v2", ["01"])[0]
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (tmp_path / "work").mkdir()                                         # run_suite_task's prepare_task made it
    (tmp_path / "work" / "a.py").write_text("a = 1\n")
    try:
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as client:
            stats, _numbers, _elapsed, _budget = bench._engine_turn(
                client, engine.url, task, tmp_path / "work", artifacts,
                bench.RunOptions(model="m", transport=transport, timeout_s=0.3, grade_at_cap=True),
                keep_conversation=True)
        stop_index = next(i for i, (method, path, _b) in enumerate(engine.requests) if path.endswith("/stop"))
    finally:
        engine.close()
    assert stats["timed_out"] is True and stats["writes_after_cap"] == ["late.py"] and stats["cap_problem"] is None
    assert not (tmp_path / "work" / "late.py").exists() and seen and seen[0] <= stop_index


def test_openhands_is_copied_at_the_cap_before_the_pause_and_graded_at_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(oh, "ResourceSampler", Sampler)
    task = oh.load_tasks("v2", ["11_failing_test_slug"])[0]
    projects, meta_dir = tmp_path / "projects", tmp_path / "openhands_meta"
    order: list[str] = []
    statuses = ["running"]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/conversations" and request.method == "POST":
            return httpx.Response(200, json={"id": "c1"})
        if path.endswith("/pause"):
            order.append("pause")
            (projects / task.id / "late.txt").write_text("written while pausing\n")
            statuses[0] = "paused"
            return httpx.Response(200, json={})
        if path.endswith("/agent_final_response"):
            return httpx.Response(200, json={"response": "done"})
        return httpx.Response(200, json={"execution_status": statuses[0]})

    original = cap_snapshot.CapSnapshot.take
    monkeypatch.setattr(cap_snapshot.CapSnapshot, "take", lambda self: (order.append("cap"), original(self))[1])
    monkeypatch.setattr(oh, "POLL_S", 0.01)
    monkeypatch.setattr(oh.time, "sleep", lambda _s: None)
    api = oh.Api("http://oh", "k", httpx.Client(transport=httpx.MockTransport(handler)))
    meta = oh.run_task(api, task, projects, meta_dir, model="m", llm_base="http://proxy/v1", container="",
                       budget_s=0.001, grade_at_cap=True)
    assert order == ["cap", "pause"] and meta["stop_reason"] == "budget"
    assert meta["writes_after_cap"] == ["late.txt"] and not (projects / task.id / "late.txt").exists()
    assert json.loads((meta_dir / f"{task.id}.json").read_text())["writes_after_cap"] == ["late.txt"]


# --------------------------------------------------------------------------- #
# Context, timing and trajectory
# --------------------------------------------------------------------------- #

def test_the_proxy_can_fix_the_context_and_times_each_call():
    body = {"model": "m", "messages": [{"role": "user", "content": "x" * 200_000}]}
    assert proxy.to_ollama(body, 32768)["options"]["num_ctx"] == 131072            # grown to fit
    assert proxy.to_ollama(body, 32768, fixed=True)["options"]["num_ctx"] == 32768
    reply = {"prompt_eval_duration": 1_500_000_000, "eval_duration": 250_000_000, "load_duration": 0,
             "total_duration": 2_000_000_000}
    assert proxy.call_seconds(reply) == {"prompt_s": 1.5, "eval_s": 0.25, "load_s": 0.0, "total_s": 2.0}


def test_the_proxy_keeps_a_bounded_trajectory(tmp_path):
    path = tmp_path / "bodies.jsonl"
    bodies = proxy.Bodies(str(path), record_kb=4, total_mb=1)
    tools = [{"type": "function", "function": {"name": "terminal"}}]
    first = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    bodies.record("t1", {"messages": first, "tools": tools}, None, {"at": "a", "num_ctx": 32768})
    second = first + [{"role": "assistant", "content": "a"}, {"role": "tool", "content": "y" * 50_000}]
    answer = {"choices": [{"message": {"role": "assistant", "content": "next"}}]}
    bodies.record("t1", {"messages": second, "tools": tools}, answer, {"at": "b", "num_ctx": 32768})
    bodies.record("t1", {"messages": second[:1], "tools": tools}, None, {"at": "c"})          # condensed: shrank
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["messages_from"] for line in lines] == [0, 2, 0] and lines[2]["reset"] is True
    assert "tools" in lines[0] and "tools" not in lines[1] and lines[1]["answer"]["content"] == "next"
    assert all(len(json.dumps(line)) <= 4096 for line in lines) and "characters cut" in lines[1]["messages"][1]["content"]
    full = proxy.Bodies(str(tmp_path / "small.jsonl"), record_kb=4, total_mb=0)
    full.record("t", {"messages": first}, None, {})
    full.record("t", {"messages": first}, None, {})
    assert [json.loads(x) for x in (tmp_path / "small.jsonl").read_text().splitlines()] == [
        {"note": "bodies stopped here: the file reached 0 MB"}]


def test_both_arms_get_the_same_per_call_times_and_the_runner_merges_them(tmp_path):
    traces = [{"type": "call", "prompt_eval_count": 900, "eval_count": 40, "options": {"num_ctx": 32768},
               "durations_ns": {"prompt_eval_duration": 2e9, "eval_duration": 1e9, "load_duration": 0,
                                "total_duration": 3.2e9}}]
    per_call = record.call_times(traces)
    assert per_call == [{"prompt_tokens": 900, "prompt_s": 2.0, "generated": 40, "eval_s": 1.0, "load_s": 0.0,
                         "total_s": 3.2, "num_ctx": 32768}]
    results, meta = tmp_path / "results.jsonl", tmp_path / "meta"
    meta.mkdir()
    rows = [{"label": "r-carlegid", "id": "t1", "passed": True, "seconds": 10, "writes_after_cap": [],
             "timing": {"per_call": per_call}},
            {"label": "r-openhands", "id": "t1", "passed": False, "seconds": 0}]
    results.write_text("".join(json.dumps(row) + "\n" for row in rows))
    (meta / "t1.json").write_text(json.dumps({"task": "v2/t1", "seconds": 600, "stop_reason": "budget",
                                              "writes_after_cap": ["late.txt"]}))
    log = tmp_path / "proxy.jsonl"
    log.write_text("".join(json.dumps({"task": "v2/t1", "prompt_tokens": n, "generated": 5, "prompt_s": 0.5,
                                       "eval_s": 0.2, "load_s": 0, "total_s": 0.8, "num_ctx": 65536}) + "\n"
                           for n in (100, 200)) + "not json\n")
    merged = campaign.merged_rows(results, "r", meta, proxy_log=log)
    assert merged["openhands"]["t1"]["call_times"] == {"calls": 2, "prompt_tokens": 300, "prompt_s": 1.0,
                                                      "generated": 10, "eval_s": 0.4, "load_s": 0.0, "total_s": 1.6,
                                                      "num_ctx": [65536]}
    assert merged["carlegid"]["t1"]["call_times"]["prompt_s"] == 2.0
    described = campaign.descriptive(merged, ["t1"])
    assert described["openhands"]["writes_after_cap"] == 1 and described["carlegid"]["writes_after_cap"] == 0
    assert described["carlegid"]["model_calls"]["num_ctx"] == [32768]
    assert {"call_times", "writes_after_cap"} <= set(campaign.ROW_KEYS)


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def test_the_fair_plan_is_valid_and_its_dry_run_prints_its_length():
    plan = plans.load("ca0-fair23")
    assert plans.problems(plan, "ca0-fair23") == []
    order = plan["stopping"]["task_order"]
    reduced = plans.load("ca0-reduced")["stopping"]["task_order"]
    left_out = {"21_c_ringbuffer", "27_rust_roman", "28_rust_word_freq", "29_java_intervals", "30_java_bank_transfer"}
    assert order == [task for task in reduced if task not in left_out] and len(order) == plan["sample"]["n"] == 23
    assert campaign.plan_num_ctx(plan) == 32768 and plan["frozen"]["budget_s"] == 600
    found = campaign.estimate(plan)
    assert found["caps_only_s"] == 23 * 2 * 600
    assert found["longest_s"] == round(campaign.START_S + 23 * (2 * 600 + campaign.CARLEGID_GRACE_S + oh.PAUSE_WAIT_S))
    assert [len(look["tasks"]) for look in found["looks"]] == [8, 8, 7]
    text = campaign.format_estimate(found)
    assert "9.1 h" in text and "num_ctx 32768" in text
    with pytest.raises(ValueError):
        campaign.plan_num_ctx({"frozen": {"num_ctx": 30000}})
    assert campaign.plan_num_ctx({"frozen": {}}) is None


def test_the_dry_run_starts_nothing(capsys, monkeypatch):
    monkeypatch.setattr(campaign.Services, "start_staging", lambda self: pytest.fail("started"))
    assert campaign.main(["--plan", "ca0-fair23", "--dry-run"]) == 0
    assert "longest run" in capsys.readouterr().out
    assert os.path.basename(campaign.bench_command(["t"], "carlegid", "l", "e", Path("r"), Path("p"))[1]) == \
        "run_coding_bench.py" and "--grade-at-cap" in campaign.bench_command(["t"], "carlegid", "l", "e", Path("r"),
                                                                            Path("p"))


def test_tasks_starved_of_the_gpu_are_named_per_arm():
    # night trial 2026-12-20 (docs/research/2026-12-21-ca0-new3arm-forensics.md): OpenHands' v2/16 at 3.2 tokens/s
    def row(generated, eval_s):
        return {"call_times": {"generated": generated, "eval_s": eval_s}}
    rows = {"carlegid": {"16": row(6392, 180.3), "17": row(3586, 98.9), "18": row(743, 24.1)},
            "openhands": {"16": row(874, 272.9), "17": row(1483, 453.5), "18": row(5908, 170.0)},
            "minimal_loop": {"16": {}, "17": {"call_times": None}}}
    found = campaign.slow_decode(rows, ["16", "17", "18"])
    assert found["tasks"] == {"carlegid": [], "openhands": ["16", "17"]}
    assert 30 < found["median_tokens_per_s"] < 35
    assert campaign.slow_decode({"carlegid": {"16": {}}}, ["16"]) == {"median_tokens_per_s": None, "tasks": {}}
