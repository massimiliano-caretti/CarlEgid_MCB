"""
PC-5.2 characterisation, written BEFORE the distributed launcher moved into the training core: a run on ONE GPU (the
default, the owner's 8 GB card) must stay byte for byte the run of before. Pinned here: the plan the planner writes
(every field of plan.json), the worker's command and environment as the supervisor starts it (no torchrun, no
rendezvous variable, the process itself rather than a group), the resume command, and the engine's start command of
finetune_run (no device flag when the Training page leaves Devices alone). Nothing starts and nothing touches a GPU.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import asdict
from pathlib import Path

from engine.domains.science.mlresearch.training import run_record
from tests.unit.domains.science.mlresearch.test_ml_train_lora import (  # noqa: F401
    folders, lora, run, shells, start_args)
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context

# The plan of a 0.5B model on one 8 GB GPU with 7.5 GB free, recorded on the code of before (G:001.0650 + PC-5.3);
# PC-5.1 adds only "techniques": {} (every own technique off, the worker's path of before)
ONE_GPU_PLAN = {
    "alloc_env": {"PYTORCH_ALLOC_CONF": "expandable_segments:True"}, "backend": "carlegid",
    "backend_reason": "auto: no measured comparison of the backends on this machine yet, CarlEgid's own path",
    "base_dtype": "", "batch_size": 8, "budget_mb": 6750, "chunked_loss": True, "compile": False, "device": "cuda",
    "devices": [], "dtype": "bf16", "epochs": 2, "estimated_disk_mb": 1468, "estimated_mb": 5728, "eval_bf16": "off",
    "full_layers": 8, "grad_accum": 2, "install": [], "kernels": [], "learning_rate": 0.0002, "liger": False,
    "lora_alpha": 32, "lora_rank": 16, "method": "lora",
    "notes": ["the base model's chat template has no tool support: tool calls are rendered as text"],
    "offload_layers": 0, "ok": True, "optim": "", "packing": False, "reason": "", "recompute": "auto", "seed": 42,
    "seq_len": 768, "techniques": {}, "world_size": 1}
OFFLINE = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1"}


def _facts(module, gpus: int = 1):
    env = module.EnvFacts("/env/bin/python", {"torch": "2.11", "transformers": "5.15", "peft": "0.21",
                                              "accelerate": "1.15", "bitsandbytes": "0.50"})
    cards = [module.GpuFacts("RTX", 8192, 7500, 8.6, True), module.GpuFacts("RTX", 8192, 7400, 8.6, True)][:gpus]
    hardware = module.HardwareFacts(vendor="nvidia", backend="cuda", ram_mb=64000, gpus=cards, torch="2.11",
                                    source="torch")
    model = module.ModelFacts(path="/m", params_b=0.5, n_layers=24, hidden=896, vocab=151936, context_length=32768,
                              model_type="qwen2")
    return env, hardware, model, module.DatasetFacts(train=200, validation=20, p95_tokens=700, max_tokens=900)


def test_the_plan_of_one_gpu_is_the_plan_of_before(lora):  # noqa: F811
    env, hardware, model, data = _facts(lora)
    options = lora.TrainingOptions()
    options.measured = {}
    assert asdict(lora.plan_training(hardware, env, model, data, options=options)) == ONE_GPU_PLAN


def test_the_worker_of_one_gpu_is_started_as_before(tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.training import supervisor

    started = []

    class Fake:
        pid, returncode = 5, None

        def __init__(self, command, cwd, env):
            started.append((command, cwd, env))

        def poll(self):
            return None

    monkeypatch.setattr(supervisor.subprocess, "Popen", Fake)
    for name in ("MASTER_ADDR", "MASTER_PORT", "RANK", "WORLD_SIZE", "LOCAL_RANK", "CUDA_VISIBLE_DEVICES",
                 "CUDA_DEVICE_ORDER", *OFFLINE):     # a sandbox helper run in-process may have set the offline ones
        monkeypatch.delenv(name, raising=False)
    job = tmp_path / "run" / "plan.json"
    job.parent.mkdir()
    job.write_text(json.dumps({"plan": ONE_GPU_PLAN, "out_dir": str(job.parent)}))
    script = tmp_path / "a" / "scripts" / "training" / "train_lora.py"
    launch = supervisor.worker_launcher("/env/bin/python", script, job)
    process = launch(None)
    resumed = launch(job.parent / "checkpoints" / "checkpoint-50")
    assert isinstance(process, Fake) and isinstance(resumed, Fake)              # the process itself, no group
    (first, cwd, env), (second, _, _) = started
    assert first == ["/env/bin/python", str(script), "--worker", str(job)]
    assert second == first + ["--from-checkpoint", str(job.parent / "checkpoints" / "checkpoint-50")]
    assert cwd == str(tmp_path / "a")
    added = {key: value for key, value in env.items() if key not in __import__("os").environ}
    assert added == {**OFFLINE, "CUDA_DEVICE_ORDER": "PCI_BUS_ID"}            # no rendezvous, every GPU visible
    assert not (job.parent / "worker_exit.json").exists()


def test_the_engines_start_command_has_no_device_flag(services, lora, folders, shells, tmp_path):  # noqa: F811
    started, _ = shells
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders), context)
    assert result.ok, result.output
    run_dir = next(run_record.runs_root(services.settings).iterdir())
    words = shlex.split(started[0]["command"])
    flags = [word for word in words if word.startswith("--")]
    assert flags == ["--base-model", "--data", "--out", "--python", "--rank", "--epochs", "--seed", "--train"]
    assert words[words.index("--out") + 1] == str(run_dir) and Path(words[1]).name == "train_lora.py"
