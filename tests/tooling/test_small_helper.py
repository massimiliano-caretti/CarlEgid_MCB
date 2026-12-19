"""
RSN-10's experiment, offline (no server, no model, no GPU): the small helper's CPU-only command and environment
(scripts/eval/small_helper.py), the helper's pair in the exposure diagnostic (scripts/eval/reasoning_exposure.py: the
hint alone against silence), each (arm, case) kept and not run again, the trials runner's checkpoint clearing a fresh
run and keeping a resumed one, the wait before a case while the owner pauses or chats, and the two trials prepared
for the owner's go (scripts/trials/plan_waiting.py).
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


def _args(**fields):
    return SimpleNamespace(seed=42, items=[], assistant_url="", **fields)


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
    assert ids == ["rt10-runtime-campaign", "small-helper"]
    every = [t.id for t in (*trial_plan.PLAN, *trial_plan.OPTIONAL)]
    assert not set(ids) & set(every)
    ctx = trial_plan.Ctx(out=Path("/tmp/run"), work=Path("/tmp/work"), base_model="/models/Qwen3-1.7B")
    for trial in plan_waiting.WAITING:
        assert trial.lane == trial_plan.GPU and trial.pause == "self" and trial.resumable
        command = trial.command(ctx)
        checkpoint = command[command.index("--checkpoint") + 1]
        assert checkpoint == str(ctx.out / f"{trial.id}.checkpoint.json")    # the runner's own checkpoint path
        assert command[command.index("--facts") + 1] == str(ctx.facts(trial.id))
        assert not any(str(port) in " ".join(command) for port in range(8770, 8780))
    rt10 = plan_waiting.WAITING[0].command(ctx)
    assert rt10[rt10.index("--vllm-model") + 1] == "/models/Qwen3-1.7B" and "--fit" in rt10
