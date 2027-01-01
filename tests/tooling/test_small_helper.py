"""
RSN-10's experiment, offline (no server, no model, no GPU): the small helper's CPU-only command and environment
(scripts/eval/small_helper.py), the helper's pair in the exposure diagnostic (scripts/eval/reasoning_exposure.py: the
hint alone against silence), each (arm, case) kept and not run again, the trials runner's checkpoint clearing a fresh
run and keeping a resumed one, the wait before a case while the owner pauses or chats, the helper's threads and
timeout reaching the hinted arm's children and its added time in the report, and the trials prepared for the owner's
go (scripts/trials/plan_waiting.py; a run of only those skips the 5-hour plan's preparation).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("eval", "trials", "bench")
import plan_waiting  # noqa: E402
import reasoning_exposure as exposure  # noqa: E402
import run_all  # noqa: E402
import small_helper  # noqa: E402
import trial_plan  # noqa: E402


def test_the_helper_runs_on_the_cpu_only_with_capped_threads(monkeypatch):
    monkeypatch.setattr(small_helper, "llama_server", lambda: "/opt/llama-server")
    command = small_helper.command(Path("/models/small.gguf"), port=8803, threads=64)
    assert command[:3] == ["/opt/llama-server", "-m", "/models/small.gguf"]
    assert command[command.index("-ngl") + 1] == "0" and command[command.index("--host") + 1] == "127.0.0.1"
    assert int(command[command.index("--threads") + 1]) <= max(1, (os.cpu_count() or 2) // 2)
    assert small_helper.cpu_only_env()["CUDA_VISIBLE_DEVICES"] == ""
    assert small_helper.HELPER_PORT not in range(8770, 8780)
    assert set(small_helper.HELPERS) == {"qwen3.5-0.8b", "smollm2-135m"}
    with pytest.raises(SystemExit):
        small_helper.helper_path("/nowhere/missing.gguf")                   # never downloaded


def test_the_smoke_structures_are_valid_and_none_is_a_bench_problem():
    from engine.agents.reasoning import representation as rep

    for key, raw in small_helper.SMOKE_STRUCTURES.items():
        structure, errors = rep.parse_object(raw)
        assert structure is not None and not errors, (key, errors)
    problems = Path(__file__).resolve().parents[2] / "eval" / "reasoning" / "problems.jsonl"
    texts = problems.read_text(encoding="utf-8")
    for raw in small_helper.SMOKE_STRUCTURES.values():
        for fact in raw.get("essential", []):
            assert fact not in texts                                          # LAB-2c: no eval data in the smoke


def test_the_helpers_pair_is_its_hint_alone_against_silence():
    plain = exposure.arms()
    assert plain["hinted"]["reasoning.method_hints"] is True
    pair = exposure.arms(assistant_url="http://127.0.0.1:8803")
    assert pair["silent"] == plain["silent"]
    assert pair["hinted"]["reasoning.method_hints"] is False and pair["hinted"]["reasoning.assistant_model"] is True
    assert pair["hinted"]["reasoning.assistant_url"] == "http://127.0.0.1:8803"
    assert "reasoning.assistant_timeout_s" not in pair["hinted"]                # 0: the settings' own (3.0)
    timed = exposure.arms(assistant_url="http://127.0.0.1:8803", assistant_timeout_s=6)
    assert timed["hinted"]["reasoning.assistant_timeout_s"] == 6.0
    assert "reasoning.assistant_timeout_s" not in timed["silent"]               # the silent arm never asks


def _args(**fields):
    return SimpleNamespace(seed=42, items=[], assistant_url="", **fields)


def test_the_helper_timeout_reaches_the_children_like_its_url():
    plain = exposure._child_command(_args(assistant_timeout=6.0), "hinted", ["task-a"])
    assert "--assistant-timeout" not in plain                                   # no helper: nothing to time out
    helper = _args(assistant_timeout=6.0)
    helper.assistant_url = "http://127.0.0.1:8803"
    command = exposure._child_command(helper, "hinted", ["task-a"])
    assert command[command.index("--assistant-url") + 1] == "http://127.0.0.1:8803"
    assert command[command.index("--assistant-timeout") + 1] == "6"
    helper.assistant_timeout = 0.0
    assert "--assistant-timeout" not in exposure._child_command(helper, "hinted", ["task-a"])


def test_the_helpers_added_time_is_in_the_report(tmp_path):
    records = [{"exposure": {"assistant": {"outcome": "hint", "ms": 1200.0}}},
               {"exposure": {"assistant": {"outcome": "fallback", "reason": "timeout after 6 s", "ms": 6001.0}}},
               {"exposure": {"assistant": {"outcome": "not_asked", "ms": 0.0}}},
               {"exposure": {}}]
    spent = exposure.helper_time(records)
    assert spent["asked"] == 2 and spent["outcomes"] == {"hint": 1, "fallback": 1} and spent["timeouts"] == 1
    assert spent["ms_total"] == 7201.0 and spent["ms_mean"] == 3600.5 and spent["ms_max"] == 6001.0
    report = {"cases": [], "silent": {}, "hinted": {}, "rescues": 0, "losses": 0, "pairs": 0, "helper_time": spent,
              "helper": {"name": "qwen3.5-0.8b", "threads": 4, "timeout_s": 6.0}}
    shown = exposure.text(report)
    assert "4 CPU threads, timeout 6 s" in shown and "1 timed out" in shown and "added 7.2 s" in shown
    facts = tmp_path / "facts.json"
    exposure.write_facts(facts, report, "qwen3.5-0.8b")
    numbers = json.loads(facts.read_text(encoding="utf-8"))["numbers"]
    assert numbers["helper_threads"] == 4 and numbers["helper_timeout_s"] == 6.0
    assert numbers["helper_ms_total"] == 7201.0 and numbers["helper_timeouts"] == 1


def test_each_case_is_kept_and_a_second_run_does_not_run_it_again(tmp_path):
    ran = []

    def child(command, name, timeout_s):
        case = command[command.index("--cases") + 1]
        ran.append((name, case))
        return {case: [{"seed": 1, "verified": True}]}

    run = exposure.kept_arm(_args(), tmp_path, busy=lambda: "", run_child=child, log=lambda _: None)
    cases = [{"id": "task-a"}, {"id": "task-b"}]
    first = run("silent", {}, cases, 3)
    assert ran == [("silent", "task-a"), ("silent", "task-b")]
    assert first["task-b"] == [{"seed": 1, "verified": True}]
    assert json.loads((tmp_path / "silent" / "task-a.json").read_text(encoding="utf-8"))[0]["verified"] is True
    assert run("silent", {}, cases, 3) == first and len(ran) == 2         # kept: not run again
    (tmp_path / "silent" / "task-b.json").unlink()
    run("silent", {}, cases, 3)
    assert ran[-1] == ("silent", "task-b")


def test_the_runners_checkpoint_clears_a_fresh_run_and_keeps_a_resumed_one(tmp_path):
    out, checkpoint = tmp_path / "small-helper", tmp_path / "small-helper.checkpoint.json"
    (out / "hinted").mkdir(parents=True)
    (out / "hinted" / "task-a.json").write_text("[]", encoding="utf-8")
    assert exposure.fresh_or_resume(out, checkpoint) is False and not (out / "hinted" / "task-a.json").exists()
    (out / "hinted" / "task-a.json").write_text("[]", encoding="utf-8")
    assert exposure.fresh_or_resume(out, checkpoint) is True and (out / "hinted" / "task-a.json").exists()


def test_a_case_waits_while_the_owner_pauses_or_chats():
    answers = iter(["paused by the owner", "paused by the owner", "1 chat(s) in progress", ""])
    slept, said = [], []
    waited = exposure.wait_if_paused(lambda: next(answers), sleep=slept.append, log=said.append)
    assert waited == 3 * exposure.PAUSE_POLL_S and len(said) == 2           # each reason said once
    assert exposure.wait_if_paused(lambda: "", sleep=slept.append) == 0.0


def test_the_waiting_trials_run_only_when_named_pause_themselves_and_resume():
    ids = [trial.id for trial in plan_waiting.WAITING]
    assert ids == ["rt10-runtime-campaign", "small-helper", "exl3-vs-gguf", "perf-1c-next-cut", "rsn-m2-pilot",
                   "shared-card", "skill-set-coding", "skill-set-other"]
    every = [t.id for t in (*trial_plan.PLAN, *trial_plan.OPTIONAL)]
    assert not set(ids) & set(every)
    ctx = trial_plan.Ctx(out=Path("/tmp/run"), work=Path("/tmp/work"), base_model="/models/Qwen3-1.7B")
    for trial in plan_waiting.WAITING:
        assert trial.lane == trial_plan.GPU and trial.pause == "self"
        command = trial.command(ctx)
        if trial.resumable:
            checkpoint = command[command.index("--checkpoint") + 1]
            assert checkpoint == str(ctx.out / f"{trial.id}.checkpoint.json")    # the runner's own checkpoint path
        assert command[command.index("--facts") + 1] == str(ctx.facts(trial.id))
        assert "--gpu-lock" not in command                     # the runner holds its own: never taken twice
        assert not any(str(port) in " ".join(command) for port in range(8770, 8780))
    rt10 = plan_waiting.WAITING[0].command(ctx)
    assert rt10[rt10.index("--vllm-model") + 1] == "/models/Qwen3-1.7B" and "--fit" in rt10
    helper = plan_waiting.WAITING[1].command(ctx)              # owner 2026-12-19: 4 threads, 6 s, this trial only
    assert helper[helper.index("--assistant-threads") + 1] == "4"
    assert helper[helper.index("--assistant-timeout") + 1] == "6"
    assert small_helper.HELPER_THREADS == 2                    # the defaults stay as they were


def test_a_run_of_only_the_waiting_trials_skips_the_plans_preparation():
    import trial_preparation

    assert trial_preparation.steps_for(plan_waiting.WAITING) == ()
    screens = next(trial for trial in trial_plan.PLAN if trial.id == "screens-engine")
    assert trial_preparation.steps_for([plan_waiting.WAITING[0], screens]) == ("samples", "yarn_gguf")
