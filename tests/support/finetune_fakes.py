"""
A fake machine and a fake trainer for the fine-tuning tools (I213 M3 / M4 / M6 tests): no GPU, no training, no
download, nothing started. Used by tests/support/mcp_finetune_double.py (the `carlegid mcp-serve` subprocess the MCP
SDK client talks to) and by the unit tests.

  fake_machine(setattr_)   train_lora.py sees an 8 GB NVIDIA GPU (7.5 GB free) and a complete training environment;
                           the VRAM query, the chat model's room and the free disk are fixed values
  FakeTrainer              replaces services.shells.start_background: instead of the supervisor, a thread that
                           behaves like one in the run folder: run.json running, progress.json steps / loss / tokens,
                           energy and temperatures, a checkpoint; a stop_request.json -> a checkpoint, the results
                           (adapter, metrics, loss chart, a tiny "GGUF") and status "stopped by the owner"
  model_folders(root)      a base model folder (config.json, tokenizer, a sparse 1 GB safetensors) and train.jsonl
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def fake_machine(setattr_: Callable) -> None:
    from engine.domains.science.mlresearch import load_train_lora
    from engine.domains.science.mlresearch.training import lease_keeper
    from engine.domains.science.mlresearch.training import run_files as files
    from engine.llm.residency import gpu_memory

    module = load_train_lora()
    env = module.EnvFacts("/env/bin/python", {"torch": "2.11", "transformers": "5.15", "peft": "0.21",
                                              "accelerate": "1.15", "bitsandbytes": "0.50"})
    gpu = module.HardwareFacts(vendor="nvidia", backend="cuda", ram_mb=64000,
                               gpus=[module.GpuFacts("RTX", 8192, 7500, 8.6, True)])
    setattr_(module, "detect_env", lambda python="": env)
    setattr_(module, "detect_hardware", lambda python=None, runner=None: gpu)

    async def query():
        return gpu_memory.GpuMemory(8192, 392, 7800, True)

    async def room(services):
        return "qwen3:8b", 0.0

    setattr_(gpu_memory, "query_gpu_memory", query)
    setattr_(lease_keeper, "chat_room_mb", room)
    setattr_(lease_keeper, "keep_lease", lambda services, run_dir, alive: None)
    setattr_(files, "free_mb", lambda path: 10.0 ** 7)


def model_folders(root: Path) -> tuple[Path, Path]:
    base = Path(root) / "base"
    base.mkdir(parents=True, exist_ok=True)
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 24, "hidden_size": 896,
                                                  "vocab_size": 151936, "max_position_embeddings": 32768,
                                                  "torch_dtype": "bfloat16"}))
    (base / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{% if tools %}x{% endif %}"}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(1_000_000_000)
    data = Path(root) / "examples"
    data.mkdir(exist_ok=True)
    lines = [json.dumps({"messages": [{"role": "user", "content": "x" * 400}]}) for _ in range(400)]
    (data / "train.jsonl").write_text("\n".join(lines) + "\n")
    return base, data


def write_results(run_dir: Path) -> None:
    """What a finished segment leaves (the worker and the supervisor), a tiny fake of each result."""
    from engine.domains.science.mlresearch.training import run_files as files

    (run_dir / files.ADAPTER).mkdir(exist_ok=True)
    (run_dir / files.ADAPTER / "adapter_config.json").write_text(json.dumps({"r": 16}))
    (run_dir / files.ADAPTER / "adapter_model.safetensors").write_bytes(b"\0" * 64)
    files.write_json(run_dir / files.METRICS / files.RUN_METRICS,
                     {"tokens_per_s": 1200.0, "peak_vram_allocated_mb": 5100.0, "peak_rss_mb": 3000.0,
                      "energy_wh": 1.5, "temperatures_max_c": {"GPU": 71.0}})
    (run_dir / files.METRICS / "loss.png").write_bytes(PNG)
    (run_dir / "merged.Q4_K_M.gguf").write_bytes(b"GGUF" + b"\0" * 60)


class FakeTrainer:
    """services.shells.start_background, with a thread that acts as the run's supervisor (module docstring)."""

    def __init__(self, step_s: float = 0.05, steps: int = 10_000):
        self.step_s, self.steps = step_s, steps
        self.started: list[dict] = []
        self.threads: list[threading.Thread] = []

    async def start_background(self, conversation, name, command, cwd, log_dir, plan=None):
        self.started.append({"name": name, "command": command, "cwd": str(cwd)})
        self._plan(Path(cwd), command)
        thread = threading.Thread(target=self._run, args=(Path(cwd),), daemon=True)
        self.threads.append(thread)
        thread.start()
        return SimpleNamespace(process=SimpleNamespace(pid=os.getpid(), returncode=None),
                               log_path=Path(log_dir) / f"{name}.log")

    @staticmethod
    def _plan(run_dir: Path, command: str) -> None:
        """plan.json as train_lora.py's main writes it at a start (a resume keeps it)."""
        import shlex

        from engine.domains.science.mlresearch.training import run_files as files

        if (run_dir / files.PLAN).is_file():
            return
        parts = shlex.split(command)
        value = {flag: parts[parts.index(flag) + 1] for flag in ("--base-model", "--data", "--python", "--rank")
                 if flag in parts}
        files.write_json(run_dir / files.PLAN, {"plan": {"ok": True, "method": "qlora", "estimated_mb": 4800,
                                                         "lora_rank": int(value.get("--rank", 16))},
                                                "base_model": value.get("--base-model"), "data_dir": value.get("--data"),
                                                "python": value.get("--python"), "limits": {"poll_s": 2}})

    def _run(self, run_dir: Path) -> None:
        from engine.domains.science.mlresearch.training import run_files as files

        progress = files.read_json(run_dir / files.PROGRESS)
        step, tokens = int(progress.get("step") or 0), int(progress.get("tokens") or 0)
        files.update_json(run_dir / files.RUN, status=files.RUNNING, reason="", supervisor_pid=os.getpid())
        while step < self.steps:
            if (run_dir / files.STOP_REQUEST).is_file():
                (run_dir / files.CHECKPOINTS / f"checkpoint-{step}").mkdir(parents=True, exist_ok=True)
                write_results(run_dir)
                files.update_json(run_dir / files.RUN, status=files.STOPPED, reason="stopped by the owner")
                return
            step, tokens = step + 1, tokens + 128
            files.update_json(run_dir / files.PROGRESS, step=step, loss=round(2.0 / step, 4), tokens=tokens,
                              train_wall_s=round(step * self.step_s, 3))
            files.update_json(run_dir / files.RUN, energy_wh=round(step * 0.01, 3), temperatures={"GPU": 64.0})
            time.sleep(self.step_s)
        write_results(run_dir)
        files.update_json(run_dir / files.RUN, status=files.FINISHED, reason="")
