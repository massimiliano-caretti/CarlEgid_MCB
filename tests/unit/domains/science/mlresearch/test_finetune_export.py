"""
I213 E2 in the tools: finetune_run export plans a finished run's Ollama import (Modelfile + export.json written,
commands returned, nothing run) and, only with run: true (asked), hands train_lora.py --export-ollama --run to a
background shell of the chat; finetune_read plan carries the cost report. Shells, llama.cpp and ollama are fakes:
no Ollama model is ever created, no GPU is touched.
"""

from __future__ import annotations

import asyncio
import importlib
import json

import pytest

from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record
from engine.tools.framework.validation import OUTPUT_STRICT, check_structured
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, shells  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context, no_gpu   # noqa: F401


@pytest.fixture
def finished(services, folders, lora, monkeypatch):
    """A finished run with its adapter; llama.cpp absent, ollama on the PATH (fakes)."""
    base, _ = folders
    run_dir = run_record.runs_root(services.settings) / "toy-20261116_100000"
    adapter = run_dir / files.ADAPTER
    adapter.mkdir(parents=True)
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base)}))
    files.write_json(run_dir / files.RUN, {"status": files.FINISHED})
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "base_model": str(base)})
    exporter = importlib.import_module("lora_export")
    monkeypatch.setattr(exporter, "find_llamacpp", lambda binary="": importlib.import_module("lora_ollama").LlamaCpp())
    monkeypatch.setattr("engine.domains.science.mlresearch.tools.lora_export.shutil.which", lambda name: "/bin/ollama")
    return run_dir


def call(arguments: dict, context):
    tool = FinetuneRunTool()
    result = asyncio.run(tool.run(arguments, context))
    if result.ok:
        checked = check_structured(tool, result, OUTPUT_STRICT, arguments["operation"])
        assert checked.ok, checked.output
    return result


def test_export_plans_only_and_never_runs_without_run(services, finished, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    arguments = {"operation": "export", "args": {"handle": finished.name, "route": "merged", "name": "toy-tuned",
                                                 "quantize": "Q4_K_M"}}
    assert not FinetuneRunTool().requires_confirmation(arguments, context)
    result = call(arguments, context)
    assert result.ok and result.structured["ran"] is False and shells[0] == []
    assert result.structured["name"] == "toy-tuned" and result.structured["commands"][-1].endswith("--quantize q4_K_M")
    assert (finished / "export" / "Modelfile").read_text() == "FROM ./merged\n"
    assert json.loads((finished / "export" / "export.json").read_text())["status"] == "planned"
    assert "Nothing ran" in result.output and result.structured["ram_mb"] > 0
    status = asyncio.run(FinetuneReadTool().run({"operation": "status", "args": {"handle": finished.name}}, context))
    assert status.structured["export"]["status"] == "planned"


def test_export_with_run_asks_and_hands_the_job_to_a_background_shell(services, finished, shells, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    arguments = {"operation": "export", "args": {"handle": finished.name, "ollama_base": "qwen2.5:0.5b", "run": True}}
    assert FinetuneRunTool().requires_confirmation(arguments, context)
    result = call(arguments, context)
    assert result.ok and result.structured["ran"] is True
    started = shells[0][0]
    assert "--export-ollama" in started["command"] and started["command"].endswith("--run")
    assert "--ollama-base qwen2.5:0.5b" in started["command"] and "--python /env/bin/python" in started["command"]
    assert started["cwd"] == finished / "export"
    jobs = json.loads((context.workspace / "ml_jobs.json").read_text())
    assert jobs[result.structured["job"]]["kind"] == "lora_export"


def test_an_nvfp4_export_needs_no_ollama(services, finished, shells, tmp_path, monkeypatch):
    """FEAT-16: route nvfp4 plans the merge + nvfp4_export.py (no Modelfile) and runs without ollama on the PATH."""
    monkeypatch.setattr("engine.domains.science.mlresearch.tools.lora_export.shutil.which", lambda name: None)
    context, _ = _context(services, project_root=tmp_path)
    planned = call({"operation": "export", "args": {"handle": finished.name, "route": "nvfp4"}}, context)
    assert planned.ok and "NVFP4 folder" in planned.output and "Modelfile" not in planned.output
    assert planned.structured["commands"][-1].endswith("--replace") and planned.structured["modelfile"] == ""
    assert not (finished / "export" / "Modelfile").exists()
    result = call({"operation": "export", "args": {"handle": finished.name, "route": "nvfp4", "run": True}}, context)
    assert result.ok and result.structured["ran"] is True and "ollama create" not in result.output
    assert "--route nvfp4" in shells[0][0]["command"] and "--ollama-base" not in shells[0][0]["command"]
    jobs = json.loads((context.workspace / "ml_jobs.json").read_text())
    assert jobs[result.structured["job"]]["what"].startswith("NVFP4 export")


@pytest.mark.parametrize("change, reason", [
    ("no_adapter", "has no adapter yet"),
    ("no_ollama", "ollama is not on the PATH"),
    ("active", "one fine-tuning job at a time"),
    ("no_base", "needs ollama_base"),
])
def test_export_refusals(services, finished, shells, tmp_path, monkeypatch, change, reason):
    args = {"handle": finished.name, "ollama_base": "qwen2.5:0.5b", "run": True}
    if change == "no_adapter":
        (finished / files.ADAPTER / "adapter_config.json").unlink()
    elif change == "no_ollama":
        monkeypatch.setattr("engine.domains.science.mlresearch.tools.lora_export.shutil.which", lambda name: None)
    elif change == "active":
        import os

        other = run_record.runs_root(services.settings) / "other-1"
        files.write_json(other / files.RUN, {"status": files.RUNNING})
        files.write_json(other / files.HOST, {"pid": os.getpid()})
    else:
        args.pop("ollama_base")
    context, _ = _context(services, project_root=tmp_path)
    result = call({"operation": "export", "args": args}, context)
    assert not result.ok and reason in result.output and shells[0] == []


def test_a_network_user_never_exports(services, finished, shells, tmp_path):
    context, _ = _context(services, restricted=True, project_root=tmp_path)
    result = call({"operation": "export", "args": {"handle": finished.name, "ollama_base": "q:1b"}}, context)
    assert not result.ok and "owner" in result.output
    assert not (finished / "export").exists()


def test_the_plan_carries_the_cost_report(services, lora, folders, tmp_path):
    context, _ = _context(services, project_root=tmp_path)
    base, data = folders
    tool = FinetuneReadTool()
    result = asyncio.run(tool.run({"operation": "plan", "args": {"base_model": str(base), "data": str(data)}}, context))
    checked = check_structured(tool, result, OUTPUT_STRICT, "plan")
    assert checked.ok, checked.output
    report = result.structured["report"]
    assert set(report) >= {"backend", "memory", "speed", "disk", "energy", "warnings"}
    assert report["backend"]["backend"] == result.structured["plan"]["backend"]
    assert "ASSUMED" in report["speed"]["basis"] and report["energy"]["wh"] is None
    assert report["memory"]["vram_mb"] == result.structured["plan"]["estimated_mb"]
