"""
I19: model catalogue and first-run model guide (engine/llm/catalogue/model_catalogue.py, GET /api/system/model-catalogue).
The fit is the memory planner's own math for the detected hardware; nothing is ever downloaded (only commands shown).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from engine.llm.catalogue import model_catalogue as mc

LOCAL = ("127.0.0.1", 50000)


def _report(machine: mc.Machine, installed: set[str] | None = None) -> tuple[list[dict], dict]:
    entries = [mc._entry(model, mc.fit(model, machine, vram_reserve_mb=512 + machine.gpu_total_mb * 0.05,
                                       ram_reserve_mb=max(2048, machine.ram_total_mb * 0.1), floor=8192),
                         installed or set()) for model in mc.CATALOGUE]
    return entries, mc.propose(entries)


def test_catalogue_data_is_consistent():
    names = [model.name for model in mc.CATALOGUE]
    assert len(names) == len(set(names))
    for model in mc.CATALOGUE:
        assert model.size_gb > 0 and model.params_b > 0 and model.context > 0 and model.licence and model.layers > 0
        for use in model.uses:
            assert model.name in mc.USES[use]["order"], (model.name, use)          # every use ranks the model
    for use, spec in mc.USES.items():
        for name in spec["order"]:
            assert use in next(m for m in mc.CATALOGUE if m.name == name).uses, (name, use)


@pytest.mark.parametrize("machine, expected", [
    # a 24 GB GPU: the best of every use runs whole on the GPU
    (mc.Machine(24576, True, [], 65536, 16), {"chat": "qwen3.5:4b", "coding": "qwen3-coder:30b", "vision": "qwen3-vl:8b",
                                               "documents": "bge-m3", "media": "qwen3-vl:8b"}),
    # no GPU, 16 GB of RAM: the CPU speed limit picks small models
    (mc.Machine(0, False, [], 16000, 8), {"documents": "bge-m3"}),
])
def test_proposals_follow_the_planner_fit(machine, expected):
    entries, proposals = _report(machine)
    for use, name in expected.items():
        assert proposals[use]["model"] == name, (use, proposals[use])
    assert all(p["command"] == f"ollama pull {p['model']}" for p in proposals.values())


def test_fit_verdicts_relative_to_the_machine():
    small, big = mc.Machine(4096, True, [], 8000, 4), mc.Machine(24576, True, [], 65536, 16)
    coder = next(m for m in mc.CATALOGUE if m.name == "qwen3-coder:30b")
    tiny = next(m for m in mc.CATALOGUE if m.name == "qwen2.5-coder:1.5b")
    params = {"vram_reserve_mb": 700, "ram_reserve_mb": 2048, "floor": 8192}
    assert mc.fit(coder, small, **params)["verdict"] == "too_big"          # 19 GB > 4 GB VRAM + 6 GB RAM
    assert mc.fit(coder, big, **params)["verdict"] == "gpu"
    assert mc.fit(tiny, small, **params)["verdict"] == "gpu"
    cpu = mc.fit(tiny, mc.Machine(0, False, [], 16000, 8), **params)
    assert cpu["verdict"] == "cpu" and cpu["gpu_layers"] == 0 and cpu["usable_ctx"] <= cpu["memory_ctx"]
    split = mc.fit(next(m for m in mc.CATALOGUE if m.name == "qwen2.5-coder:14b"), mc.Machine(8192, True, [], 32000, 8), **params)
    assert split["verdict"] == "split" and 0 < split["gpu_layers"] < split["total_layers"]


def test_cpu_only_coding_proposal_is_runnable_and_never_too_big():
    entries, proposals = _report(mc.Machine(0, False, [], 16000, 8))
    by_name = {entry["name"]: entry for entry in entries}
    for use, proposal in proposals.items():
        assert by_name[proposal["model"]]["fit"]["verdict"] != "too_big", use


def test_moe_split_counts_as_a_gpu_fit_when_the_context_is_enough():
    entries, _ = _report(mc.Machine(12288, True, [], 65536, 16))
    coder = next(e for e in entries if e["name"] == "qwen3-coder:30b")
    entries = [e for e in entries if e["name"] in ("qwen3-coder:30b", "qwen2.5-coder:7b")]
    coder["fit"] = {**coder["fit"], "verdict": "split", "usable_ctx": 65536}
    assert mc.propose(entries)["coding"]["model"] == "qwen3-coder:30b"
    coder["fit"]["usable_ctx"] = 8192                          # not enough context for coding: the dense model wins
    assert mc.propose(entries)["coding"]["model"] == "qwen2.5-coder:7b"


def test_installed_models_are_flagged():
    entries, proposals = _report(mc.Machine(24576, True, [], 65536, 16), installed={"bge-m3:latest", "qwen3.5:4b"})
    flags = {entry["name"]: entry["installed"] for entry in entries}
    assert flags["bge-m3"] and flags["qwen3.5:4b"] and not flags["qwen3-vl:8b"]
    assert proposals["documents"]["installed"] is True


def test_catalogue_route_and_first_run_flag(isolated_settings, monkeypatch):
    from engine.llm.residency import memory_planner
    from engine.llm.residency.gpu_memory import GpuMemory
    from engine.main import create_app

    async def gpu():
        return GpuMemory(8192, 512, 7680, True)

    async def names():
        return ["Test GPU"]

    async def no_models():
        return []

    monkeypatch.setattr(memory_planner.planner, "query_gpu_memory", gpu)
    monkeypatch.setattr(mc, "gpu_names", names)
    with TestClient(create_app(), client=LOCAL) as local:
        services = local.app.state.services
        services.ollama.list_models = no_models
        services.memory_planner.ram = lambda: {"total_mb": 32000, "available_mb": 20000}
        monkeypatch.setattr("engine.llm.residency.gpu_memory.query_ram_memory", lambda: {"total_mb": 32000, "available_mb": 20000})
        report = local.get("/api/system/model-catalogue").json()
        assert report["machine"]["gpu"] == {"available": True, "total_mb": 8192, "names": ["Test GPU"]}
        assert report["has_chat_model"] is False and report["installed"] == []
        assert set(report["proposals"]) == set(mc.USES)
        assert all(model["approximate"] and model["command"].startswith("ollama pull ") for model in report["models"])
        assert local.get("/api/config").json()["first_run_wizard"] is True
        services.settings.interface.first_run_wizard = False
        assert local.get("/api/config").json()["first_run_wizard"] is False


def test_catalogue_never_pulls(isolated_settings, monkeypatch):
    """The guide only reads: no Ollama call other than the model list, no pull, no model load."""
    from engine.llm.residency import memory_planner
    from engine.llm.residency.gpu_memory import GpuMemory
    from engine.app.container import build_services
    import asyncio

    async def gpu():
        return GpuMemory()

    monkeypatch.setattr(memory_planner.planner, "query_gpu_memory", gpu)
    services = build_services(isolated_settings)
    calls = []

    async def listed():
        calls.append("list")
        return [{"name": "qwen3.5:4b"}]

    def forbidden(*args, **kwargs):
        raise AssertionError("the guide must not call Ollama beyond the model list")

    services.ollama.list_models = listed
    services.ollama.chat = services.ollama.generate = services.ollama.show_model = forbidden
    try:
        report = asyncio.run(mc.catalogue_report(services))
    finally:
        services.database.close()
    assert calls == ["list"] and report["has_chat_model"] is True
    assert report["machine"]["gpu"]["available"] is False
