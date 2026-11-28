"""A custom agent's own model fits this computer (engine/agents/custom/model_fit.py): GPU, RAM only, unknown."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.custom import model_fit
from engine.llm.residency.gpu_memory import GpuMemory


def planner(needed_mb: int, gpu: GpuMemory):
    async def fit_estimate(model, context, model_info=None):
        return {"fits": None if not gpu.available else needed_mb <= gpu.free_mb, "needed_mb": needed_mb}

    async def query(fresh=False):
        return gpu

    return SimpleNamespace(fit_estimate=fit_estimate, gpu=query)


def fits(services, size=8 * 1024 ** 3):
    return asyncio.run(model_fit.model_fits(services, SimpleNamespace(name="agent:8b", size_bytes=size)))


def test_gpu_whole_memory_counts():
    gpu = GpuMemory(total_mb=24000, used_mb=20000, free_mb=4000, available=True)
    assert fits(SimpleNamespace(memory_planner=planner(9000, gpu))) == (True, "")     # replaces the loaded model
    ok, why = fits(SimpleNamespace(memory_planner=planner(30000, gpu)))
    assert not ok and "24000 MB" in why


def test_ram_only_computer(monkeypatch):
    import engine.sandbox.core.detection as detection

    monkeypatch.setattr(detection, "total_memory_mb", lambda: 16000)
    services = SimpleNamespace(memory_planner=planner(9000, GpuMemory()))
    assert fits(services) == (True, "")
    services = SimpleNamespace(memory_planner=planner(14000, GpuMemory()))
    assert not fits(services)[0]


def test_nothing_measurable_fits():
    assert fits(SimpleNamespace()) == (True, "")                                       # no planner
    assert fits(SimpleNamespace(memory_planner=planner(10 ** 6, GpuMemory())), size=None) == (True, "")


def test_a_broken_estimate_never_refuses():
    async def broken(*args, **kwargs):
        raise RuntimeError("ollama down")

    assert fits(SimpleNamespace(memory_planner=SimpleNamespace(fit_estimate=broken, gpu=broken))) == (True, "")
