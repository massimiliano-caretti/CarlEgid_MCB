"""
finetune_read / finetune_run (I213 M2; were ml_train lora_plan / lora_start) of the ML Research agent with the fine-tuning safety: owner only, one GPU job at a
time, the chat model's room in the VRAM check, the disk refusal, the run handed to its supervisor in
data/training/lora/ with its GPU lease, the resume of an interrupted run only on request, status and list. The
shells, the hardware and the lease are fakes: nothing starts, nothing touches a GPU.
"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context, no_gpu   # noqa: F401

# The fake supervisor's PID: above Linux's largest pid_max (2**22), so never a live process. It was 4242, and on a
# computer where a real process had that PID (the owner's) run_record.active_run took the fake run for a live one,
# so a second start in the same test was refused "one GPU job at a time".
FAKE_PID = 4_194_305


@pytest.fixture
def lora(monkeypatch):
    """train_lora.py with fake hardware (an 8 GB GPU, 7.5 GB free) and a complete training environment."""
    from engine.domains.science.mlresearch import load_train_lora

    module = load_train_lora()
    env = module.EnvFacts("/env/bin/python", {"torch": "2.11", "transformers": "5.15", "peft": "0.21",
                                              "accelerate": "1.15", "bitsandbytes": "0.50"})
    gpu = module.HardwareFacts(vendor="nvidia", backend="cuda", ram_mb=64000,
                               gpus=[module.GpuFacts("RTX", 8192, 7500, 8.6, True)])
    monkeypatch.setattr(module, "detect_env", lambda python="": env)
    monkeypatch.setattr(module, "detect_hardware", lambda python=None, runner=None: gpu)
    from engine.llm.residency import gpu_memory

    async def query():
        return gpu_memory.GpuMemory(8192, 392, 7800, True)

    async def room(services):
        return "qwen3:8b", 0.0                                # the chat model is loaded: nothing to keep

    monkeypatch.setattr(gpu_memory, "query_gpu_memory", query)
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.chat_room_mb", room)
    monkeypatch.setattr(files, "free_mb", lambda path: 10.0 ** 7)   # never this machine's real free disk (flaky)
    return module


@pytest.fixture
def folders(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 24, "hidden_size": 896,
                                                  "vocab_size": 151936, "max_position_embeddings": 32768,
                                                  "torch_dtype": "bfloat16"}))
    (base / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{% if tools %}x{% endif %}"}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(1_000_000_000)
    data = tmp_path / "examples"
    data.mkdir()
    (data / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "x" * 400}]}) + "\n")
    return base, data


@pytest.fixture
def shells(services, monkeypatch):
    started, kept = [], []

    async def start_background(conversation, name, command, cwd, log_dir, plan=None):
        started.append({"name": name, "command": command, "cwd": cwd, "plan": plan})
        return SimpleNamespace(process=SimpleNamespace(pid=FAKE_PID, returncode=None), log_path=log_dir / f"{name}.log")

    monkeypatch.setattr(services.shells, "start_background", start_background)
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.keep_lease",
                        lambda services, run_dir, alive: kept.append((run_dir, alive())))
    return started, kept


def run(tool_args: dict, context):
    """ml_train for an "action", else finetune_read / finetune_run by the operation."""
    from engine.domains.science.mlresearch.tools import MlTrainTool
    from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool

    tool = MlTrainTool() if "action" in tool_args else \
        FinetuneRunTool() if tool_args["operation"] in ("start", "resume", "stop") else FinetuneReadTool()
    return asyncio.run(tool.run(tool_args, context))


def start_args(base, data, **extra) -> dict:
    return {"operation": "start", "args": {"name": "toy", "base_model": str(base), "data": str(data), **extra}}


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #

def test_a_network_users_turn_never_starts_a_run(services, lora, folders, shells, tmp_path):
    context, _ = _context(services, restricted=True, project_root=tmp_path)
    result = run(start_args(*folders), context)
    assert not result.ok and "owner" in result.output and shells[0] == []


def test_one_gpu_job_at_a_time(services, lora, folders, shells, tmp_path):
    root = run_record.runs_root(services.settings)
    files.write_json(root / "other-1" / files.RUN, {"status": files.RUNNING})
    files.write_json(root / "other-1" / files.HOST, {"pid": os.getpid()})
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders), context)
    assert not result.ok and "other-1 is running (one GPU job at a time)" in result.output and shells[0] == []


def test_the_chat_model_keeps_its_room_in_the_vram_check(services, lora, folders, shells, tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.tools import MlTrainTool

    asked = []

    async def refusal(self, args, context):
        asked.append(args["needed_mb"])
        return "not started: the run needs about X MB"

    async def room(services):
        return "qwen3:8b", 5000.0

    monkeypatch.setattr(MlTrainTool, "_vram_refusal", refusal)
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.chat_room_mb", room)
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders), context)
    assert not result.ok and "5000 MB kept for the chat model qwen3:8b" in result.output
    assert asked and asked[0] > 5000 and shells[0] == []


def test_low_disk_refuses_the_start_and_deletes_nothing(services, lora, folders, shells, tmp_path, monkeypatch):
    monkeypatch.setattr(files, "free_mb", lambda path: 2048.0)
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders), context)
    assert not result.ok and "not enough disk" in result.output and "Nothing of yours is deleted" in result.output
    assert shells[0] == []


# --------------------------------------------------------------------------- #
# Start, status, list, resume
# --------------------------------------------------------------------------- #

def test_a_start_hands_the_run_to_its_supervisor_with_its_gpu_lease(services, lora, folders, shells, tmp_path):
    started, kept = shells
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders, seed=5), context)
    assert result.ok, result.output
    root = run_record.runs_root(services.settings)
    run_dir = next(root.iterdir())
    assert run_dir.name.startswith("toy-") and str(root).startswith(str(services.settings.paths.data_dir))
    command = started[0]["command"]
    assert "--train" in command and f"--out {run_dir}" in command and "--seed 5" in command
    assert started[0]["plan"].gpu and not started[0]["plan"].network
    assert files.read_json(run_dir / files.HOST)["pid"] == FAKE_PID and kept == [(run_dir, True)]
    assert "only_when_away" in result.output and "3.0 h, 500 Wh" in result.output
    files.write_json(run_dir / files.RUN, {"status": files.PAUSED, "reason": "a chat turn needs the VRAM"})
    files.write_json(run_dir / files.PROGRESS, {"step": 12, "loss": 0.4, "tokens": 900, "train_wall_s": 30.0})
    services.shells.background = lambda conversation: {}
    status = run({"action": "status", "name": "toy"}, context)
    assert status.ok and '"status": "paused"' in status.output and '"step": 12' in status.output
    assert result.structured["handle"] == run_dir.name
    read = run({"operation": "status", "args": {"handle": run_dir.name}}, context)
    assert read.ok and read.structured["status"] == "paused" and read.structured["step"] == 12


def test_an_interrupted_run_resumes_only_on_request_from_its_checkpoint(services, lora, shells, tmp_path):
    started, kept = shells
    root = run_record.runs_root(services.settings)
    run_dir = root / "toy-20261021_120000"
    (run_dir / files.CHECKPOINTS / "checkpoint-50").mkdir(parents=True)
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "base_model": str(tmp_path),
                                            "data_dir": str(tmp_path), "limits": {"poll_s": 2}})
    files.write_json(run_dir / files.RUN, {"status": files.RUNNING, "supervisor_pid": 2 ** 22 + 99})
    context, _ = _context(services, project_root=tmp_path)
    listing = run({"action": "list"}, context)
    assert "resumable: toy-20261021_120000" in listing.output and "handle=toy-20261021_120000" in listing.output
    runs = run({"operation": "list"}, context).structured["runs"]
    assert runs[0]["handle"] == "toy-20261021_120000" and runs[0]["resumable"] is True
    assert started == []                                     # offered, never restarted by itself
    missing = run({"operation": "resume", "args": {"handle": "nope"}}, context)
    assert not missing.ok and "no fine-tuning run named nope" in missing.output
    result = run({"operation": "resume", "args": {"handle": "toy-20261021_120000"}}, context)
    assert result.ok and "resumes from checkpoint-50" in result.output
    job = {key: result.structured[key] for key in ("job", "issued_at", "expires_at", "ttl_s")}   # I213 M3
    assert job["job"].startswith("ftj_") and job["ttl_s"] == 30 * 24 * 3600
    assert result.structured == {"operation": "resume", "handle": "toy-20261021_120000", **job,
                                 "from_checkpoint": "checkpoint-50", "when": result.structured["when"]}
    assert f"--resume {run_dir}" in started[0]["command"] and kept == [(run_dir, True)]


# --------------------------------------------------------------------------- #
# ml_train stop on a LoRA run (I213 F3)
# --------------------------------------------------------------------------- #

def test_ml_train_stop_on_a_lora_run_asks_its_supervisor_and_never_kills(services, lora, shells, tmp_path,
                                                                          monkeypatch):
    from engine.domains.science.mlresearch.tools import train

    killed = []

    async def stop_background(conversation, name):
        killed.append(name)
        return True

    monkeypatch.setattr(services.shells, "stop_background", stop_background)
    root = run_record.runs_root(services.settings)
    run_dir = root / "toy-20261201_050000"
    files.write_json(run_dir / files.RUN, {"status": files.RUNNING})
    context, _ = _context(services, project_root=tmp_path)
    train._save_jobs(context, {train.JOB_PREFIX + "toy": {"run_dir": str(run_dir), "what": "LoRA run",
                                                          "started": 0.0, "kind": "lora"}})
    result = run({"action": "stop", "name": "toy"}, context)
    assert result.ok and "saves a checkpoint" in result.output and killed == []
    asked = files.read_json(run_dir / files.STOP_REQUEST)
    assert asked["reason"] == "stopped by the owner" and asked["at"] > 0
    again = run({"action": "stop", "name": "toy"}, context)          # asked again soon: still no kill
    assert again.ok and "already asked" in again.output and killed == []
    files.write_json(run_dir / files.STOP_REQUEST, {"at": asked["at"] - train.LORA_KILL_AFTER_S - 1})
    late = run({"action": "stop", "name": "toy"}, context)           # a hung worker: the second stop kills
    assert late.ok and killed == [train.JOB_PREFIX + "toy"]
    (run_dir / files.STOP_REQUEST).unlink()
    forced = run({"action": "stop", "name": "toy", "args": {"force": True}}, context)
    assert forced.ok and killed == [train.JOB_PREFIX + "toy"] * 2 and not (run_dir / files.STOP_REQUEST).exists()
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})   # ended: only the shell is cleared
    ended = run({"action": "stop", "name": "toy"}, context)
    assert ended.ok and len(killed) == 3 and not (run_dir / files.STOP_REQUEST).exists()


# --------------------------------------------------------------------------- #
# A resume on other data
# --------------------------------------------------------------------------- #

def test_a_run_never_resumes_on_other_data_than_its_record_names(services, lora, folders, shells, tmp_path):
    started, _ = shells
    base, data = folders
    run_dir = run_record.runs_root(services.settings) / "toy-20261021_120000"
    (run_dir / files.CHECKPOINTS / "checkpoint-50").mkdir(parents=True)
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "base_model": str(base), "data_dir": str(data)})
    files.write_json(run_dir / files.RUN, {"status": files.STOPPED, "reason": "heat"})
    files.write_json(run_dir / files.REPRODUCIBILITY, {"dataset": run_record.dataset_version(data)})
    context, _ = _context(services, project_root=tmp_path)
    resume = {"operation": "resume", "args": {"handle": run_dir.name}}
    original = (data / "train.jsonl").read_text()

    (data / "train.jsonl").write_text(original + original)
    changed = run(resume, context)
    assert not changed.ok and "train.jsonl" in changed.output and "changed" in changed.output and started == []
    assert files.read_json(run_dir / files.RUN)["status"] == files.STOPPED        # still resumable
    (data / "train.jsonl").unlink()
    gone = run(resume, context)
    assert not gone.ok and "train.jsonl" in gone.output and started == []

    (data / "train.jsonl").write_text(original)                                   # its own data again
    assert run(resume, context).ok and len(started) == 1
