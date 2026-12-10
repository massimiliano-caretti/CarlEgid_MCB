"""
UNS-7 in the tools: finetune_read checkpoints lists a run's export sources and the export's options here;
finetune_run export takes a checkpoint (latest / best / a name) and, on the merged route, an importance matrix whose
-ngl / threads come from the VRAM planner; a run with it is a GPU job (gpu.json from the start, its lease kept, the GPU
in its sandbox plan, the longer timeout) that training starts and other exports wait for. Shells, llama.cpp, the GPU
and Ollama are fakes: nothing heavy runs.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os

import pytest

from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record
from engine.tools.framework.validation import OUTPUT_STRICT, check_structured
from tests.unit.domains.science.mlresearch.test_ml_train_lora import FAKE_PID, folders, lora, shells  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context, no_gpu   # noqa: F401

HELP = "  15  or  Q4_K_M  : x\n  17  or  Q5_K_M  : x\n  18  or  Q6_K : x\n   7  or  Q8_0 : x\n  30  or  IQ4_XS  : x\n"


@pytest.fixture
def stopped(services, folders, lora, monkeypatch, tmp_path):
    """A stopped run with two checkpoints (an eval at step 100), llama.cpp with llama-imatrix, ollama on the PATH."""
    base, data = folders
    run_dir = run_record.runs_root(services.settings) / "toy-20261124_100000"
    for step in (50, 100):
        folder = run_dir / files.CHECKPOINTS / f"checkpoint-{step}"
        folder.mkdir(parents=True)
        (folder / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base)}))
        (folder / "adapter_model.safetensors").write_bytes(b"0" * 4096)
        log = [{"loss": 1.0, "step": s} for s in range(1, step + 1)] + ([{"eval_loss": 0.8, "step": 100}]
                                                                        if step == 100 else [])
        (folder / "trainer_state.json").write_text(json.dumps({"log_history": log}))
    files.write_json(run_dir / files.RUN, {"status": files.STOPPED})
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "base_model": str(base),
                                            "data_dir": str(data)})
    root = tmp_path / "llama"
    root.mkdir()
    for name in ("convert_hf_to_gguf.py", "convert_lora_to_gguf.py", "llama-quantize", "llama-imatrix"):
        (root / name).write_text("")
    ollama, imatrix = importlib.import_module("lora_ollama"), importlib.import_module("lora_imatrix")
    llama = ollama.LlamaCpp(root=root, convert_lora=root / "convert_lora_to_gguf.py",
                            convert_hf=root / "convert_hf_to_gguf.py", quantize=root / "llama-quantize")
    imatrix._types_cache[(str(root / "llama-quantize"), (root / "llama-quantize").stat().st_mtime_ns)] = \
        tuple(name for name in imatrix.OFFERED if name in imatrix.parse_types(HELP))
    for module in (importlib.import_module("lora_export"), lora):
        monkeypatch.setattr(module, "find_llamacpp", lambda binary="": llama)
    monkeypatch.setattr("engine.domains.science.mlresearch.tools.lora_export.shutil.which", lambda name: "/bin/ollama")
    return run_dir


def call(tool, arguments: dict, context):
    result = asyncio.run(tool.run(arguments, context))
    if result.ok:
        checked = check_structured(tool, result, OUTPUT_STRICT, arguments["operation"])
        assert checked.ok, checked.output
    return result


def test_checkpoints_lists_the_sources_and_the_options(services, stopped, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    result = call(FinetuneReadTool(), {"operation": "checkpoints", "args": {"handle": stopped.name}}, context)
    assert result.ok, result.output
    data = result.structured
    assert [row["name"] for row in data["checkpoints"]] == ["checkpoint-50", "checkpoint-100"]
    assert data["checkpoints"][1]["eval_loss"] == 0.8 and data["best"] == "checkpoint-100"
    assert data["export"]["quantize"] == ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "IQ4_XS"]
    assert data["export"]["imatrix"] and data["export"]["imatrix_types"] == ["Q4_K_M", "Q5_K_M", "Q6_K", "IQ4_XS"]
    assert "Best: checkpoint-100" in result.output and "path" not in data["checkpoints"][0]


def test_a_stopped_run_exports_its_best_checkpoint(services, stopped, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    result = call(FinetuneRunTool(), {"operation": "export", "args": {
        "handle": stopped.name, "ollama_base": "qwen2.5:0.5b", "checkpoint": "best"}}, context)
    assert result.ok, result.output
    assert result.structured["checkpoint"]["name"] == "checkpoint-100" and "from checkpoint-100" in result.output
    assert (stopped / "export" / "checkpoint-100" / "Modelfile").is_file()
    assert not (stopped / files.CHECKPOINTS / "checkpoint-100" / "Modelfile").exists()
    status = asyncio.run(FinetuneReadTool().run({"operation": "status", "args": {"handle": stopped.name}}, context))
    assert status.structured["export"]["checkpoint"] == "checkpoint-100"
    final = call(FinetuneRunTool(), {"operation": "export", "args": {"handle": stopped.name, "ollama_base": "q:1b"}},
                 context)
    assert not final.ok and "has no adapter yet" in final.output and "checkpoints" in final.output


def test_an_imatrix_run_is_a_supervised_gpu_job(services, stopped, shells, tmp_path, monkeypatch):
    kept = []
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.keep_lease",
                        lambda services, folder, alive, **names: kept.append((folder, alive(), names)))
    context, _ = _context(services, project_root=tmp_path)
    arguments = {"operation": "export", "args": {"handle": stopped.name, "route": "merged", "quantize": "IQ4_XS",
                                                 "checkpoint": "latest", "imatrix": True, "run": True}}
    assert FinetuneRunTool().requires_confirmation(arguments, context)
    result = call(FinetuneRunTool(), arguments, context)
    assert result.ok, result.output
    matrix = result.structured["imatrix"]
    assert matrix["ngl"] == 999 and matrix["threads"] >= 1 and matrix["gpu_lease"]     # 7.8 GB free > ~1 GB model
    started = shells[0][0]
    for part in ("--checkpoint checkpoint-100", "--imatrix", "--imatrix-ngl 999", "--gpu-lease", "--quantize IQ4_XS"):
        assert part in started["command"]
    assert started["plan"].gpu                                         # the CPU-only export keeps gpu=False
    folder = stopped / "export" / "checkpoint-100"
    assert files.read_json(folder / "gpu.json")["pid"] == FAKE_PID
    assert files.read_json(folder / "lease.json")["state"] == "pause"
    assert kept == [(folder, True, {"record": "gpu.json", "lease": "lease.json",
                                    "holder": f"importance matrix {stopped.name}"})]


def test_one_gpu_job_at_a_time_with_an_imatrix_export(services, stopped, shells, folders, tmp_path):
    folder = stopped / "export"
    files.write_json(folder / "gpu.json", {"status": files.RUNNING, "pid": os.getpid()})
    root = run_record.runs_root(services.settings)
    assert run_record.active_gpu_export(root)["handle"] == stopped.name
    context, _ = _context(services, project_root=tmp_path)
    again = call(FinetuneRunTool(), {"operation": "export", "args": {
        "handle": stopped.name, "ollama_base": "q:1b", "checkpoint": "latest", "run": True}}, context)
    assert not again.ok and "one GPU job at a time" in again.output
    base, data = folders
    start = asyncio.run(FinetuneRunTool().run({"operation": "start", "args": {"base_model": str(base),
                                                                              "data": str(data)}}, context))
    assert not start.ok and "one GPU job at a time" in start.output
    files.write_json(folder / "gpu.json", {"status": "finished", "pid": os.getpid()})
    assert run_record.active_gpu_export(root) is None


def test_the_lease_keeper_follows_the_export_files(tmp_path):
    from types import SimpleNamespace

    from engine.domains.science.mlresearch.training.lease_keeper import LeaseKeeper

    services = SimpleNamespace(residency=SimpleNamespace(is_idle=lambda: True))
    keeper = LeaseKeeper(services, tmp_path, lambda: True, only_when_away=False, record="gpu.json",
                         lease="matrix_lease.json", holder="importance matrix toy")
    lease = SimpleNamespace(requested=False, holding=lambda held: None)
    files.write_json(tmp_path / "gpu.json", {"status": files.RUNNING, "holds_gpu": True})
    assert keeper.tick(lease, SimpleNamespace(generation_busy=False)) and keeper.holder == "importance matrix toy"
    assert files.read_json(tmp_path / "matrix_lease.json")["state"] == files.GO
    assert not (tmp_path / files.LEASE).exists() and not (tmp_path / files.RUN).exists()
    files.write_json(tmp_path / "gpu.json", {"status": "finished"})
    assert not keeper.tick(lease, SimpleNamespace(generation_busy=False))      # the pass is over: the lease ends


def test_an_imatrix_plan_says_when_the_disk_is_short(services, stopped, shells, tmp_path, monkeypatch):
    context, _ = _context(services, project_root=tmp_path)
    arguments = {"operation": "export", "args": {"handle": stopped.name, "route": "merged", "quantize": "Q4_K_M",
                                                 "checkpoint": "checkpoint-50", "imatrix": True}}
    planned = call(FinetuneRunTool(), arguments, context)
    assert planned.ok and planned.structured["ran"] is False and shells[0] == []
    assert not any("would be refused" in note for note in planned.structured["notes"])
    assert planned.structured["imatrix"]["calibration"]["source"] == "training data"
    monkeypatch.setattr(files, "free_mb", lambda path: 100.0)
    short = call(FinetuneRunTool(), arguments, context)
    assert any("a run would be refused now: not enough disk" in note for note in short.structured["notes"])
    ran = call(FinetuneRunTool(), {**arguments, "args": {**arguments["args"], "run": True}}, context)
    assert not ran.ok and "the export needs" in ran.output and shells[0] == []
