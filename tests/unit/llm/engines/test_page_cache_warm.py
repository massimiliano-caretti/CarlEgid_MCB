"""
RT-5: the page-cache warmer (engine/llm/engines/page_cache_warm.py, engines.page_cache_warm OFF by default) on small
scratch files: it warms only files whose loads showed a cold page cache, the most loaded first, whole files within
the budget; it reads what is not cached and nothing else; it stops at once (before the next chunk) when a chat or a
request starts, when the free memory falls under the reserve or the machine is under memory pressure; it does nothing
when off, before CarlEgid has been idle long enough, or with nothing to warm; and it never writes a model file.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest

from engine.core.settings.models import EnginesSettings
from engine.llm.engines import load_probe, page_cache_warm as pcw
from engine.llm.speeds import inference_metrics
from tests.unit.llm.engines.test_load_probe import drop, scratch

MB = 1 << 20


def cold(paths, at=1000.0, model="big"):
    return {"id": f"{model}-{at}", "at": at, "model": model, "weights": [str(p) for p in paths],
            "causes": [{"cause": "cold_cache", "evidence": {}}]}


def warm(paths, at=1000.0, model="big"):
    return dict(cold(paths, at, model), causes=[])


def test_only_files_whose_loads_were_cold_the_most_loaded_first(tmp_path):
    a, b, c = (scratch(tmp_path, 1, name) for name in ("a.gguf", "b.gguf", "c.gguf"))
    profiles = [cold([a], 10.0), warm([a], 11.0), warm([a], 12.0),          # a: 3 loads, one cold
                cold([b], 20.0, "small"), cold([b], 21.0, "alias"),           # b: 2 loads, both cold
                warm([c], 30.0), warm([c], 31.0), warm([c], 32.0), warm([c], 33.0),   # c: never cold
                cold([tmp_path / "gone.gguf"], 40.0),                         # a file that is not there any more
                cold([a], 10.0 - 40 * 86400)]                                 # older than the window
    rows = pcw.candidates(profiles, now=100.0)
    assert [(row.path, row.loads) for row in rows] == [(str(a), 3), (str(b), 2)]
    assert rows[1].models == ["small", "alias"] and rows[0].size == MB


def test_whole_files_within_the_budget_a_smaller_one_after_a_big_one_may_fit():
    rows = [pcw.Candidate("big", 20 * MB, 9, 0.0), pcw.Candidate("huge", 50 * MB, 5, 0.0),
            pcw.Candidate("small", 4 * MB, 2, 0.0)]
    assert [row.path for row in pcw.plan(rows, 30)] == ["big", "small"]
    assert pcw.plan(rows, 0) == []


def test_warm_file_reads_what_is_not_cached_and_stops_before_the_next_chunk(tmp_path):
    path = scratch(tmp_path, 8)
    before = os.stat(path)
    drop(path)
    if (load_probe.residency([str(path)]).cached_share or 0) > 0.5:
        pytest.skip("the scratch folder keeps every page in memory (tmpfs): run with --basetemp on a disk")
    asked = []

    def stop_after_two():
        asked.append(1)
        return "a chat turn runs" if len(asked) > 2 else ""
    done = pcw.warm_file(str(path), stop_after_two, chunk=MB)
    assert done == {"read_mb": 2.0, "skipped_mb": 0.0, "stopped": "a chat turn runs"} and len(asked) == 3
    again = pcw.warm_file(str(path), lambda: "", chunk=MB)
    assert again["stopped"] == "" and again["read_mb"] + again["skipped_mb"] == 8.0
    if load_probe.residency([str(path)]).method == "cachestat":
        assert again["skipped_mb"] == 2.0                                    # the two chunks read before
    assert load_probe.residency([str(path)]).cached_share > 0.9
    after = os.stat(path)
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)   # never written
    assert pcw.warm_file(str(tmp_path / "missing.gguf"), lambda: "")["stopped"].startswith("not readable")


class Residency:
    def __init__(self, turn_active=False, idle=True):
        self.turn_active, self.idle = turn_active, idle

    def is_idle(self):
        return self.idle


class Memory:
    def __init__(self):
        self.state = {"available_mb": 40000.0, "pressure_avg10": 0.0}

    def memory(self):
        return dict(self.state)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def make(tmp_path, *, on=True, profiles=None, budget_mb=64):
    engines = EnginesSettings(page_cache_warm=on, page_cache_budget_mb=budget_mb, page_cache_reserve_mb=8192,
                              page_cache_idle_s=300)
    services = SimpleNamespace(settings=SimpleNamespace(engines=engines, paths=SimpleNamespace(data_dir=tmp_path)),
                               residency=Residency(),
                               ollama=SimpleNamespace(gpu=SimpleNamespace(requests_in_progress=0,
                                                                          generation_busy=False)),
                               llamacpp=SimpleNamespace(_active=0, _starting=False))
    memory, clock = Memory(), Clock()
    warmer = pcw.PageCacheWarmer(services, probe=memory, clock=clock, wall=lambda: 100.0,
                                 profiles=lambda: profiles or [])
    return warmer, services, memory, clock


def test_the_switch_is_off_by_default_and_off_does_nothing(tmp_path):
    assert EnginesSettings().page_cache_warm is False and EnginesSettings().load_profile is True
    warmer, *_ = make(tmp_path, on=False, profiles=[cold([scratch(tmp_path, 1)])])
    assert asyncio.run(warmer.tick()) == "off" and warmer.last is None


def test_a_pass_only_after_the_idle_time_and_without_memory_pressure(tmp_path):
    path = scratch(tmp_path, 2)
    warmer, services, memory, clock = make(tmp_path, profiles=[cold([path])])
    assert asyncio.run(warmer.tick()).startswith("waiting")
    services.residency.turn_active = True
    clock.now = 400.0
    assert asyncio.run(warmer.tick()) == "busy: a chat turn runs or ran recently"     # the idle time starts again
    services.residency.turn_active = False
    assert asyncio.run(warmer.tick()).startswith("waiting")
    clock.now = 800.0
    memory.state["available_mb"] = 6000.0
    assert asyncio.run(warmer.tick()) == "not now: 6000 MB free, under the 8192 MB reserve"
    memory.state.update(available_mb=40000.0, pressure_avg10=12.0)
    assert asyncio.run(warmer.tick()) == "not now: memory pressure (12.0% stalled)"
    memory.state["pressure_avg10"] = 0.0
    assert asyncio.run(warmer.tick()) == "warmed 1 file(s)"
    assert warmer.last.files[0]["path"] == str(path) and warmer.last.stopped == ""
    assert warmer.state()["last"]["files"][0]["size_mb"] == 2.0 and not warmer.state()["running"]


def test_nothing_to_warm_without_a_cold_load_or_over_the_budget(tmp_path):
    path = scratch(tmp_path, 2)
    warmer, _, _, clock = make(tmp_path, profiles=[warm([path])])
    asyncio.run(warmer.tick())                          # idle from now
    clock.now = 1000.0
    assert asyncio.run(warmer.tick()) == "nothing to warm"
    warmer, _, _, clock = make(tmp_path, profiles=[cold([path])], budget_mb=1)
    asyncio.run(warmer.tick())                          # idle from now
    clock.now = 1000.0
    assert asyncio.run(warmer.tick()) == "nothing to warm"


@pytest.mark.parametrize("busy", ["request", "gpu", "llama", "metrics", "memory", "off"])
def test_the_pass_stops_at_once_on_chat_use_or_memory_pressure(tmp_path, busy, monkeypatch):
    path = scratch(tmp_path, 8)
    warmer, services, memory, clock = make(tmp_path, profiles=[cold([path])])
    asyncio.run(warmer.tick())                          # idle from now
    clock.now = 1000.0
    calls = []
    real = pcw.warm_file

    def one_chunk_then(path, should_stop, chunk=pcw.CHUNK):
        def flip():
            calls.append(1)
            if len(calls) == 2:                 # after the first chunk: the user writes, or the memory runs short
                {"request": lambda: setattr(services.residency, "turn_active", True),
                 "gpu": lambda: setattr(services.ollama.gpu, "requests_in_progress", 1),
                 "llama": lambda: setattr(services.llamacpp, "_starting", True),
                 "metrics": lambda: inference_metrics.metrics().running.__setitem__(-1, object()),
                 "memory": lambda: memory.state.__setitem__("available_mb", 100.0),
                 "off": lambda: setattr(services.settings.engines, "page_cache_warm", False)}[busy]()
            return should_stop()
        return real(path, flip, chunk=MB)
    monkeypatch.setattr(pcw, "warm_file", one_chunk_then)
    try:
        assert "stopped:" in asyncio.run(warmer.tick())
    finally:
        inference_metrics.metrics().running.pop(-1, None)
    assert len(calls) == 2 and warmer.last.files[0]["read_mb"] + warmer.last.files[0]["skipped_mb"] == 1.0
