"""
PC-5.1, scripts/training/bench_pc51.py: the owner's GPU measurement of the own techniques, without a GPU. The table
over rounds, the pre-registered keep / drop rule, the plan's layers for a free VRAM, the child's command line and
--dry-run (the runs and the duration estimate, nothing started).
"""

from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

from tests.support.script_folders import add_script_folders

add_script_folders("training")
bench = importlib.import_module("bench_pc51")


def row(backend, technique, step_s, peak, losses, rnd=0, layers=4):
    return {"backend": backend, "technique": technique, "round": rnd, "step_s": step_s, "torch_peak_mb": peak,
            "losses": losses, "full_layers": layers}


def rows_for(step_s: dict, peak: dict, shift: dict | None = None) -> list:
    base = [2.0, 1.8, 1.6, 1.5, 1.4, 1.3]
    found = []
    for rnd in range(2):
        for backend, technique in bench.VARIANTS:
            losses = [x + (shift or {}).get(technique, 0.0) for x in base]
            found.append(row(backend, technique, step_s.get(technique, 1.0), peak.get(technique, 4000), losses, rnd))
    return found


def by_name(lines):
    return {line["technique"] if line["technique"] != "baseline" else f"baseline {line['backend']}": line
            for line in lines}


def test_the_table_and_the_pre_registered_verdicts():
    rows = rows_for({"compact_rows": 0.95, "precise_loss": 1.005, "step_report": 1.03, "recompute_measured": 0.99},
                    {"recompute_measured": 4600})
    lines = bench.summarise(rows)
    text = bench.table(lines)
    found = by_name(lines)
    assert len(text) == 2 + len(bench.VARIANTS) and found["compact_rows"]["runs"] == 2
    assert found["compact_rows"]["verdict"] == "keep"                 # 5 % faster at an equal loss
    assert found["precise_loss"]["verdict"] == "keep"                 # 0.5 % slower: inside the 1 % of a free one
    assert found["step_report"]["verdict"] == "drop"                  # 3 % slower
    assert found["recompute_measured"]["verdict"] == "drop"           # 1 % faster only, and more memory
    assert found["baseline carlegid"]["verdict"] == "" and found["compact_rows"]["loss_max_diff"] == 0.0
    assert found["compact_rows"]["final_loss"] == round(sum([1.6, 1.5, 1.4, 1.3, 1.8]) / 5, 4)


def test_a_different_loss_or_a_failed_run_never_keeps():
    lines = by_name(bench.summarise(rows_for({"compact_rows": 0.5}, {}, shift={"compact_rows": 0.05})))
    assert lines["compact_rows"]["loss_max_diff"] == 0.05
    baseline = {"technique": "baseline", "runs": 2, "step_s": 1.0, "peak_mb": 4000}
    assert bench.verdict(lines["compact_rows"], baseline) == "drop"
    failed = [r for r in rows_for({}, {}) if r["technique"] != "step_report"]
    failed.append({"backend": "carlegid_triton", "technique": "step_report", "round": 0, "error": "out of memory"})
    line = by_name(bench.summarise(failed))["step_report"]
    assert line["runs"] == 0 and line["errors"] == ["out of memory"] and bench.verdict(line, baseline) == "error"
    leaner = {"technique": "compact_rows", "runs": 2, "step_s": 1.005, "peak_mb": 3800, "loss_max_diff": 0.0}
    assert bench.verdict(leaner, baseline) == "keep"                  # 5 % leaner, 0.5 % slower


def test_the_plan_s_layers_for_a_free_vram_follow_train_lora_s_rule(tmp_path):
    folder = tmp_path / "qwen3"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"num_hidden_layers": 28, "hidden_size": 2048,
                                                    "vocab_size": 151936}))
    (folder / "model.safetensors").write_bytes(b"\0" * 4000)
    facts = bench.model_facts(str(folder))
    assert facts.n_layers == 28 and facts.hidden == 2048 and facts.params_b == 2000 / 1e9
    args = SimpleNamespace(model=str(folder), seq=1024, batch=2, rank=16, backend="carlegid_triton")
    assert bench.planned_layers(args, 0) == 0
    assert bench.planned_layers(args, 6000) > bench.planned_layers(args, 3000) > 0
    assert bench.planned_layers(args, 80_000) == 28


def test_the_dry_run_starts_nothing_and_says_how_long(capsys):
    assert bench.main(["--model", "/m", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("12 runs (2 rounds x 6 variants), about 20 minutes")
    assert "round 2: carlegid_triton recompute_measured" in out
    command = bench.child_command("/py", SimpleNamespace(model="/m", seq=1024, batch=2, rank=16, seed=42, warmup=3,
                                                         steps=30, dropout=0.05), "/d.json", "carlegid",
                                  "compact_rows", 85)
    assert command[:3] == ["/py", bench.__file__, "--child"] and command[command.index("--technique") + 1] == \
        "compact_rows" and command[-2:] == ["--max-temp", "85"]
