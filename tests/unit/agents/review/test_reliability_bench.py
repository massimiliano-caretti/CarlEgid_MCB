"""
Reliability fixes (audit against "Engineering Reliable Coding Agents"), benchmark side:

  3. harness version in every benchmark row               scripts/bench/run_coding_bench.py harness_version
  4. noise-resistant gate (pass^k, flaky, time floor, missing tasks)   run_coding_bench.compare_runs
 10. false-done rate (bench collect_run_data); the bench and the eval send freeze_memory
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
from tests.support.script_folders import add_script_folders  # noqa: E402
add_script_folders("bench", "eval")
import run_coding_bench as bench  # noqa: E402


# --------------------------------------------------------------------------- #
# 3. Harness version in every bench row; 10. false-done rate
# --------------------------------------------------------------------------- #

def test_harness_version_changes_with_the_prompt(tmp_path):
    (tmp_path / "engine" / "agents" / "prompts").mkdir(parents=True)
    (tmp_path / "engine" / "x.py").write_text("X = 1\n")
    (tmp_path / "engine" / "agents" / "prompts" / "prompts.py").write_text("PROMPT = 'a'\n")
    (tmp_path / "config" / "instruction_packs").mkdir(parents=True)
    (tmp_path / "config" / "instruction_packs" / "p.md").write_text("pack")
    settings = tmp_path / "config" / "settings.yaml"
    settings.write_text("a: 1\n")
    first = bench.harness_version(tmp_path, settings)
    assert first["git_commit"] is None and len(first["hash"]) == 16
    assert set(first) == {"hash", "engine", "settings", "instruction_packs", "system_prompt", "git_commit"}
    (tmp_path / "engine" / "agents" / "prompts" / "prompts.py").write_text("PROMPT = 'b'\n")
    second = bench.harness_version(tmp_path, settings)
    assert second["system_prompt"] != first["system_prompt"] and second["hash"] != first["hash"]
    assert second["settings"] == first["settings"] and second["instruction_packs"] == first["instruction_packs"]
    real = bench.harness_version()
    assert real["git_commit"] is None or len(real["git_commit"]) == 40


def test_ollama_facts_and_comparison_flags_harness_change(monkeypatch):
    def fake_get(url, timeout=5):
        if url.endswith("/api/version"):
            return httpx.Response(200, json={"version": "0.12.3"})
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "digest": "abc123"}]})
    monkeypatch.setattr(bench.httpx, "get", fake_get)
    facts = bench.ollama_facts("http://ollama", "qwen3:8b", {})
    assert facts == {"ollama_version": "0.12.3", "model_digest": "abc123"}
    assert bench.ollama_facts(None, "x") == {"ollama_version": None, "model_digest": None}
    base = [{"task": "01", "passed": True, "seconds": 100, "harness": {"hash": "aaa"}, "resolved_model": "qwen3:8b",
             "model_digest": "abc"}]
    cur = [{"task": "01", "passed": True, "seconds": 100, "harness": {"hash": "bbb"}, "resolved_model": "qwen3:8b",
            "model_digest": "abc"}]
    row = bench.compare_runs(base, cur)[0]
    assert "harness changed" in row["notes"] and "model changed" not in row["notes"]
    assert "NOTE: harness changed" in bench.format_comparison([row])
    assert bench.compare_runs(base, base)[0]["notes"] == []


def test_bench_reads_resolved_model_and_claims():
    view = {"run": {"id": "r1", "status": "finished", "model": "qwen3:8b"}, "summary": {}, "timeline": [],
            "state": {"claims": {"claimed_done": True, "verified": False, "supported": 0, "unsupported": 1,
                                 "contradicted": 0}}}

    def handler(request):
        if request.url.path == "/api/runs/c1":
            return httpx.Response(200, json={"runs": [{"id": "r1", "source": "store"}]})
        if request.url.path == "/api/runs/c1/run/r1":
            return httpx.Response(200, json=view)
        if request.url.path == "/api/learning/counts":
            return httpx.Response(200, json={"lessons": 2, "skills": 1, "feedback_rules": 0})
        return httpx.Response(404, json={})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        numbers = bench.collect_run_data(client, "http://engine", "c1", None)
        counts = bench.learning_counts(client, "http://engine")
    assert numbers["resolved_model"] == "qwen3:8b" and numbers["claimed_done"] is True
    # "verified" too: the claim checker's own verdict, for the bench's 2x2 (claimed and verified x passed)
    assert numbers["claims"] == {"verified": False, "supported": 0, "unsupported": 1, "contradicted": 0}
    assert counts == {"lessons": 2, "skills": 1, "feedback_rules": 0}
    assert bench.false_done(True, False) is True and bench.false_done(True, True) is False
    assert bench.false_done(None, False) is None
    rows = [{"category": "x", "passed": False, "seconds": 5, "claimed_done": True, "false_done": True},
            {"category": "x", "passed": True, "seconds": 5, "claimed_done": True, "false_done": False}]
    table = bench.summarize(rows)
    assert table[0]["claimed_done"] == 2 and table[0]["false_done"] == 1
    assert "| claimed done | false done |" in bench.format_summary(table)


def test_learning_counts_api(services, isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    async def no_model_startup(*args, **kwargs):
        pass

    # This checks the counters endpoint, not model discovery/embeddings. Startup otherwise attempts real HTTP
    # requests in the offline suite (also on the unmodified tree).
    monkeypatch.setattr("engine.app.warm_up.background_startup", no_model_startup)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as api:
        counts = api.get("/api/learning/counts").json()
    assert set(counts) == {"lessons", "skills", "feedback_rules"} and counts["lessons"] == 0


def test_bench_and_eval_send_freeze_memory():
    import run_eval

    assert bench.build_parser().parse_args([]).freeze_memory is True
    assert bench.build_parser().parse_args(["--no-freeze-memory"]).freeze_memory is False
    assert run_eval.parse_args([]).freeze_memory is True and run_eval.parse_args(["--no-freeze-memory"]).freeze_memory is False
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content) if request.content else None))
        if request.url.path == "/api/conversations":
            return httpx.Response(200, json={"id": "c1"})
        if request.url.path == "/api/chat":
            return httpx.Response(200, text='data: {"type": "token", "text": "Answer: 4"}\n\ndata: {"type": "done"}\n\n')
        if request.url.path == "/api/learning/counts":
            return httpx.Response(200, json={"lessons": 0, "skills": 0, "feedback_rules": 0})
        return httpx.Response(200, json={})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        out = run_eval.EngineRunner(client, "http://engine", "auto").run({}, "Q?", run_eval.ThinkBudget())
    assert next(body for path, body in calls if path == "/api/chat")["freeze_memory"] is True
    assert out.memory == {"lessons": 0, "skills": 0, "feedback_rules": 0}


# --------------------------------------------------------------------------- #
# 4. Noise-resistant gate
# --------------------------------------------------------------------------- #

def _row(task, passed, seconds, **extra):
    return {"task": task, "passed": passed, "seconds": seconds, "steps": 5, **extra}


def test_flaky_and_pass_k_verdicts():
    base = [_row("01", True, 100)] * 3 + [_row("02", True, 100), _row("02", False, 100), _row("02", True, 100)]
    cur = [_row("01", True, 100), _row("01", False, 100), _row("01", True, 100)] + \
        [_row("02", True, 100), _row("02", False, 100), _row("02", True, 100)]
    rows = {r["task"]: r for r in bench.compare_runs(base, cur)}
    assert rows["01"]["verdict"] == "flaky" and "2/3 repeats passed" in rows["01"]["notes"]
    assert bench.gate_fails(rows["01"])                                    # stable before, flaky now
    assert rows["02"]["verdict"] == "flaky" and not bench.gate_fails(rows["02"])   # it was already flaky
    assert "baseline flaky 2/3" in rows["02"]["notes"]


def test_time_regression_needs_repeats_and_an_absolute_floor():
    small = bench.compare_runs([_row("a", True, 10)] * 3, [_row("a", True, 15)] * 3)[0]
    assert small["delta_pct"] == 50.0 and small["verdict"] == "ok"        # +5 s is noise, whatever the percentage
    single = bench.compare_runs([_row("a", True, 100)], [_row("a", True, 200)])[0]
    assert single["verdict"] == "investigate" and not bench.gate_fails(single)
    repeated = bench.compare_runs([_row("a", True, 100)] * 3, [_row("a", True, 200)] * 3)[0]
    assert repeated["verdict"] == "regression" and bench.gate_fails(repeated)
    lenient = bench.compare_runs([_row("a", True, 100)] * 3, [_row("a", True, 200)] * 3, time_floor_s=120)[0]
    assert lenient["verdict"] == "ok"


def test_missing_task_fails_the_gate_unless_filtered(capsys):
    base = [_row("01", True, 100, run="r1"), _row("02", True, 100, run="r1")]
    cur = [_row("01", True, 100, run="r2", label="cur")]
    args = SimpleNamespace(baseline="base", investigate_pct=5.0, regression_pct=10.0, time_floor_s=30.0, time_min_repeats=3)
    assert bench.report_comparison(base, cur, args) == 1
    assert "MISSING" in capsys.readouterr().out
    assert bench.report_comparison(base, cur, args, selected={"01"}) == 0           # --task 01: 02 filtered out
    skipped = cur + [{"task": "02", "passed": False, "seconds": 0, "skipped": "missing toolchain: go"}]
    rows = {r["task"]: r for r in bench.compare_runs(base, skipped)}
    assert rows["02"]["verdict"] == "skipped" and bench.gate_exit_code(list(rows.values())) == 0


def test_main_gate_with_task_filter(tmp_path, monkeypatch, capsys):
    rows = [_row("01", True, 100, run="20261001_090000", label="base"), _row("02", True, 100, run="20261001_090000", label="base"),
            _row("01", True, 100, run="20261002_090000", label="cur")]
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    for name in ("01", "02"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(bench, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(bench, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--compare-only", "--baseline", "base", "--label", "cur"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 1                                     # 02 is missing
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--compare-only", "--baseline", "base", "--label", "cur",
                                      "--task", "01"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 0
    capsys.readouterr()
