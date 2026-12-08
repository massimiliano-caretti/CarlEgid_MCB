"""
FEAT-17: data-parallel training over several GPUs (scripts/training/lora_ddp.py, engine/.../training/ddp_launch.py,
the supervisor's launcher). Pure: one GPU unless asked and the plan fits on at least two (the accumulation divided so
the effective batch stays, the owner's own kept), the unsloth backend kept on one GPU; the command is the script for
one process and torchrun for more; the launcher answers rank 0's exit code from its file (torchrun's own is 0), and
never an older segment's. With a training Python (skipped otherwise), through torchrun on the CPU (gloo): two
processes train like one with twice the accumulation (the same steps, the validation losses within 1e-3), and a step
cap decided by rank 0 stops every rank with rank 0's exit code.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import ddp_launch
from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python

add_script_folders("training")
ddp = importlib.import_module("lora_ddp")


def _plan(**extra):
    return SimpleNamespace(ok=True, device="cuda", estimated_mb=5000, backend="carlegid", batch_size=2, grad_accum=8,
                           notes=[], **extra)


def _hardware(*free):
    return SimpleNamespace(gpus=[SimpleNamespace(free_mb=value) for value in free])


def test_several_gpus_only_when_asked_and_when_the_plan_fits():
    plan = _plan()
    ddp.choose(plan, _hardware(7600, 7600), 1)
    assert not hasattr(plan, "world_size") and plan.grad_accum == 8                   # 1: the plan of before
    plan = _plan()
    ddp.choose(plan, _hardware(7600, 7600, 7600), 0)
    assert plan.world_size == 3 and plan.grad_accum == 3 and "3 GPUs in data parallel" in plan.notes[-1]
    plan = _plan()
    ddp.choose(plan, _hardware(7600, 7600, 7600), 2)
    assert plan.world_size == 2 and plan.grad_accum == 4
    small = _plan()
    ddp.choose(small, _hardware(7600, 3000), 0)
    assert not hasattr(small, "world_size") and "fewer than two" in small.notes[-1]
    unsloth = _plan(); unsloth.backend = "unsloth"
    ddp.choose(unsloth, _hardware(7600, 7600), 0)
    assert not hasattr(unsloth, "world_size") and "one GPU" in unsloth.notes[-1]
    own = _plan()
    ddp.choose(own, _hardware(7600, 7600), 0, own_accumulation=True)
    assert own.world_size == 2 and own.grad_accum == 8
    cpu = _plan(); cpu.device = "cpu"
    ddp.choose(cpu, _hardware(7600, 7600), 0)
    assert not hasattr(cpu, "world_size")


def test_the_command_and_the_exit_code_of_rank_zero(tmp_path):
    assert ddp_launch.command("py", "t.py", "p.json", 1) == ["py", "t.py", "--worker", "p.json"]
    assert ddp_launch.command("py", "t.py", "p.json", 2, "ck") == [
        "py", "-m", "torch.distributed.run", "--standalone", "--nproc_per_node=2", "t.py", "--worker", "p.json",
        "--from-checkpoint", "ck"]
    process = SimpleNamespace(pid=7, poll=lambda: 0, wait=lambda timeout=None: 0, returncode=0)
    launched = ddp_launch.Launched(process, tmp_path)
    assert launched.poll() == 0 and launched.pid == 7                                  # no file: torchrun's own
    (tmp_path / ddp_launch.EXIT_FILE).write_text(json.dumps({"code": 75}))
    assert launched.poll() == 75 and launched.wait() == 75 and launched.returncode == 75
    failed = ddp_launch.Launched(SimpleNamespace(pid=8, poll=lambda: 1, wait=lambda timeout=None: 1, returncode=1),
                                 tmp_path)
    assert failed.poll() == 1                                                         # a rank crashed: the failure


def test_the_supervisors_launcher_starts_torchrun_for_a_ddp_plan(tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.training import supervisor

    started = []

    class Fake:
        pid = 11

        def __init__(self, command, cwd, env):
            started.append(command)

        def poll(self):
            return 0

    monkeypatch.setattr(supervisor.subprocess, "Popen", Fake)
    job = tmp_path / "plan.json"
    script = tmp_path / "a" / "b" / "train_lora.py"
    (tmp_path / ddp_launch.EXIT_FILE).write_text(json.dumps({"code": 3}))           # an older segment's
    for world in (1, 2):
        job.write_text(json.dumps({"plan": {"world_size": world}}))
        launched = supervisor.worker_launcher("py", script, job)(None)
        assert ("torch.distributed.run" in started[-1]) == (world == 2)
    assert isinstance(launched, ddp_launch.Launched) and not (tmp_path / ddp_launch.EXIT_FILE).exists()


RUN = r'''
import json, subprocess, sys
from pathlib import Path
root, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path[:0] = [str(root)]
from tests.support import tiny_causal_lm as tiny
from engine.domains.science.mlresearch.training import ddp_launch
base = tiny.model_folder(out / "base"); data = tiny.write_dataset(out / "data", train=16, validation=4)
result = {}
for name, world, accum, cap in (("one", 1, 2, 0), ("two", 2, 1, 0), ("capped", 2, 1, 3)):
    run_dir = out / name; run_dir.mkdir()
    plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": accum,
            "lora_rank": 4, "lora_alpha": 8, "epochs": 2, "learning_rate": 1e-3, "world_size": world, "backend": "carlegid"}
    # disk_margin_mb 0: these runs write a few MB; the 10 GB default margin stops a run at its checkpoint whenever the
    # temporary folder (a tmpfs the parallel shards share) has less than that free
    limits = {"keep_checkpoints": 1, "checkpoint_steps": 100, "disk_margin_mb": 0,
              **({"max_steps": cap} if cap else {})}
    (run_dir / "plan.json").write_text(json.dumps({"plan": plan, "base_model": str(base), "data_dir": str(data),
                                                   "out_dir": str(run_dir), "seed": 3, "limits": limits}))
    command = ddp_launch.command(sys.executable, root / "scripts/training/train_lora.py", run_dir / "plan.json", world)
    process = subprocess.Popen(command, cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    launched = ddp_launch.Launched(process, run_dir) if world > 1 else process
    _, err = process.communicate(timeout=900)
    progress = json.loads((run_dir / "progress.json").read_text())
    curve = [json.loads(l)["eval_loss"] for l in (run_dir / "metrics/eval_curve.jsonl").read_text().splitlines()] \
        if (run_dir / "metrics/eval_curve.jsonl").is_file() else []
    result[name] = {"code": launched.returncode, "raw": process.returncode, "step": progress.get("step"),
                    "curve": curve, "adapter": (run_dir / "adapter").is_dir(), "err": err[-800:]}
print(json.dumps(result))
'''


def test_two_processes_train_like_one_and_stop_together(tmp_path):
    python = _training_python()
    if python is None:
        pytest.skip("no training Python with torch, transformers and peft")
    script = tmp_path / "ddp_check.py"
    script.write_text(RUN)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path)], capture_output=True, text=True, timeout=1800,
                          env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1", "OMP_NUM_THREADS": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    one, two, capped = result["one"], result["two"], result["capped"]
    assert one["code"] == two["code"] == 0, (one["err"], two["err"])
    assert one["step"] == two["step"] and len(one["curve"]) == len(two["curve"]) == 2
    assert all(abs(a - b) < 1e-3 for a, b in zip(one["curve"], two["curve"]))      # the same training, split
    assert capped["raw"] == 0 and capped["code"] == 3 and capped["step"] == 3        # rank 0's STOP, every rank
    assert not capped["adapter"]
    assert not Path(tmp_path / "one" / ddp_launch.EXIT_FILE).exists()
