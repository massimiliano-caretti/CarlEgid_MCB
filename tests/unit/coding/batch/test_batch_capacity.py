"""
`carlegid batch`'s queue size (engine/coding/batch/capacity.py) and the batches the CLIs report for the monitor
(engine/coding/batch/registry.py). The machine figures are faked: no nvidia-smi, no /proc read, no model.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.batch import capacity
from engine.coding.batch.registry import STALE_AFTER_S, BatchRegistry, clean_item, monitor_part, registry_of
from engine.llm.residency import gpu_memory, parallel_slot
from engine.llm.residency.gpu_memory import GpuMemory


def settings(max_parallel_turns=3, container=False):
    return SimpleNamespace(server=SimpleNamespace(max_parallel_turns=max_parallel_turns),
                           ollama=SimpleNamespace(default_model="qwen3.5:9b"),
                           sandbox=SimpleNamespace(session_container=container))


class Runner:
    def __init__(self, running=0):
        self.rows = [{"conversation": f"c{i}"} for i in range(running)]

    def live_turns(self):
        return list(self.rows)


@pytest.fixture()
def machine(monkeypatch):
    """The reference machine of the repository's measures: 62 GB RAM (50 GB available), one 8 GB GPU with 1.9 GB
    free beside qwen3.5:9b at 32k (data/llamacpp_gpu_fit.json), one Ollama slot (OLLAMA_NUM_PARALLEL unset)."""
    state = {"ram": {"total_mb": 62976, "available_mb": 50865}, "gpu": GpuMemory(8192, 6333, 1859, True), "slots": 1}

    async def gpu():
        return state["gpu"]

    monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: state["ram"])
    monkeypatch.setattr(gpu_memory, "query_gpu_memory", gpu)
    monkeypatch.setattr(parallel_slot, "server_slots", lambda services, model: state["slots"])
    return state


def measure(services, runner=None, model="", session_ram_mb=0):
    return asyncio.run(capacity.measure(services, runner or Runner(), model, session_ram_mb))


def test_one_gpu_model_with_one_slot_runs_two_items_at_once(machine):
    found = measure(SimpleNamespace(settings=settings()))
    assert found["jobs"] == 2 and found["limited_by"] == ["model"]
    assert found["model"] == "qwen3.5:9b" and found["model_slots"] == 1
    assert found["ram_fits"] == (50865 - capacity.RESERVE_RAM_MB) // capacity.DEFAULT_SESSION_RAM_MB
    assert found["vram"] == {"total_mb": 8192, "free_mb": 1859} and found["session_container"] is False
    assert found["turn_slots"] == {"max": 3, "running": 0, "free": 3}


def test_the_ram_the_turn_slots_and_the_model_slots_each_lower_the_count(machine):
    services = SimpleNamespace(settings=settings(container=True))
    machine["ram"] = {"total_mb": 16000, "available_mb": 4096 + 1536}            # room for one session
    assert measure(services)["jobs"] == 1 and measure(services)["limited_by"] == ["ram"]
    machine["ram"] = {"total_mb": 16000, "available_mb": 2000}                    # none: still 1, never 0
    low = measure(services)
    assert low["jobs"] == 1 and low["ram_fits"] == 0
    machine["ram"] = {"total_mb": 64000, "available_mb": 60000}
    machine["slots"] = 4                                                          # OLLAMA_NUM_PARALLEL=4
    assert measure(services, Runner(running=2))["jobs"] == 1                     # 3 turn slots, 2 busy
    assert measure(SimpleNamespace(settings=settings(max_parallel_turns=8)))["jobs"] == 5
    assert measure(services, session_ram_mb=30000)["ram_fits"] == 1               # the caller's own allowance


def test_unreadable_figures_are_none_and_do_not_count(machine, monkeypatch):
    machine["ram"] = {}

    async def broken():
        raise OSError("no nvidia-smi")

    monkeypatch.setattr(gpu_memory, "query_gpu_memory", broken)
    found = measure(SimpleNamespace(settings=settings()), runner=object())
    assert found["ram"] is None and found["vram"] is None and found["ram_fits"] is None
    assert found["turn_slots"] == {"max": 3, "running": None, "free": None} and found["jobs"] == 2


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_the_latest_report_wins_and_a_silent_cli_shows_no_news():
    clock = Clock()
    registry = BatchRegistry(clock)
    view = registry.report("b1", {"title": "2 tasks", "jobs": 2, "items": [
        {"n": 1, "state": "running", "branch": "carlegid/batch-b1-1-x"}, {"n": 2, "state": "queued"}]})
    assert view["state"] == "running" and view["total"] == 2 and view["counts"] == {"running": 1, "queued": 1}
    clock.now += 5
    registry.report("b1", {"items": [{"n": 1, "state": "done", "files": "3"}, {"n": 2, "state": "running"}]})
    listed = registry.list()
    assert len(listed) == 1 and listed[0]["counts"] == {"done": 1, "running": 1} and listed[0]["elapsed_s"] == 5
    assert listed[0]["items"][0]["files"] == 3
    clock.now += STALE_AFTER_S + 1
    assert registry.list()[0]["state"] == "no_news"
    registry.report("b1", {"finished": True, "items": []})
    clock.now += STALE_AFTER_S + 1
    assert registry.list()[0]["state"] == "finished"


def test_items_keep_only_known_fields_and_states():
    item = clean_item({"n": "x", "state": "hacked", "title": "t" * 900, "secret": "no", "tests": "passed"})
    assert item == {"state": "failed", "title": "t" * 300, "tests": "passed"}


def test_old_finished_batches_go_first_and_the_monitor_sees_only_busy_items():
    clock = Clock()
    services = SimpleNamespace()
    assert monitor_part(services) is None                                         # no batch since the start
    registry = registry_of(services)
    registry._clock = clock
    for index in range(25):
        clock.now += 1
        registry.report(f"b{index}", {"finished": index < 10, "items": [{"n": 1, "state": "done"},
                                                                         {"n": 2, "state": "running"}]})
    names = {batch["id"] for batch in registry.list()}
    assert len(names) == 20 and not names & {"b0", "b1", "b2", "b3", "b4"}
    part = monitor_part(services)
    assert all(item["state"] == "running" for batch in part for item in batch["items"])
