"""
PC-5.2, a real run over two processes on the CPU (torch.distributed, backend gloo) with the real worker
(scripts/training/train_lora.py --worker, lora_worker.py) on a tiny model built in code (nothing downloaded):

  two computers   played by two torchrun nodes on this computer: node 0 started as the supervisor starts it
                  (engine/llm/training/launcher.py), node 1 by `train_lora.py --join` with its own run folder, as the
                  second computer would. Both ranks step the same optimizer steps; only rank 0 writes the run's files
                  (progress, metrics, the adapter, the exit code); node 1's folder holds only its plan.json and the
                  trainer's random-number state of its own rank.
  FSDP            a job marked FSDP on one computer runs to the end through the FSDP save path (every rank
                  gathers, rank 0 writes). On the CPU accelerate trains it as DDP (it shards on GPUs only): the
                  sharding itself is for the live run on GPUs.

Skipped without a training Python with torch.distributed (gloo), transformers and peft. The rendezvous port is a free
one chosen by the system (never 8770-8779). A few seconds; nothing touches a GPU (CUDA_VISIBLE_DEVICES empty).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
from pathlib import Path

import pytest

from tests.unit.domains.science.mlresearch.training.test_lora_dpo import ROOT, _training_python


def _distributed_python() -> str | None:
    python = _training_python()
    if python is None:
        return None
    probe = subprocess.run([python, "-c", "import torch.distributed as d, sys; "
                            "sys.exit(0 if d.is_available() and d.is_gloo_available() else 1)"],
                           capture_output=True, timeout=120)
    return python if probe.returncode == 0 else None


def _free_port() -> int:
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if not 8770 <= port <= 8779:                   # CarlEgid's own ports, never used by a test
            return port
    raise RuntimeError("no free port")


RUN = r'''
import json, os, subprocess, sys
from pathlib import Path
root, out, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
sys.path[:0] = [str(root)]
from tests.support import tiny_causal_lm as tiny
from engine.llm.training import launcher
base = tiny.model_folder(out / "base"); data = tiny.write_dataset(out / "data", train=8, validation=2)
script = root / "scripts/training/train_lora.py"
plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": 1,
        "lora_rank": 4, "lora_alpha": 8, "epochs": 1, "learning_rate": 1e-3, "world_size": 2, "backend": "carlegid"}
limits = {"keep_checkpoints": 1, "checkpoint_steps": 100, "disk_margin_mb": 0}


def job(run_dir, distributed):
    run_dir.mkdir()
    written = {"plan": plan, "base_model": str(base), "data_dir": str(data), "out_dir": str(run_dir), "seed": 3,
               "limits": limits, "distributed": distributed}
    (run_dir / "plan.json").write_text(json.dumps(written))
    return run_dir / "plan.json"


def files(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


result = {}
first = job(out / "node0", {"strategy": "ddp", "nodes": 2, "node_rank": 0, "master_addr": "127.0.0.1",
                            "master_port": port, "nproc_per_node": 1, "backend": "gloo"})
layout = launcher.layout_from(first)
node0 = subprocess.Popen(launcher.command(sys.executable, script, first, launcher.local_world(first), None, layout),
                         cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
node1 = subprocess.Popen([sys.executable, str(script), "--join", str(first), "--node-rank", "1", "--base-model",
                          str(base), "--data", str(data), "--out", str(out / "node1"), "--python", sys.executable],
                         cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
import time
deadline = time.monotonic() + 300
while time.monotonic() < deadline and None in (node0.poll(), node1.poll()):
    if node0.poll() or node1.poll():                   # one node failed: the other would wait for it
        break
    time.sleep(0.2)
for node in (node0, node1):
    if node.poll() is None:
        node.terminate()
(out0, err0), (out1, err1) = node0.communicate(timeout=60), node1.communicate(timeout=60)
result["machines"] = {"codes": [node0.returncode, node1.returncode], "out": [out0, out1],
                      "err": err0[-1500:] + err1[-1500:],
                      "exit": json.loads((out / "node0" / launcher.EXIT_FILE).read_text())["code"]
                      if (out / "node0" / launcher.EXIT_FILE).is_file() else None,
                      "node0": files(out / "node0"), "node1": files(out / "node1")}
sharded = job(out / "fsdp", {"strategy": "fsdp", "nproc_per_node": 2})
done = subprocess.run(launcher.command(sys.executable, script, sharded, 2, None, launcher.layout_from(sharded)),
                      cwd=str(root), capture_output=True, text=True, timeout=300)
result["fsdp"] = {"code": done.returncode, "out": done.stdout, "err": done.stderr[-1500:], "files": files(out / "fsdp"),
                  "exit": json.loads((out / "fsdp" / launcher.EXIT_FILE).read_text())["code"]
                  if (out / "fsdp" / launcher.EXIT_FILE).is_file() else None}
print(json.dumps(result))
'''


def _steps(text: str, rank: int) -> int | None:
    """Both ranks write to one stream: their two sentences can share a line, so a line is not required to start with it."""
    found = re.search(rf"rank {rank}/2: (\d+) optimizer steps", text)
    return int(found.group(1)) if found else None


def test_two_processes_on_the_cpu_both_step_and_only_rank_zero_writes(tmp_path):
    python = _distributed_python()
    if python is None:
        pytest.skip("no training Python with torch.distributed (gloo), transformers and peft")
    script = tmp_path / "distributed_check.py"
    script.write_text(RUN)
    done = subprocess.run([python, str(script), str(ROOT), str(tmp_path), str(_free_port())], capture_output=True,
                          text=True, timeout=600, env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1",
                                                       "OMP_NUM_THREADS": "1"})
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])

    machines = result["machines"]
    assert machines["codes"] == [0, 0] and machines["exit"] == 0, machines["err"]
    steps = _steps(machines["out"][0], 0), _steps(machines["out"][1], 1)
    assert steps[0] and steps[0] == steps[1], machines["out"]                  # both ranks took the same steps
    written = set(machines["node0"])
    assert {"progress.json", "metrics/eval.json", "metrics/segments.jsonl", "adapter/adapter_model.safetensors",
            "worker_exit.json"} <= written                                      # rank 0 wrote the run's files
    assert set(machines["node1"]) - {"plan.json"} == {f for f in machines["node1"] if f.endswith("rng_state_1.pth")}
    assert json.loads(Path(tmp_path / "node1" / "plan.json").read_text())["distributed"]["node_rank"] == 1

    sharded = result["fsdp"]
    assert sharded["code"] == 0 and sharded["exit"] == 0, sharded["err"]
    assert _steps(sharded["out"], 0) and _steps(sharded["out"], 0) == _steps(sharded["out"], 1)
    assert "adapter/adapter_model.safetensors" in sharded["files"] and "worker_exit.json" in sharded["files"]
