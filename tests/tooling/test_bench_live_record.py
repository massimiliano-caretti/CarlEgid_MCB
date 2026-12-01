"""
Live benchmark records (AR-33 b): scripts/bench/bench_run_record.py, scripts/bench/bench_fingerprint.py, the new kinds of
scripts/bench/bench_gate.py and their use by the coding bench and scripts/release/release_gate.py. Offline: fake
traces, a fake nvidia-smi and a fake Ollama, no model and no GPU.

  - per turn and per run: time to first token median / p95, seconds per turn p50 / p95, prompt / prefill / cached
    tokens, prefill and generation tokens/s, computed by hand below;
  - the fingerprint (model + digest + quantisation + num_ctx, Ollama version, GPU / driver, CPU / RAM, OS);
  - another setup or a cold run against a warm one is NOT COMPARABLE, never a regression;
  - older rows without the new fields load and compare ("unknown").
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench", "release")

import bench_fingerprint as bf  # noqa: E402
import bench_gate as bg  # noqa: E402
import bench_run_record as rr  # noqa: E402
import release_gate as rg  # noqa: E402

HW = {"cpu": "cpu-x", "threads": 8, "ram_gb": 32, "gpus": [{"name": "GPU-1", "memory_mb": 24576}], "arch": "x86_64",
      "os": "Linux", "id": "aaa", "accelerator": "nvidia"}


# --------------------------------------------------------------------------- #
# Fake traces (the records turn_trace.py writes) and fake probes
# --------------------------------------------------------------------------- #

def call(first, prompt, new, prompt_s, evals, eval_s, num_ctx=8192):
    record = {"type": "call", "kind": "step", "options": {"num_ctx": num_ctx}, "prompt_eval_count": prompt,
              "eval_count": evals, "first_token_s": first,
              "durations_ns": {"prompt_eval_duration": int(prompt_s * 1e9), "eval_duration": int(eval_s * 1e9)}}
    if new is not None:
        record["prefill_new_tokens"] = new
    return record


TASK_A = [call(2.0, 1000, 1000, 2.0, 100, 4.0), call(0.4, 1200, 200, 0.5, 50, 2.0),
          call(0.6, 1300, None, 1.0, 50, 2.0, num_ctx=16384)]          # the third: split unknown
TASK_B = [call(1.0, 500, 500, 1.0, 100, 4.0)]


def write_traces(folder, calls):
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(c) for c in calls] + [json.dumps({"type": "event", "kind": "x"}),
                                               json.dumps({"type": "tool", "name": "read_file"}), "not json"]
    (folder / "20261021-120000_abc123.jsonl").write_text("\n".join(lines) + "\n")
    return folder


def fake_ollama(loaded=None, version="0.12.3", quant="Q4_K_M", digest="digest-1", seen=None):
    """A fake Ollama API: /api/tags, /api/show, /api/version, /api/ps and the keep_alive 0 unload."""
    state = {"loaded": list(loaded or [])}

    def ollama(path, body=None):
        if seen is not None:
            seen.append((path, body))
        if path == "/api/tags":
            return {"models": [{"name": "qwen3:8b", "digest": digest}]}
        if path == "/api/show":
            return {"details": {"quantization_level": quant}}
        if path == "/api/version":
            return {"version": version}
        if path == "/api/ps":
            return {"models": [{"name": name} for name in state["loaded"]]}
        if path == "/api/generate" and body and body.get("keep_alive") == 0:
            state["loaded"] = [name for name in state["loaded"] if name != body["model"]]
            return {"done": True}
        return None
    ollama.remote = False                                       # a local Ollama (bench_fingerprint.ollama_client)
    return ollama


def fake_smi(fields):
    return {"driver_version": "550.54.14\n550.54.14\n"}.get(fields)


def fingerprint(**change):
    print_ = bf.run_fingerprint("qwen3:8b", 16384, fake_ollama(), fake_smi, HW)
    print_.update(change)
    print_["id"] = bf.fingerprint_id(print_)
    return print_


# --------------------------------------------------------------------------- #
# Per turn and per run
# --------------------------------------------------------------------------- #

def test_percentile_is_linear_between_ranks():
    assert rr.percentile([], 0.5) is None
    assert rr.percentile([3.0], 0.95) == 3.0
    assert rr.percentile([2.0, 0.4, 1.0, 0.6], 0.5) == pytest.approx(0.8)      # between 0.6 and 1.0
    assert rr.percentile([2.0, 0.4, 1.0, 0.6], 0.95) == pytest.approx(1.85)    # index 2.85: 1.0 + 0.85 x 1.0
    assert rr.percentile(list(range(1, 21)), 0.95) == pytest.approx(19.05)


def test_trace_timing_of_one_turn(tmp_path):
    timing = rr.trace_timing(write_traces(tmp_path / "traces", TASK_A), turn_s=30.0)
    assert timing["calls"] == 3 and timing["first_token_s"] == [2.0, 0.4, 0.6]
    assert timing["prompt_tokens"] == 3500
    assert (timing["prefill_tokens"], timing["cached_tokens"], timing["prefill_unknown_calls"]) == (1200, 1000, 1)
    assert (timing["prefill_timed_tokens"], timing["prefill_seconds"]) == (1200, 2.5)
    assert (timing["eval_tokens"], timing["eval_seconds"]) == (200, 8.0)
    assert timing["num_ctx"] == 16384 and timing["turn_s"] == 30.0
    empty = rr.trace_timing(tmp_path / "missing", turn_s=12.3456)
    assert empty["calls"] == 0 and empty["turn_s"] == 12.346


def test_trace_timing_reads_what_the_engine_writes(tmp_path):
    from engine.agents.runs.turn_trace import TurnTrace

    trace = TurnTrace(tmp_path, "chat-1", mode="always")
    final = {"prompt_eval_count": 900, "eval_count": 30, "prompt_eval_duration": 3 * 10**8, "eval_duration": 10**9,
             "done_reason": "stop"}
    trace.record_call(model="m", options={"num_ctx": 4096}, messages=[{"role": "user", "content": "hi"}], tools=None,
                      final=final, first_token_s=0.45, wall_s=1.5, prefill_new_tokens=300)
    trace.flush()
    timing = rr.trace_timing(tmp_path / "chat-1")
    assert timing["first_token_s"] == [0.45] and timing["prompt_tokens"] == 900
    assert (timing["prefill_tokens"], timing["cached_tokens"], timing["prefill_seconds"]) == (300, 600, 0.3)
    assert (timing["eval_tokens"], timing["eval_seconds"], timing["num_ctx"]) == (30, 1.0, 4096)


def run_rows(tmp_path, run="r1", label="base", start="warm", fingerprint_=None, scale=1.0):
    """Three ran tasks (A, B and a v1 task without traces) and a skipped one."""
    a = rr.trace_timing(write_traces(tmp_path / run / "a", TASK_A), turn_s=30.0 * scale)
    b = rr.trace_timing(write_traces(tmp_path / run / "b", TASK_B), turn_s=10.0 * scale)
    a["first_token_s"] = [v * scale for v in a["first_token_s"]]
    b["first_token_s"] = [v * scale for v in b["first_token_s"]]
    v1 = rr.call_timing([], 20.0 * scale)
    common = {"run": run, "label": label, "start": start, "fingerprint": fingerprint_ or fingerprint(), "passed": True,
              "hardware": HW, "peak_ram_mb": 8000, "peak_vram_mb": 6000}
    return [{"task": "a", "seconds": round(30 * scale), "timing": a, **common},
            {"task": "b", "seconds": round(10 * scale), "timing": b, **common},
            {"task": "v1", "seconds": round(20 * scale), "timing": v1, **common},
            {"task": "skip", "skipped": "missing toolchain", "seconds": 0, **common}]


def test_run_record_by_hand(tmp_path):
    record = rr.run_record(run_rows(tmp_path))
    assert (record["run"], record["label"], record["start"], record["turns"], record["calls"]) == ("r1", "base", "warm", 3, 4)
    assert record["ttft_median_s"] == 0.8 and record["ttft_p95_s"] == 1.85          # [0.4, 0.6, 1.0, 2.0]
    assert record["turn_p50_s"] == 20.0 and record["turn_p95_s"] == 29.0            # [10, 20, 30]: 20 + 0.9 x 10
    assert (record["prompt_tokens"], record["prefill_tokens"], record["cached_tokens"]) == (4000, 1700, 1000)
    assert record["prefill_unknown_calls"] == 1
    assert (record["prompt_tokens_per_turn"], record["prefill_tokens_per_turn"]) == (2000.0, 850.0)   # 2 traced turns
    assert record["prefill_tps"] == 485.7                                           # 1700 / 3.5 s
    assert record["generation_tps"] == 25.0                                         # 300 / 12 s
    assert record["fingerprint"]["model"] == "qwen3:8b"
    assert "median 0.8 s, p95 1.85 s" in rr.format_record(record)


def test_old_rows_without_the_new_fields_load_as_unknown():
    old = [{"task": "a", "passed": True, "seconds": 40, "run": "r0", "label": "old"},
           {"task": "b", "passed": True, "seconds": 60, "run": "r0", "label": "old"}]
    record = rr.run_record(old)
    assert record["start"] == "unknown" and record["fingerprint"] is None and record["calls"] is None
    assert record["turn_p50_s"] == 50.0                                             # from the rounded seconds
    for name in ("ttft_median_s", "ttft_p95_s", "prompt_tokens", "prefill_tokens", "cached_tokens", "prefill_tps",
                 "generation_tps"):
        assert record[name] is None
    assert "unknown" in rr.format_record(record)


# --------------------------------------------------------------------------- #
# The fingerprint
# --------------------------------------------------------------------------- #

def test_fingerprint_is_gathered_with_fakes():
    seen = []
    print_ = bf.run_fingerprint("qwen3:8b", 16384, fake_ollama(seen=seen), fake_smi, HW)
    assert {k: print_[k] for k in ("model", "model_digest", "quantization", "num_ctx", "ollama_version", "gpu_driver")} == {
        "model": "qwen3:8b", "model_digest": "digest-1", "quantization": "Q4_K_M", "num_ctx": 16384,
        "ollama_version": "0.12.3", "gpu_driver": "550.54.14"}
    assert print_["gpus"] == HW["gpus"] and (print_["cpu"], print_["ram_gb"], print_["os"]) == ("cpu-x", 32, "Linux")
    assert print_["hardware_id"] == "aaa" and len(print_["id"]) == 12
    assert ("/api/show", {"model": "qwen3:8b"}) in seen
    nothing = bf.run_fingerprint("qwen3:8b", None, lambda path, body=None: None, lambda fields: None, HW)
    assert nothing["model_digest"] is None and nothing["gpu_driver"] is None and nothing["ollama_version"] is None


def test_fingerprint_cache_asks_once_per_model_and_context():
    seen = []
    cache = bf.FingerprintCache(fake_ollama(seen=seen), HW, fake_smi)
    first = cache.of("qwen3:8b", 8192)
    assert cache.of("qwen3:8b", 8192) is first and len(seen) == 3
    assert cache.of("qwen3:8b", 16384)["num_ctx"] == 16384 and len(seen) == 6


def test_fingerprint_differences_and_unknown_fields():
    base = fingerprint()
    assert bf.fingerprint_differences(base, dict(base)) == ([], [])
    differ, unknown = bf.fingerprint_differences(base, fingerprint(num_ctx=8192, gpu_driver="560.1"))
    assert differ == ["num_ctx", "gpu_driver"] and unknown == []
    differ, unknown = bf.fingerprint_differences(base, fingerprint(quantization=None))
    assert differ == [] and unknown == ["quantization"]
    assert bf.fingerprint_differences(None, base) == ([], list(bf.FIELDS))


# --------------------------------------------------------------------------- #
# Comparisons: new kinds, not comparable, cold / warm apart
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("kind, base, cur, verdict", [
    ("latency", 0.8, 2.0, "regression"), ("latency", 0.8, 0.9, "ok"),      # +0.1 s: under the 0.25 s floor
    ("latency", 2.0, 0.8, "better"),
    ("count", 2000, 4000, "regression"), ("count", 2000, 2300, "ok"),     # +300 tokens: under the floor
    ("rate", 25.0, 15.0, "regression"), ("rate", 25.0, 24.0, "ok"), ("rate", 25.0, 40.0, "better"),
])
def test_new_metric_kinds(kind, base, cur, verdict):
    assert bg.compare_metric("m", kind, base, cur)["verdict"] == verdict


def test_not_comparable_is_never_a_regression():
    rows = bg.compare_metrics({"t": 10.0, "q": 1.0}, {"t": 100.0, "q": 0.0}, {"t": "time", "q": "quality"},
                              comparable=False)
    assert [r["verdict"] for r in rows] == ["not comparable"] * 2 and rows[0]["delta"] == 90.0
    assert bg.gate_code(rows) == 0 and "NOT COMPARABLE" in bg.format_rows(rows, "x")


def test_records_of_other_setups_or_cold_vs_warm_are_not_comparable(tmp_path):
    base = rr.run_record(run_rows(tmp_path, "r1"))
    slower = rr.run_record(run_rows(tmp_path, "r2", "cand", scale=3.0))
    rows, notes = rr.compare_records(base, slower)
    assert bg.gate_code(rows) == 1 and not notes                         # same setup: a real regression
    assert {r["metric"] for r in rows if r["verdict"] == "regression"} >= {"ttft_median_s", "turn_p50_s"}
    other = rr.run_record(run_rows(tmp_path, "r3", "cand", fingerprint_=fingerprint(model_digest="digest-2"), scale=3.0))
    rows, notes = rr.compare_records(base, other)
    assert bg.gate_code(rows) == 0 and rr.not_comparable(rows)
    assert all(r["verdict"] in ("not comparable", "unknown") for r in rows)
    assert "model_digest: digest-1 -> digest-2" in notes[0]
    cold = rr.run_record(run_rows(tmp_path, "r4", "cand", start="cold", scale=3.0))
    rows, notes = rr.compare_records(base, cold)
    assert bg.gate_code(rows) == 0 and rr.not_comparable(rows) and "cold and warm are kept apart" in notes[0]


def test_old_record_compares_as_unknown(tmp_path):
    old = rr.run_record([{"task": "a", "passed": True, "seconds": 40, "run": "r0", "label": "old"}])
    rows, notes = rr.compare_records(old, rr.run_record(run_rows(tmp_path)))
    assert bg.gate_code(rows) == 0 and not rr.not_comparable(rows)
    assert {r["metric"]: r["verdict"] for r in rows}["ttft_median_s"] == "unknown"
    assert notes == ["fingerprint unknown for: " + ", ".join(bf.FIELDS)]


def test_baseline_rows_prefer_the_same_start(tmp_path):
    rows = run_rows(tmp_path, "20261001_000000", start="cold") + run_rows(tmp_path, "20261002_000000", start="warm")
    assert rr.baseline_rows(rows, "base", "cold")[0]["run"] == "20261001_000000"
    assert rr.baseline_rows(rows, "base", "warm")[0]["run"] == "20261002_000000"
    assert rr.baseline_rows(rows, "base", "unknown")[0]["run"] == "20261002_000000"     # the latest
    old = [{"task": "a", "run": "20260901_000000", "label": "base", "seconds": 5}]
    assert rr.baseline_rows(old, "base", "cold")[0]["run"] == "20260901_000000"         # older rows: no start


# --------------------------------------------------------------------------- #
# Cold / warm start
# --------------------------------------------------------------------------- #

def test_start_state_cold_unloads_and_warm_reads_what_is_resident():
    seen = []
    ollama = fake_ollama(loaded=["qwen3:8b", "bge-m3:latest"], seen=seen)
    assert rr.start_state(ollama, "qwen3:8b", cold=False) == "warm"
    assert rr.start_state(ollama, "qwen3:8b", cold=True, sleep=lambda s: None) == "cold"
    assert ("/api/generate", {"model": "qwen3:8b", "keep_alive": 0}) in seen
    assert ("/api/generate", {"model": "bge-m3:latest", "keep_alive": 0}) not in seen      # only the bench's model
    assert rr.start_state(ollama, "qwen3:8b", cold=False) == "cold"                         # no longer resident
    assert rr.start_state(fake_ollama(loaded=["a", "b"]), "auto", cold=True, sleep=lambda s: None) == "cold"
    assert rr.start_state(lambda path, body=None: None, "qwen3:8b", cold=True) == "unknown"  # Ollama not reachable


def test_start_state_unknown_when_the_model_stays_loaded():
    sticky = fake_ollama(loaded=["qwen3:8b"])

    def ollama(path, body=None):
        return {"done": True} if path == "/api/generate" else sticky(path, body)

    naps = []
    assert rr.start_state(ollama, "qwen3:8b", cold=True, wait_s=3, sleep=naps.append) == "unknown"
    assert naps == [1.0, 1.0, 1.0]


# --------------------------------------------------------------------------- #
# The coding bench writes the record; the release gate judges it
# --------------------------------------------------------------------------- #

def test_coding_bench_finish_run_writes_the_record(tmp_path, capsys):
    import run_coding_bench as bench

    rows = [dict(row, suite="v1") for row in run_rows(tmp_path)]
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    args = SimpleNamespace(gate_pass_rate=None, repeat=1, label="base", baseline=None, gate=False)
    assert bench.finish_run(args, rows, run_dir, tmp_path / "results.jsonl", None) == 0
    record = json.loads((run_dir / "record.json").read_text())
    assert record["ttft_p95_s"] == 1.85 and record["start"] == "warm" and record["fingerprint"]["quantization"] == "Q4_K_M"
    assert "Live record base" in capsys.readouterr().out


def test_coding_bench_cli_has_cold():
    from coding_bench_cli import build_parser

    assert build_parser().parse_args(["--cold"]).cold is True and build_parser().parse_args([]).cold is False


def test_coding_bench_keeps_temporary_chats_unless_keep_measures():
    from coding_bench_cli import build_parser
    from coding_bench_grading import RunOptions

    assert build_parser().parse_args([]).keep_measures is False and RunOptions().keep_measures is False
    assert build_parser().parse_args(["--keep-measures"]).keep_measures is True


def gate_with(tmp_path, *groups, extra=()):
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for rows in groups for r in rows))
    seen = []

    def runner(command):
        seen.append(command)
        return 0

    code = rg.main(["--baseline", "base", "--label", "cand", "--only", "coding", *extra], runner=runner,
                   results_dir=tmp_path, report_dir=tmp_path / "reports")
    return code, seen, (tmp_path / "reports" / "cand.md").read_text()


def test_release_gate_live_record(tmp_path, capsys):
    base = run_rows(tmp_path, "20261001_000000")
    assert gate_with(tmp_path, base, run_rows(tmp_path, "20261002_000000", "cand"))[0] == 0
    assert gate_with(tmp_path, base, run_rows(tmp_path, "20261002_000000", "cand", scale=3.0))[0] == 1
    capsys.readouterr()
    other = run_rows(tmp_path, "20261002_000000", "cand", fingerprint_=fingerprint(num_ctx=8192), scale=3.0)
    code, _, report = gate_with(tmp_path, base, other)
    assert code == 2 and "NOT COMPARABLE" in report.upper()
    assert "NOT COMPARABLE: different setups (num_ctx: 16384 -> 8192)" in capsys.readouterr().out


def test_release_gate_keeps_cold_and_warm_apart(tmp_path):
    cold_base = run_rows(tmp_path, "20261001_000000", start="cold", scale=3.0)
    warm_base = run_rows(tmp_path, "20261002_000000", start="warm")
    cold_cand = run_rows(tmp_path, "20261003_000000", "cand", start="cold", scale=3.0)
    code, seen, _ = gate_with(tmp_path, cold_base, warm_base, cold_cand, extra=["--cold"])
    assert code == 0 and "--cold" in seen[0]                 # compared with the cold baseline, not the faster warm one
    assert gate_with(tmp_path, warm_base, cold_cand)[0] == 2  # only a warm baseline: not comparable


def test_release_gate_old_baseline_without_the_new_fields(tmp_path):
    old = [{"task": t, "passed": True, "seconds": seconds, "run": "20260901_000000", "label": "base", "hardware": HW,
            "peak_ram_mb": 8000, "peak_vram_mb": 6000} for t, seconds in (("a", 30), ("b", 10), ("v1", 20))]
    code, _, _ = gate_with(tmp_path, old, run_rows(tmp_path, "20261002_000000", "cand"))
    assert code == 0


def test_record_has_pass_rate_task_wall_calls_and_peak_memory():
    """P2-10: the gate judges the pass rate first, then the whole task's time; peak memory is a resource."""
    rows = [{"run": "r", "label": "x", "passed": True, "seconds": 30, "peak_ram_mb": 1000, "peak_vram_mb": 6000,
             "timing": {"calls": 3, "turn_s": 30}},
            {"run": "r", "label": "x", "passed": False, "seconds": 90, "peak_ram_mb": 1500,
             "timing": {"calls": 5, "turn_s": 90}},
            {"run": "r", "label": "x", "passed": False, "seconds": 5, "check_not_run": True}]
    record = rr.run_record(rows)
    assert record["pass_rate"] == 0.5 and record["calls_per_turn"] == 4.0
    assert record["task_wall_p50_s"] == 30.0 and record["peak_ram_mb"] == 1500 and record["peak_vram_mb"] == 6000
    verdicts, _ = rr.compare_records(record, dict(record, pass_rate=0.25))
    assert verdicts[0]["verdict"] == "regression"


def test_accelerator_kinds_are_backend_neutral():
    """P2-10: NVIDIA, AMD (rocm-smi), Apple unified memory, or none; Ollama on another computer is flagged."""
    import bench_identity as bi

    assert bi.accelerator([{"name": "N"}], [], "Linux", "x86_64")[0] == "nvidia"
    assert bi.accelerator([], [{"name": "RX 7900", "memory_mb": 24560}], "Linux", "x86_64")[0] == "amd"
    assert bi.accelerator([], [], "Darwin", "arm64")[0] == "apple-unified"
    assert bi.accelerator([], [], "Windows", "AMD64") == ("none", [])

    class Done:
        returncode = 0
        stdout = json.dumps({"card0": {"Card series": "Radeon RX 7900 XTX", "VRAM Total Memory (B)": "25753026560"}})

    assert bi._amd_gpus(which=lambda name: "/usr/bin/rocm-smi", run=lambda *a, **k: Done()) == [
        {"name": "Radeon RX 7900 XTX", "memory_mb": 24560}]
    assert bf.ollama_client("http://192.168.1.20:11434").remote is True
    assert bf.ollama_client("http://127.0.0.1:11434").remote is False
