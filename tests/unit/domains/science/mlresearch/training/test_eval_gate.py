"""
PC-5.3, the evaluation gate's rule and samples (engine/domains/science/mlresearch/training/gate_rule.py,
gate_samples.py, gate_page.py), no model: the arena leg's sign test and Wilson interval, the benchmark leg through
keep_gate.eval_leg, every verdict of the pre-registered rule, the record and the export lock, a run's file named by a
path, the held-out prompts (frozen set and eval split, a fixed choice whatever the order), the benchmarks of the
app's capability evaluation graded as run_eval.py grades them, the judge's two orders, the models proposed per run.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import gate_page, gate_rule, gate_samples
from engine.domains.science.mlresearch.training import run_files as files


def _rows(passed: list[bool]) -> list[dict]:
    return [{"id": f"c{i}", "status": "PASSED" if ok else "FAILED"} for i, ok in enumerate(passed)]


def test_the_arena_leg_counts_wins_ties_and_the_sign_test():
    leg = gate_rule.arena_leg(["tuned"] * 10 + ["base"] + ["tie"] * 2 + [None])
    assert (leg["won"], leg["lost"], leg["ties"], leg["unjudged"], leg["judged"]) == (10, 1, 2, 1, 13)
    assert leg["status"] == gate_rule.LEG_BETTER and leg["sign_p"] < 0.05
    assert leg["win_rate"] == round(11 / 13, 4) and leg["share_lo"] < leg["decisive_share"] < leg["share_hi"]
    worse = gate_rule.arena_leg(["base"] * 9 + ["tuned"])
    assert worse["status"] == gate_rule.LEG_WORSE
    few = gate_rule.arena_leg(["tuned"] * 7 + ["tie"] * 20)
    assert few["status"] == gate_rule.LEG_MISSING and "7 decisive pairs" in few["reason"]


def test_the_benchmark_leg_is_keep_gates_mcnemar_with_the_delta():
    same = gate_rule.benchmark_leg("smoke", _rows([True] * 5 + [False] * 5), _rows([True] * 6 + [False] * 4))
    assert same["status"] == gate_rule.LEG_SAME and same["delta_points"] == 10.0 and same["cases"] == 10
    drop = gate_rule.benchmark_leg("smoke", _rows([True] * 6 + [False] * 4), _rows([True] * 4 + [False] * 6))
    assert drop["status"] == gate_rule.LEG_WORSE                   # 2 cases lost, none won: worse below significance
    none = gate_rule.benchmark_leg("", [], [])
    assert none["status"] == gate_rule.LEG_MISSING and none["chosen"] is False
    failed = gate_rule.benchmark_leg("code", [], [])
    assert failed["status"] == gate_rule.LEG_MISSING and failed["chosen"] is True


@pytest.mark.parametrize("winners, bench, verdict, code", [
    (["tuned"] * 10, ([True] * 5, [True] * 5), gate_rule.BETTER, "better"),
    (["tuned"] * 10, None, gate_rule.BETTER, "better"),
    (["tuned"] * 10, ([True] * 6, [True] * 4 + [False] * 2), gate_rule.NOT_BETTER, "worse_benchmark"),
    (["base"] * 10, ([True] * 5, [True] * 5), gate_rule.NOT_BETTER, "worse_arena"),
    (["tuned"] * 5 + ["base"] * 5, None, gate_rule.NOT_BETTER, "no_gain"),
    (["tuned"] * 6 + ["base"] * 4, None, gate_rule.INCONCLUSIVE, "not_significant"),
    (["tuned"] * 3, None, gate_rule.INCONCLUSIVE, "too_few"),
    (["tuned"] * 10, ([], []), gate_rule.INCONCLUSIVE, "benchmark_missing"),
])
def test_the_pre_registered_verdicts(winners, bench, verdict, code):
    arena = gate_rule.arena_leg(winners)
    benchmark = gate_rule.benchmark_leg("smoke", _rows(bench[0]), _rows(bench[1])) if bench else \
        gate_rule.benchmark_leg("", [], [])
    decided = gate_rule.decide(arena, benchmark)
    assert (decided["verdict"], decided["code"]) == (verdict, code), decided


def test_the_record_the_lock_and_a_runs_file(tmp_path):
    run = tmp_path / "runs" / "qwen-1"
    run.mkdir(parents=True)
    assert gate_rule.export_lock(run) == {"allowed": False, "verdict": None, "code": "no_gate"}
    assert "no gate result yet" in gate_rule.lock_text(gate_rule.export_lock(run))
    gate_rule.write_record(run, {"status": "finished", "verdict": gate_rule.NOT_BETTER, "code": "no_gain",
                                 "arena": {"win_rate": 0.5, "won": 4, "lost": 4}})
    lock = gate_rule.export_lock(run)
    assert lock == {"allowed": False, "verdict": "not better", "code": "no_gain"}
    assert "anyway" in gate_rule.lock_text(lock)
    assert gate_rule.summary(gate_rule.read_record(run))["win_rate"] == 0.5
    gate_rule.write_record(run, {"status": "stopped", "verdict": None})
    assert gate_rule.export_lock(run)["allowed"] is False
    gate_rule.write_record(run, {"status": "finished", "verdict": gate_rule.BETTER, "code": "better"})
    assert gate_rule.export_lock(run)["allowed"] is True and gate_rule.read_record(run)["version"] == 1
    (run / "adapter").mkdir()
    assert gate_rule.run_of_path(tmp_path / "runs", run / "adapter") == run
    assert gate_rule.run_of_path(tmp_path / "runs", tmp_path / "elsewhere") is None


@pytest.mark.parametrize("kind", ["embedding", "voice", "image"])
def test_runs_that_answer_no_chat_are_not_gated(tmp_path, kind):
    (tmp_path / files.PLAN).write_text(json.dumps({"kind": kind}), encoding="utf-8")
    assert gate_rule.gated(tmp_path) is False
    assert gate_rule.export_lock(tmp_path) == {"allowed": True, "verdict": None, "code": "not_gated"}
    (tmp_path / files.PLAN).write_text(json.dumps({"kind": "lora"}), encoding="utf-8")
    assert gate_rule.export_lock(tmp_path)["code"] == "no_gate"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + "not json\n", encoding="utf-8")


def _chat(index: int) -> dict:
    return {"messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": f"question {index}"},
                         {"role": "assistant", "content": f"answer {index}"}]}


def test_the_held_out_prompts_are_a_fixed_choice_of_either_source(tmp_path):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")))
    run = tmp_path / "data" / "training" / "lora" / "run-1"
    data = tmp_path / "set"
    files.write_json(run / files.PLAN, {"data_dir": str(data)})
    rows = [_chat(i) for i in range(30)] + [{"prompt": "translate this", "completion": "fatto"},
                                            {"messages": [{"role": "assistant", "content": "no user turn"}]},
                                            {"text": "plain text is not a prompt"}, _chat(0)]
    _write_jsonl(data / "validation.jsonl", rows)
    assert gate_samples.source_counts(settings, run) == {"holdout": 0, "eval": 31}
    first = gate_samples.load_prompts(settings, run, "eval", 10)
    _write_jsonl(data / "validation.jsonl", list(reversed(rows)))
    assert [p["id"] for p in gate_samples.load_prompts(settings, run, "eval", 10)] == [p["id"] for p in first]
    sample = next(p for p in gate_samples.read_samples(data / "validation.jsonl") if p["reference"] == "answer 3")
    assert [m["role"] for m in sample["messages"]] == ["system", "user"]
    _write_jsonl(tmp_path / "data" / "training" / "frozen_evaluation" / "holdout.jsonl", [_chat(i) for i in range(4)])
    assert len(gate_samples.load_prompts(settings, run, "holdout", 24)) == 4
    with pytest.raises(ValueError):
        gate_samples.load_prompts(settings, run, "train", 4)


def test_the_benchmarks_are_the_apps_capability_evaluation():
    offered = {row["id"]: row["cases"] for row in gate_samples.benchmarks()}
    assert set(offered) == {"smoke", "reasoning", "code", "security"} and 0 < offered["smoke"] < offered["reasoning"]
    case = gate_samples.benchmark_cases("smoke")[0]
    assert "Answer" in gate_samples.case_prompt(case)
    graded = gate_samples.grade(case, f"Answer: {case['answer']}")
    assert graded == {"id": case["id"], "status": "PASSED", "got": graded["got"]}
    assert gate_samples.grade(case, "no idea")["status"] != "PASSED"
    assert gate_samples.benchmark_cases("") == []
    with pytest.raises(ValueError):
        gate_samples.benchmark_cases("swebench")


def test_the_judge_reads_both_orders_and_agrees_or_ties():
    sample = {"messages": [{"role": "user", "content": "Why is the sky blue?"}], "reference": "Rayleigh scattering"}
    text = gate_samples.judge_messages(sample, "first answer", "second answer")[0]["content"]
    assert "ANSWER A:\nfirst answer" in text and "ANSWER B:\nsecond answer" in text and "Rayleigh" in text
    assert gate_samples.parse_vote("**WINNER:** B\nREASON: clearer") == ("B", "clearer")
    assert gate_samples.parse_vote("The winner is B") == (None, "")
    assert gate_samples.parse_vote("WINNER: **B**\nREASON: clearer") == ("B", "clearer")
    assert gate_samples.parse_vote("winner: tie") == ("TIE", "")
    assert gate_samples.winner("B", "A") == "tuned" and gate_samples.winner("A", "B") == "base"
    assert gate_samples.winner("B", "B") == "tie" and gate_samples.winner("TIE", "TIE") == "tie"
    assert gate_samples.winner(None, "A") is None


def test_the_models_proposed_for_a_run(tmp_path):
    run = tmp_path / "run-1"
    (run / files.ADAPTER).mkdir(parents=True)
    files.write_json(run / files.PLAN, {"base_model": str(tmp_path / "Qwen3-1.7B")})
    (tmp_path / "Qwen3-1.7B").mkdir()
    models = [SimpleNamespace(name=n) for n in ("run-1", "qwen3-base", "judge:8b", "chat:4b", "qwen3:1.7b")]
    steered = [SimpleNamespace(name="run-1", path=str(run / files.ADAPTER), direction=""),
               SimpleNamespace(name="qwen3-base", path=str(tmp_path / "Qwen3-1.7B"), direction="")]
    settings = SimpleNamespace(mlresearch=SimpleNamespace(training_gate_judge_model="", training_gate_auto=False,
                                                          training_gate_prompts=500, training_gate_benchmark="x"),
                               agent=SimpleNamespace(arena_critic_model="judge:8b"),
                               ollama=SimpleNamespace(default_model="chat:4b"))
    services = SimpleNamespace(settings=settings, steering=SimpleNamespace(models=lambda: steered))
    assert gate_page.defaults(services, run, models) == {"base": "qwen3-base", "tuned": "run-1", "judge": "judge:8b"}
    assert gate_page.settings_of(settings) == {"auto": False, "judge": "", "prompts": 200, "benchmark": ""}
    files.write_json(run / "export" / "export.json", {"status": "finished", "name": "run-1-lora",
                                                      "ollama_base": "qwen3:1.7b"})
    settings.agent.arena_critic_model = ""
    services.steering = None
    models.append(SimpleNamespace(name="run-1-lora"))
    assert gate_page.defaults(services, run, models) == {"base": "qwen3:1.7b", "tuned": "run-1-lora",
                                                         "judge": "chat:4b"}
    settings.ollama.default_model = "qwen3:1.7b"              # the chat's model is the base: no judge proposed
    assert gate_page.defaults(services, run, models)["judge"] == ""
