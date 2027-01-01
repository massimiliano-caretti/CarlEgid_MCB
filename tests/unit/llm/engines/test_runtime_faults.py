"""
RT-1: the eight faults of the runtime layer the owner's study reproduced, each on the real runtime-management code with
the project's fakes (test_engine_lifecycle.py, test_engine_strata_lifecycle.py, tests/support/ollama_owner_fakes.py):
no process is started, no GPU, no model, no network. Every fix is checked on every engine it applies to.

  1  Ollama says yes to an unload but keeps the model on the GPU: nothing starts beside it (the reason says so)
  2  Ollama fails during the unload: nothing starts until its own report shows the GPU free
  3  a Strata answering "busy" to POST /unload is never signalled: the release reports, nothing starts
  4  the engine holding the GPU now includes Ollama (the switch cost of "auto")
  5  a server CarlEgid started that is alive but no longer answers is stopped before a new start (no orphan)
  6  a start is ready only when the server lists the model it was started for
  7  a turn that leaves colibrì / vLLM / Strata for Ollama or llama.cpp gives their GPU back through the lifecycle
  8  every VRAM reclaim of the llama.cpp backend unloads only CarlEgid's own Ollama models, never another program's
"""

from __future__ import annotations

import asyncio
import signal
from dataclasses import replace
from types import SimpleNamespace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.engines import SERVERS, routing
from engine.llm.engines.registry import selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.memory_planner import GpuMemory
from tests.support.ollama_owner_fakes import GB, LoadedModels
from tests.unit.llm.engines.test_engine_lifecycle import make, owned_file
from tests.unit.llm.engines.test_engine_strata_lifecycle import PACK, make_strata, signalled

MODELS = {"colibri": "Inkling-Q4", "vllm": "Qwen3-4B", "strata": PACK}
MB = 1024 * 1024


def build(tmp_path, engine: str, **kwargs):
    """(lifecycle, host, probe, ollama, settings) ready to start `engine` with its fake model."""
    return make_strata(tmp_path) if engine == "strata" else make(tmp_path, **kwargs)


def start(life, engine: str):
    return asyncio.run(life.ensure(engine, MODELS[engine]))


# --------------------------------------------------------------------------- #
# 1, 2: Ollama's unload confirmed by its own report, never assumed
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("engine", SERVERS)
def test_1_an_acknowledged_unload_that_keeps_the_vram_starts_nothing(tmp_path, engine):
    life, host, _, ollama, _ = build(tmp_path, engine)

    async def acknowledged(model):              # Ollama answers 200 and keeps reporting the model on the GPU
        ollama.unloaded.append(model)
    ollama.unload_model = acknowledged
    began = life._clock()
    outcome = start(life, engine)
    assert not outcome.ok and not host.started
    assert "qwen3.5:9b" in outcome.reason and "still" in outcome.reason
    assert ollama.unloaded == ["qwen3.5:9b"] and 20 <= life._clock() - began < 30      # a bounded wait, then a report


@pytest.mark.parametrize("settles", [False, True])
@pytest.mark.parametrize("engine", SERVERS)
def test_1_the_vram_is_measured_back_not_only_reported(tmp_path, engine, settles):
    life, host, _, ollama, _ = build(tmp_path, engine)
    reads = []

    async def runner_exiting():                 # /api/ps is clean at once, the runner's 4 GB come back later (or never)
        reads.append(1)
        held = 4096 if len(reads) < 4 or not settles else 0       # qwen3.5:9b's 4 GB, held before the unload too
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - held)
    life._gpu = runner_exiting
    outcome = start(life, engine)
    assert outcome.ok is settles and len(host.started) == int(settles) and ollama.unloaded == ["qwen3.5:9b"]
    if not settles:
        assert "MB free" in outcome.reason and "not started" in outcome.reason


@pytest.mark.parametrize("engine", SERVERS)
def test_1_no_gpu_to_measure_trusts_ollamas_report(tmp_path, engine):
    life, host, _, _, _ = build(tmp_path, engine)

    async def no_gpu():
        return SimpleNamespace(available=False, total_mb=0, free_mb=0)
    life._gpu = no_gpu
    assert start(life, engine).ok and len(host.started) == 1


@pytest.mark.parametrize("engine", SERVERS)
def test_2_an_unload_that_fails_starts_nothing(tmp_path, engine):
    life, host, _, ollama, _ = build(tmp_path, engine)

    async def broken(model):
        raise RuntimeError("Ollama 500: unload failed")
    ollama.unload_model = broken
    outcome = start(life, engine)
    assert not outcome.ok and not host.started and "qwen3.5:9b" in outcome.reason
    assert "Ollama 500" in outcome.reason


@pytest.mark.parametrize("engine", SERVERS)
def test_2_an_unload_that_fails_but_frees_the_gpu_starts(tmp_path, engine):
    life, host, _, ollama, _ = build(tmp_path, engine)

    async def failed_after(model):              # the answer is lost, the model leaves anyway
        ollama.ps.pop(model, None)
        raise RuntimeError("ReadTimeout")
    ollama.unload_model = failed_after
    outcome = start(life, engine)
    assert outcome.ok and outcome.started and len(host.started) == 1


@pytest.mark.parametrize("engine", SERVERS)
def test_1_ollama_down_from_the_start_holds_nothing(tmp_path, engine):
    life, host, _, ollama, _ = build(tmp_path, engine)

    async def down(max_age=0):
        raise ConnectionError("refused")
    ollama.loaded_models = down
    assert start(life, engine).ok and len(host.started) == 1                # as before: nothing of Ollama to free


# --------------------------------------------------------------------------- #
# 3: "busy" is never a signal
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("path", ["release", "colibri", "vllm"])
def test_3_a_busy_strata_is_never_signalled(tmp_path, path):
    life, host, probe, _, _ = make_strata(tmp_path)
    assert start(life, "strata").ok
    pid = life.owned("strata").pid
    probe.unload_answer = "busy"
    began = life._clock()
    outcome = asyncio.run(life.release("strata")) if path == "release" else start(life, path)
    assert not outcome.ok and "busy" in outcome.reason
    assert signalled(host, pid) == [] and host.alive(pid) and life.owned("strata") is not None
    assert len(host.started) == 1                                            # nothing started beside it
    assert len(probe.unloads) >= 2 and life._clock() - began <= 5 + 2        # asked again within stop_timeout_s
    probe.unload_answer = "unloaded"                                         # its request ends: released then
    again = asyncio.run(life.release("strata")) if path == "release" else start(life, path)
    assert again.ok and signalled(host, pid) == [] and life.released == {"strata"}


# --------------------------------------------------------------------------- #
# 4: the engine holding the GPU includes Ollama
# --------------------------------------------------------------------------- #

def _selector(life, ollama=None, llamacpp=None):
    return SimpleNamespace(lifecycle=life, _services=SimpleNamespace(llamacpp=llamacpp, ollama=ollama))


def test_4_ollama_holding_the_model_is_the_loaded_engine(tmp_path):
    life, _, _, ollama, _ = make(tmp_path)                                  # qwen3.5:9b loaded, 4 GB on the GPU
    assert asyncio.run(routing._loaded_engine(_selector(life, ollama), "qwen3.5:9b")) == "ollama"
    assert asyncio.run(routing._loaded_engine(_selector(life, ollama), "qwen3.5:9b:latest")) == "ollama"
    assert asyncio.run(routing._loaded_engine(_selector(life, ollama), "other:4b")) == ""     # it would load too


@pytest.mark.parametrize("holder", ["ollama-ram", "none", "llamacpp", *SERVERS])
def test_4_every_engine_is_seen_holding_the_gpu(tmp_path, holder):
    life, _, _, ollama, _ = build(tmp_path, holder if holder in SERVERS else "colibri")
    ollama.ps.clear()
    llama = SimpleNamespace(_server=SimpleNamespace(model="x")) if holder == "llamacpp" else None
    if holder in SERVERS:
        assert start(life, holder).ok
    if holder == "ollama-ram":
        ollama.load("qwen3.5:9b", vram=False)                                # wholly in RAM: not on the GPU
    expected = {"ollama-ram": "", "none": ""}.get(holder, holder)
    assert asyncio.run(routing._loaded_engine(_selector(life, ollama, llama), "qwen3.5:9b")) == expected


def test_4_an_unreadable_ollama_is_not_the_loaded_engine(tmp_path):
    life, _, _, ollama, _ = make(tmp_path)

    async def down(max_age=0):
        raise ConnectionError("refused")
    ollama.loaded_models = down
    assert asyncio.run(routing._loaded_engine(_selector(life, ollama), "qwen3.5:9b")) == ""


# --------------------------------------------------------------------------- #
# 5: an owned server alive but silent is stopped before a new start
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("engine", SERVERS)
def test_5_a_silent_owned_server_is_stopped_before_a_new_start(tmp_path, engine):
    life, host, _, _, _ = build(tmp_path, engine)
    assert start(life, engine).ok
    first = life.owned(engine).pid
    host.procs[first]["answers"] = False                                     # alive, no longer answers /health
    again = start(life, engine)
    assert again.ok and again.started
    second = life.owned(engine).pid
    assert second != first and signalled(host, first)[:1] == [signal.SIGINT] and not host.alive(first)
    assert set(owned_file(tmp_path)) == {engine} and owned_file(tmp_path)[engine]["pid"] == second
    asyncio.run(life.shutdown())
    assert not any(proc["alive"] for proc in host.procs.values()) and owned_file(tmp_path) == {}


@pytest.mark.parametrize("engine", SERVERS)
def test_5_a_silent_server_that_will_not_stop_blocks_a_second_start(tmp_path, engine):
    life, host, _, _, _ = build(tmp_path, engine)
    assert start(life, engine).ok
    first = life.owned(engine).pid
    host.procs[first].update(answers=False, dies_on=set())
    again = start(life, engine)
    assert not again.ok and "still runs" in again.reason and len(host.started) == 1
    assert owned_file(tmp_path)[engine]["pid"] == first                      # still recorded: never an orphan


# --------------------------------------------------------------------------- #
# 6: ready means serving the model it was started for
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("engine", SERVERS)
def test_6_a_server_listing_another_model_is_not_ready(tmp_path, engine):
    life, host, probe, _, _ = build(tmp_path, engine)

    async def someone_else(url, key=""):
        return ["someone-else-q4"]
    probe.served = someone_else
    outcome = start(life, engine)
    assert not outcome.ok and "someone-else-q4" in outcome.reason and MODELS[engine] in outcome.reason
    pid = host.next_pid
    assert signalled(host, pid)[:1] == [signal.SIGINT] and owned_file(tmp_path) == {}


@pytest.mark.parametrize("engine", SERVERS)
def test_6_an_unreadable_list_is_trusted_as_before(tmp_path, engine):
    life, host, probe, _, _ = build(tmp_path, engine)

    async def unreadable(url, key=""):
        return []
    probe.served = unreadable
    assert start(life, engine).ok and len(host.started) == 1


# --------------------------------------------------------------------------- #
# 7: a turn that goes local gives the managed runtime's GPU back
# --------------------------------------------------------------------------- #

class _Models:
    def __init__(self, *infos):
        self.infos = {item.name: item for item in infos}

    async def get(self, name):
        return self.infos.get(name)


def _turn(tmp_path, engine: str, choice: str | None, model: str = "qwen3.5:9b", source: str = "ollama"):
    life, host, probe, ollama, settings = build(tmp_path, engine)
    assert start(life, engine).ok
    pid = life.owned(engine).pid
    settings.paths = SimpleNamespace(data_dir=tmp_path / "data")
    info = SimpleNamespace(name=model, source=source, size_bytes=0, has_vision=False)
    services = SimpleNamespace(settings=settings, models=_Models(info), ollama=ollama, llamacpp=None,
                               remote_models=None)
    selector = selector_of(services)
    selector.lifecycle = life
    if choice:
        selector.preferences.set(None, model, choice)
    events: list = []

    async def emit(event):
        events.append(event)

    chosen = asyncio.run(routing.apply(services, info, SimpleNamespace(user_id=None, restricted=False), emit))
    return SimpleNamespace(life=life, host=host, probe=probe, pid=pid, chosen=chosen, info=info)


@pytest.mark.parametrize("choice", [None, "ollama"])
@pytest.mark.parametrize("engine", SERVERS)
def test_7_leaving_a_managed_runtime_for_ollama_releases_it(tmp_path, engine, choice):
    turn = _turn(tmp_path, engine, choice)
    assert turn.chosen is turn.info
    if engine == "strata":                                                   # unloads, keeps running
        assert turn.life.released == {"strata"} and turn.host.alive(turn.pid) and not signalled(turn.host, turn.pid)
    else:                                                                    # cannot unload: stopped
        assert signalled(turn.host, turn.pid) == [signal.SIGINT] and turn.life.owned(engine) is None


def test_7_a_remote_model_leaves_the_local_runtime_alone(tmp_path):
    turn = _turn(tmp_path, "colibri", None, model="gpt@work", source="remote")
    assert turn.host.alive(turn.pid) and not signalled(turn.host, turn.pid)


# --------------------------------------------------------------------------- #
# 8: the llama.cpp backend's VRAM reclaim never unloads another program's model
# --------------------------------------------------------------------------- #

class _LlamaOllama(LoadedModels):
    """The parts of OllamaClient the llama.cpp backend uses, on the owner fakes' /api/ps."""

    def __init__(self):
        super().__init__()
        self.gpu, self.dispatch = GpuCoordinator(), None

    async def list_running(self):
        return await self.loaded_models()

    async def show_model(self, model):
        raise RuntimeError(f"Ollama does not have {model}")


def _llama_backend(tmp_path):
    from engine.llm.backends import llamacpp as lb

    async def probe():
        return GpuMemory(8192, 8192, 0, True)
    ollama = _LlamaOllama()
    ollama.load("chat:9b")                                                   # CarlEgid's own, idle
    ollama.load("judge:7b", owner="other")                                   # another program's, 4 GB on the GPU
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary="/none"), ollama, tmp_path / "data",
                                 default_context=4096, gpu_probe=probe, which=lambda name: None)
    return backend, ollama


@pytest.mark.parametrize("path", ["dense", "moe", "copy"])
def test_8_the_llamacpp_reclaim_never_unloads_another_programs_model(tmp_path, path):
    backend, ollama = _llama_backend(tmp_path)

    async def scenario():
        if path == "dense":                                                  # local_gpu._local_gpu_plan
            names, mb = await backend._reclaimable_ollama()
            assert names == ["chat:9b"] and mb == 4 * GB // MB
            await backend._unload_ollama_models(names)
        elif path == "moe":                                                  # server_lifecycle: attention needs room
            assert await backend._own_ollama_vram_mb() == 4 * GB // MB
            await backend._unload_ollama_models(None)
        else:                                                                # Ollama's copy of the served model
            assert await backend._own_ollama_vram_mb("judge:7b") == 0
            assert await backend._own_ollama_vram_mb("chat:9b") == 4 * GB // MB
            await backend._unload_ollama_models(["judge:7b", "chat:9b"])
    asyncio.run(scenario())
    assert ollama.unloaded == ["chat:9b"] and "judge:7b" in ollama.ps


def test_8_while_another_request_runs_only_own_embedding_models_move(tmp_path):
    backend, ollama = _llama_backend(tmp_path)
    ollama.load("bge-m3:latest")
    ollama.load("nomic-embed-text:latest", owner="other")

    async def scenario():
        async with backend._ollama.gpu.shared(), backend._ollama.gpu.shared():   # ours + another chat's
            return await backend._reclaimable_ollama()
    assert asyncio.run(scenario()) == (["bge-m3:latest"], 4 * GB // MB)
