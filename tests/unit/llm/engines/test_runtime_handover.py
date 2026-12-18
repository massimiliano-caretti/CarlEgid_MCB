"""
RT-2, the turn's side of the runtime coordinator (engine/llm/engines/handover.py, routing.py, the memory planner's turn
hooks, the residency's unloads) on the real routing, lifecycle and GpuCoordinator with the RT-1 fakes: no process, no
GPU, no model, no network.

  8   a turn's engine is reserved from its routing to its end (tools included): no other turn releases it meanwhile
  9   a symmetric handover between every pair of runtimes: only the turn's engine holds the GPU afterwards
  10  "not released" re-plans: the busy server that serves the model takes the turn, else the turn says why
  11  a server that fails before serving gives the turn back to the engine that served the model last
  12  the residency's own unloads (slow mode's embedding model, chat-first's reload) move only CarlEgid's idle models
  13  off: the coordinator is never imported and every path is as before
"""

from __future__ import annotations

import asyncio
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from engine.llm.context import turn_context_pin
from engine.llm.engines import SERVERS, routing
from engine.llm.engines import runtime_states as rs
from engine.llm.engines.coordinator import coordinator_of
from engine.llm.engines.registry import EngineOption, selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.unit.llm.engines.test_engine_lifecycle import FakeLlama
from tests.unit.llm.engines.test_engine_strata_lifecycle import make_strata, signalled
from tests.unit.llm.engines.test_runtime_coordinator import Running, ensure
from tests.unit.llm.engines.test_runtime_faults import MODELS

TARGETS = {engine: f"{model}@{engine}" for engine, model in MODELS.items()}


class Models:
    def __init__(self, *infos):
        self.infos = {item.name: item for item in infos}

    async def get(self, name):
        return self.infos.get(name)

    def sync_extra(self):
        pass


class Llama(FakeLlama):
    """The llama.cpp backend serving the turn's model (handles it), idle unless told otherwise."""

    def __init__(self, serving=False):
        super().__init__()
        self._server = SimpleNamespace(model="qwen3.5:9b") if serving else None
        self._active = 0

    def handles(self, model, messages=None):
        return model == "qwen3.5:9b"

    def local_model(self, name):
        return None

    def route_turns(self):
        pass

    def gpu_holder(self):
        return (self._server.model, 3000) if self._server is not None else None


def world(tmp_path, *, llama=None, on=True):
    """A selector on the fakes with the coordinator (`on`), the turn's model qwen3.5:9b on Ollama."""
    life, host, probe, ollama, settings = make_strata(tmp_path)
    settings.engines.runtime_coordinator = on
    settings.paths = SimpleNamespace(data_dir=tmp_path / "data")
    ollama.gpu = GpuCoordinator()
    life._llamacpp = lambda: llama
    measured = life._gpu

    async def gpu():                                     # the llama-server's 3 GB too, while it runs
        found = await measured()
        held = 3000 if llama is not None and getattr(llama, "_server", None) is not None else 0
        return SimpleNamespace(available=True, total_mb=found.total_mb, free_mb=found.free_mb - held)
    life._gpu = gpu
    info = SimpleNamespace(name="qwen3.5:9b", source="ollama", size_bytes=4 << 30, has_vision=False)
    served = [SimpleNamespace(name=target, source="remote", size_bytes=0, has_vision=False)
              for target in TARGETS.values()]
    services = SimpleNamespace(settings=settings, models=Models(info, *served), ollama=ollama, llamacpp=llama,
                               remote_models=None, memory_planner=SimpleNamespace(runtime_turns=None))
    selector = selector_of(services)
    if selector._coordinator is not None:
        selector._coordinator.detach()
        selector._coordinator = None
    selector.lifecycle = life
    coordinator = coordinator_of(selector)
    events: list = []

    async def emit(event):
        events.append(event)
    return SimpleNamespace(life=life, host=host, probe=probe, ollama=ollama, settings=settings, info=info,
                           services=services, selector=selector, coordinator=coordinator, events=events, emit=emit)


def as_turn(turn_id, coroutine):
    """`coroutine` run as the turn `turn_id` (the planner's turn_opened sets it in the turn's task)."""
    async def inside():
        turn_context_pin._TURN.set(turn_id)
        return await coroutine
    return asyncio.create_task(inside())


async def apply(w, choice=None, turn="turn-A"):
    if choice:
        w.selector.preferences.set(None, w.info.name, choice)
    request = SimpleNamespace(user_id=None, restricted=False)
    return await as_turn(turn, routing.apply(w.services, w.info, request, w.emit))


def texts(w) -> list[str]:
    return [str(event.data.get("text", "")) for event in w.events]


def option_for(w, available: dict[str, str]):
    """selector.option answering from `available` ({engine: target}), every other engine unavailable."""
    async def option(model, engine, *, restricted=False, probe=True):
        target = available.get(engine, "")
        return EngineOption(engine=engine, label=engine, available=bool(target), reason="" if target else "no",
                            target=target)
    w.selector.option = option


# --------------------------------------------------------------------------- #
# 8: the turn's reservation
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("engine", SERVERS)
def test_8_a_turn_holds_its_server_until_it_ends(tmp_path, engine):
    w = world(tmp_path)
    option_for(w, {engine: TARGETS[engine]})

    async def scenario():
        first = await apply(w, engine, "turn-A")             # turn A answers with the server, then runs a tool
        assert first.name == TARGETS[engine]
        other = "vllm" if engine != "vllm" else "colibri"
        option_for(w, {other: TARGETS[other]})
        w.selector.preferences.set(None, w.info.name, other)
        second = await apply(w, None, "turn-B")              # turn B wants another engine while A runs
        held = w.coordinator.last.held, w.coordinator.last.reason
        w.coordinator.turn_closed("turn-A")                  # A and B end (the planner's turn_closed)
        w.coordinator.turn_closed("turn-B")
        third = await apply(w, None, "turn-C")
        return first, second, held, third, other
    first, second, held, third, other = asyncio.run(scenario())
    assert held[0] == [engine] and "in use by 1 running turn" in held[1]
    assert second.name == TARGETS[engine]                    # re-planned onto the server A uses: never released
    assert any("back to" in text for text in texts(w))
    assert third.name == TARGETS[other]


def test_8_the_planner_tells_the_coordinator_the_turn_ended():
    from engine.llm.residency.memory_planner import MemoryPlanner

    planner = MemoryPlanner.__new__(MemoryPlanner)
    planner._init_turn_pin(None)
    closed = []
    planner.runtime_turns = SimpleNamespace(turn_closed=closed.append)
    planner.turn_opened("turn-A")
    assert turn_context_pin.current_turn() == "turn-A"
    planner.turn_closed("turn-A")
    assert closed == ["turn-A"]


def test_8_a_turn_that_never_closed_expires(tmp_path):
    w = world(tmp_path)
    now = [1000.0]
    w.coordinator._wall = lambda: now[0]

    async def scenario():
        await as_turn("turn-A", asyncio.sleep(0))
        task = as_turn("turn-A", asyncio.sleep(0))
        await task
        turn_context_pin._TURN.set("turn-A")
        w.coordinator.reserve("colibri", "m")
        turn_context_pin._TURN.set("turn-B")
        seen = w.coordinator.reserved_by_others("colibri")
        now[0] += 7 * 3600
        return seen, w.coordinator.reserved_by_others("colibri")
    assert asyncio.run(scenario()) == (1, 0)


# --------------------------------------------------------------------------- #
# 9: symmetric handover
# --------------------------------------------------------------------------- #

PAIRS = [(src, dst) for src in ("ollama", "llamacpp", *SERVERS) for dst in ("ollama", "llamacpp", *SERVERS)
         if src != dst and not (src in ("ollama", "llamacpp") and dst in ("ollama", "llamacpp"))]


@pytest.mark.parametrize("src, dst", PAIRS)
def test_9_a_symmetric_handover_leaves_only_the_new_engine_on_the_gpu(tmp_path, src, dst):
    llama = Llama(serving=src == "llamacpp")
    w = world(tmp_path, llama=llama)
    if src != "ollama":
        w.ollama.ps.clear()                                  # Ollama holds nothing unless it is the source
    if dst in SERVERS:
        option_for(w, {dst: TARGETS[dst]})

    async def scenario():
        if src in SERVERS:
            assert (await ensure(w.life, src)).ok
        pid = w.life.owned(src).pid if src in SERVERS else None
        chosen = await apply(w, dst if dst != "llamacpp" else None, "turn-A")
        return pid, chosen
    pid, chosen = asyncio.run(scenario())
    assert chosen.name == (TARGETS[dst] if dst in SERVERS else "qwen3.5:9b")
    holding = [engine for engine in SERVERS if engine in w.life.holding()]
    assert holding == ([dst] if dst in SERVERS else [])
    if src == "ollama":
        assert w.ollama.unloaded == ["qwen3.5:9b"]
    if src == "llamacpp":
        assert llama._server is None
    if src in SERVERS:
        assert w.coordinator.states.state(src) in (rs.STOPPED, rs.SUSPENDED)
        assert (src in w.life.released) if src == "strata" else signalled(w.host, pid) == [signal.SIGINT]


@pytest.mark.parametrize("dst", ["ollama", "llamacpp"])
@pytest.mark.parametrize("src", SERVERS)
def test_9_a_turn_leaving_a_busy_server_never_cuts_its_answer(tmp_path, src, dst):
    llama = Llama()
    w = world(tmp_path, llama=llama)
    option_for(w, {})

    async def scenario():
        assert (await ensure(w.life, src)).ok
        request = await Running(w.ollama.gpu, src).start()      # another user's answer, outside any turn
        chosen = await apply(w, dst if dst == "ollama" else None, "turn-A")
        request.done.set()
        await request.task
        return chosen
    chosen = asyncio.run(scenario())
    pid = w.life.owned(src).pid
    assert chosen is w.info and signalled(w.host, pid) == [] and src in w.life.holding()
    assert any("did not give the GPU back" in text and "answering 1 request" in text for text in texts(w))


# --------------------------------------------------------------------------- #
# 10: "not released" re-plans
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("src", SERVERS)
def test_10_the_busy_server_serving_the_model_takes_the_turn(tmp_path, src):
    w = world(tmp_path)
    option_for(w, {src: TARGETS[src]})

    async def scenario():
        assert (await ensure(w.life, src)).ok
        request = await Running(w.ollama.gpu, src).start()
        chosen = await apply(w, "ollama", "turn-A")
        request.done.set()
        await request.task
        return chosen
    chosen = asyncio.run(scenario())
    assert chosen.name == TARGETS[src] and w.ollama.unloaded == ["qwen3.5:9b"]      # only for the server's start
    assert len(w.host.started) == 1 and not w.host.signals
    assert any("no second copy" in text for text in texts(w))
    assert w.coordinator._turns["turn-A"][0] == src                  # the turn reserved the server it uses


def test_10_a_start_refused_re_plans_to_the_default_path(tmp_path):
    w = world(tmp_path)
    w.ollama.load("judge:7b", owner="other")
    option_for(w, {"colibri": TARGETS["colibri"]})
    chosen = asyncio.run(apply(w, "colibri"))
    assert chosen is w.info and not w.host.started and w.ollama.unloaded == []
    assert any("judge:7b" in text for text in texts(w))


# --------------------------------------------------------------------------- #
# 11: rollback to the previous plan
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("previous, failing", [(a, b) for a in SERVERS for b in SERVERS if a != b])
def test_11_a_server_failing_before_serving_gives_the_turn_back(tmp_path, previous, failing):
    w = world(tmp_path)
    option_for(w, {previous: TARGETS[previous], failing: TARGETS[failing]})

    async def scenario():
        first = await apply(w, previous, "turn-A")
        w.coordinator.turn_closed("turn-A")
        config = getattr(w.settings.remote_models, failing)
        config.model_path = str(tmp_path / "gone")             # the new engine cannot start
        second = await apply(w, failing, "turn-B")
        return first, second
    first, second = asyncio.run(scenario())
    assert first.name == TARGETS[previous] and second.name == TARGETS[previous]
    assert w.coordinator.states.state(failing) == rs.FAILED
    assert any(f"back to" in text and "served it last" in text for text in texts(w))


@pytest.mark.parametrize("failing", SERVERS)
def test_11_without_a_previous_server_the_default_path_as_before(tmp_path, failing):
    w = world(tmp_path)
    option_for(w, {failing: TARGETS[failing]})
    getattr(w.settings.remote_models, failing).model_path = str(tmp_path / "gone")
    chosen = asyncio.run(apply(w, failing))
    assert chosen is w.info and any("answering on the default path" in text for text in texts(w))


# --------------------------------------------------------------------------- #
# 12: the residency's unloads
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("case", ["foreign", "answering", "own-idle"])
def test_12_slow_mode_unloads_only_carlegids_idle_embedding_model(tmp_path, case):
    from engine.llm.residency import slow_mode

    w = world(tmp_path)
    w.ollama.load("bge-m3:latest", owner="other" if case == "foreign" else "carlegid")
    w.settings.performance = SimpleNamespace(embedding_device="auto")

    async def scenario():
        request = await Running(w.ollama.gpu, "ollama", "bge-m3:latest").start() if case == "answering" else None
        await slow_mode._free_embedding_vram(w.services, "qwen3.5:9b")
        if request is not None:
            request.done.set()
            await request.task
    asyncio.run(scenario())
    assert w.ollama.unloaded == (["bge-m3:latest"] if case == "own-idle" else [])


@pytest.mark.parametrize("case", ["foreign", "answering", "own-idle"])
def test_12_chat_first_reloads_only_carlegids_idle_split_model(tmp_path, case, monkeypatch):
    from engine.llm.residency import chat_priority

    w = world(tmp_path)
    w.ollama.load("qwen3.5:9b", owner="other" if case == "foreign" else "carlegid")
    w.ollama.ps["qwen3.5:9b"]["size_vram"] = 1 << 30                 # 1 of its 4 GB on the GPU: split
    monkeypatch.setattr(chat_priority, "enabled", lambda settings: True)

    async def probe():
        return SimpleNamespace(available=True, free_mb=7000, total_mb=8192)

    async def scenario():
        request = await Running(w.ollama.gpu, "ollama", "qwen3.5:9b").start() if case == "answering" else None
        await chat_priority.make_room(w.services, "qwen3.5:9b", gpu_probe=probe)
        if request is not None:
            request.done.set()
            await request.task
    asyncio.run(scenario())
    assert w.ollama.unloaded == (["qwen3.5:9b"] if case == "own-idle" else [])


# --------------------------------------------------------------------------- #
# 13: off = as before
# --------------------------------------------------------------------------- #

def test_13_off_nothing_of_the_coordinator_is_imported_or_attached():
    code = """
import asyncio, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
from tests.unit.llm.engines.test_engine_strata_lifecycle import make_strata
from engine.llm.engines import routing
from engine.llm.engines.registry import selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
tmp = Path(tempfile.mkdtemp())
life, host, probe, ollama, settings = make_strata(tmp)
settings.paths = SimpleNamespace(data_dir=tmp / "data")
ollama.gpu = GpuCoordinator()
info = SimpleNamespace(name="qwen3.5:9b", source="ollama", size_bytes=0, has_vision=False)
async def get(name):
    return info if name == info.name else None
services = SimpleNamespace(settings=settings, models=SimpleNamespace(get=get), ollama=ollama, llamacpp=None,
                           remote_models=None, memory_planner=None)
selector = selector_of(services)
async def emit(event):
    pass
assert asyncio.run(routing.apply(services, info, SimpleNamespace(user_id=None, restricted=False), emit)) is info
loaded = [name for name in ("engine.llm.engines.coordinator", "engine.llm.engines.handover",
                            "engine.llm.engines.runtime_states", "engine.llm.engines.process_identity")
          if name in sys.modules]
assert not loaded, loaded
assert selector.lifecycle.coordinator is None and ollama.gpu.runtime is None and selector._coordinator is None
print("ok")
"""
    found = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert found.stdout.strip().endswith("ok"), found.stderr[-2000:]


def test_13_switching_it_off_detaches_every_hook(tmp_path):
    w = world(tmp_path)
    assert w.life.coordinator is w.coordinator and w.ollama.gpu.runtime is w.coordinator
    w.settings.engines.runtime_coordinator = False
    assert asyncio.run(apply(w)) is w.info
    assert w.life.coordinator is None and w.ollama.gpu.runtime is None and w.selector._coordinator is None


def test_13_the_setting_is_declared_off():
    from pathlib import Path

    import yaml

    from engine.core.settings.models import EnginesSettings

    assert EnginesSettings().runtime_coordinator is False
    config = yaml.safe_load(Path("config/settings.yaml").read_text(encoding="utf-8"))
    assert config["engines"]["runtime_coordinator"] is False
