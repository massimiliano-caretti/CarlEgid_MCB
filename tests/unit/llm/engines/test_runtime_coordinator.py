"""
RT-2: one runtime coordinator for every engine (engine/llm/engines/coordinator.py, runtime_states.py,
process_identity.py), on the real lifecycle with the fakes of test_engine_lifecycle.py / test_engine_strata_lifecycle.py
and the real GpuCoordinator: no process, no GPU, no model, no network. Each guarantee is parametrised over the
runtimes it applies to.

  1  one state machine and declared capabilities for every runtime (chat engines and secondary workers)
  2  every request taken through shared_use is counted per runtime and model while it runs; off: shared() exactly
  3  nothing is released under a running answer: a busy runtime is drained first (never signalled), or "not released"
  4  a release counts once the runtime AND the measured free VRAM (>= the next model's need) confirm it
  5  the secondary GPU workers (helpers, reranker, background jobs) are under the same protocol
  6  a Strata serving another model is drained and unloaded before it is stopped (RT-1's leftover)
  7  process identity (PID + start time + port + exe) checked before a start and before a signal
"""

from __future__ import annotations

import asyncio
import signal
from types import SimpleNamespace

import pytest

from engine.llm.engines import SERVERS
from engine.llm.engines import runtime_states as rs
from engine.llm.engines.coordinator import Need, RuntimeCoordinator, need_of, path_mb
from engine.llm.residency.gpu_coordinator import GpuCoordinator, shared_use
from tests.unit.llm.engines.test_engine_lifecycle import FakeLlama, owned_file
from tests.unit.llm.engines.test_engine_strata_lifecycle import make_strata, signalled
from tests.unit.llm.engines.test_runtime_faults import MODELS

ENGINES = ("ollama", "llamacpp", *SERVERS)


class Running:
    """A model request held open on `runtime` (the real shared_use) until end() or the fake clock reaches `until`."""

    def __init__(self, gpu, runtime: str, model: str = ""):
        self.gpu, self.runtime, self.model = gpu, runtime, model
        self.done, self.entered = asyncio.Event(), asyncio.Event()

    async def run(self):
        async with shared_use(self.gpu, self.runtime, self.model):
            self.entered.set()
            await self.done.wait()

    async def start(self):
        self.task = asyncio.create_task(self.run())
        await self.entered.wait()
        return self


def coordinated(tmp_path, *, gpu_used_mb: int = 0, llama=None):
    """(life, host, probe, ollama, settings, coordinator): the RT-1 fakes with the coordinator attached."""
    life, host, probe, ollama, settings = make_strata(tmp_path)
    settings.engines.runtime_coordinator = True
    ollama.gpu = GpuCoordinator()
    life._llamacpp = lambda: llama

    async def gpu():                                     # an 8 GB card: Ollama's /api/ps plus another program's use
        used = (sum(int(entry.get("size_vram") or 0) for entry in ollama.ps.values()) >> 20) + gpu_used_mb
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - used)
    life._gpu = gpu
    services = SimpleNamespace(settings=settings, ollama=ollama, memory_planner=SimpleNamespace(runtime_turns=None))
    coordinator = RuntimeCoordinator(life, services).attach()
    return life, host, probe, ollama, settings, coordinator


def ensure(life, engine):
    return life.ensure(engine, MODELS[engine])


def ending(life, running: Running, at_s: float):
    """life's fake sleep ends `running` once the clock passes at_s seconds from now."""
    clock, began = life._clock, life._clock()
    sleep = life._sleep

    async def sleeping(seconds):
        await sleep(seconds)
        if clock() - began >= at_s:
            running.done.set()
        for _ in range(3):
            await asyncio.sleep(0)
    life._sleep = sleeping


# --------------------------------------------------------------------------- #
# 1: states and capabilities
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("runtime", [*ENGINES, rs.EMBEDDING, rs.RERANK, rs.HELPERS, rs.BACKGROUND])
def test_1_every_runtime_declares_its_capabilities(runtime):
    caps = rs.capabilities(runtime)
    assert runtime in rs.CAPABILITIES and set(caps.to_dict()) == {"suspend", "resume", "unload", "stop", "offload"}
    assert caps.stop == (runtime in ("llamacpp", *SERVERS, rs.RERANK, rs.HELPERS))        # Ollama is never stopped
    assert caps.unload == (runtime in ("ollama", "strata", rs.EMBEDDING))
    assert caps.offload == (runtime != "vllm")


def test_1_the_state_machine_moves_only_along_its_table():
    machine = rs.StateMachine(clock=lambda: 1.0)
    assert machine.state("colibri") == rs.UNKNOWN and set(rs.STATES) == set(rs.ALLOWED)
    for step in (rs.STARTING, rs.LOADING, rs.READY, rs.BUSY, rs.DRAINING, rs.UNLOADING, rs.SUSPENDED, rs.LOADING):
        assert machine.move("strata", step)
    assert machine.move("strata", rs.READY) and machine.move("strata", rs.BUSY)
    assert not machine.move("strata", rs.STOPPED) and machine.state("strata") == rs.BUSY     # busy: drained first
    assert not machine.move("strata", rs.SUSPENDED) and machine.refused[-1] == ("strata", rs.BUSY, rs.SUSPENDED)
    machine.observe("strata", rs.STOPPED, "its process is gone")                  # a fact wins over the table
    assert machine.state("strata") == rs.STOPPED
    assert [entry["to"] for entry in machine.snapshot()["strata"]["history"]][-1] == rs.STOPPED


# --------------------------------------------------------------------------- #
# 2: requests counted per runtime and model
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("runtime", ["ollama", *SERVERS, rs.RERANK, rs.HELPERS, "steering"])
def test_2_a_request_is_counted_while_it_runs(tmp_path, runtime):
    *_, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        first = await Running(ollama.gpu, runtime, "m:4b").start()
        second = await Running(ollama.gpu, runtime, "other").start()
        seen = (coordinator.active(runtime), coordinator.active(runtime, "m:4b"), coordinator.states.state(runtime))
        first.done.set()
        await first.task
        after_one = coordinator.active(runtime)
        second.done.set()
        await second.task
        return seen, after_one, coordinator.active(runtime), coordinator.states.state(runtime)
    seen, after_one, after, state = asyncio.run(scenario())
    assert seen == (2, 1, rs.BUSY) and after_one == 1 and after == 0 and state == rs.READY


def test_2_off_shared_use_is_shared_exactly():
    gpu = GpuCoordinator()
    assert gpu.runtime is None

    async def scenario():
        async with shared_use(gpu, "ollama", "m"):
            return gpu.requests_in_progress
    assert asyncio.run(scenario()) == 1

    class Stand:                                         # a test's stand-in GPU (no runtime of its own): shared() only
        def shared(self):
            return GpuCoordinator().shared()
    assert shared_use(Stand(), "ollama") is not None


def test_2_a_stand_in_that_answers_every_attribute_is_not_a_coordinator():
    from unittest.mock import MagicMock

    gpu = MagicMock()
    shared_use(gpu, "ollama")
    gpu.shared.assert_called_once_with()


def test_2_a_request_queued_behind_a_generation_is_not_counted_yet(tmp_path):
    *_, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        async with ollama.gpu.exclusive():
            request = Running(ollama.gpu, "colibri")
            task = asyncio.create_task(request.run())
            await asyncio.sleep(0)
            queued = coordinator.active("colibri")
        await request.entered.wait()
        counted = coordinator.active("colibri")
        request.done.set()
        await task
        return queued, counted
    assert asyncio.run(scenario()) == (0, 1)


# --------------------------------------------------------------------------- #
# 3: drained, never cut
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("target", SERVERS)
@pytest.mark.parametrize("holder", SERVERS)
def test_3_a_server_answering_a_request_is_drained_before_its_release(tmp_path, holder, target):
    if holder == target:
        pytest.skip("the same engine")
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        assert (await ensure(life, holder)).ok
        pid = life.owned(holder).pid
        request = await Running(ollama.gpu, holder).start()
        ending(life, request, 3.0)                       # it ends after 3 s, within engines.stop_timeout_s (5)
        outcome = await ensure(life, target)
        return pid, outcome, request
    pid, outcome, request = asyncio.run(scenario())
    assert outcome.ok and outcome.started and request.done.is_set()
    assert coordinator.states.state(holder) in (rs.STOPPED, rs.SUSPENDED)
    assert holder not in owned_file(tmp_path) or holder in life.released        # Strata unloads, the others stop
    if holder != "strata":
        assert signalled(host, pid)[:1] == [signal.SIGINT]


@pytest.mark.parametrize("target", SERVERS)
@pytest.mark.parametrize("holder", SERVERS)
def test_3_a_request_that_does_not_end_is_never_cut_nothing_starts(tmp_path, holder, target):
    if holder == target:
        pytest.skip("the same engine")
    life, host, probe, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        assert (await ensure(life, holder)).ok
        request = await Running(ollama.gpu, holder).start()
        outcome = await ensure(life, target)
        request.done.set()
        await request.task
        return outcome
    outcome = asyncio.run(scenario())
    pid_before = owned_file(tmp_path)[holder]["pid"]
    assert not outcome.ok and "answering 1 request" in outcome.reason and "not started" in outcome.reason
    assert signalled(host, pid_before) == [] and len(host.started) == 1 and probe.__dict__.get("unloads", []) == []
    assert coordinator.last is not None and coordinator.last.held == [holder] and not coordinator.last.released
    assert coordinator.states.state(holder) == rs.READY                          # back from DRAINING / BUSY


@pytest.mark.parametrize("target", SERVERS)
def test_3_an_ollama_model_answering_is_not_unloaded_under_it(tmp_path, target):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        request = await Running(ollama.gpu, "ollama", "qwen3.5:9b:latest").start()
        outcome = await ensure(life, target)
        request.done.set()
        await request.task
        return outcome
    outcome = asyncio.run(scenario())
    assert not outcome.ok and "answering 1 request" in outcome.reason and ollama.unloaded == [] and not host.started


def test_3_a_busy_llama_server_is_not_released(tmp_path):
    llama = FakeLlama()
    llama._active = 1
    life, host, _, ollama, _, _ = coordinated(tmp_path, llama=llama)
    outcome = asyncio.run(ensure(life, "colibri"))
    assert not outcome.ok and "llama.cpp is answering" in outcome.reason
    assert llama.yields == [] and ollama.unloaded == [] and not host.started               # nothing moved at all


# --------------------------------------------------------------------------- #
# 4: confirmed by the runtime AND the free VRAM >= the next model's need
# --------------------------------------------------------------------------- #

def test_4_vllm_needs_its_share_of_the_card_free_or_it_is_not_started(tmp_path):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path, gpu_used_mb=1500)   # another program's 1.5 GB
    outcome = asyncio.run(ensure(life, "vllm"))
    assert not outcome.ok and not host.started and ollama.unloaded == ["qwen3.5:9b"]
    assert "6692 MB free, 6963 MB needed" in outcome.reason                # 0.85 x 8192: its start command's share
    assert coordinator.last.need_mb == 6963 and coordinator.last.held == ["ollama"]


def test_4_vllm_starts_once_its_share_is_free(tmp_path):
    life, host, *_ = coordinated(tmp_path, gpu_used_mb=600)
    assert asyncio.run(ensure(life, "vllm")).ok and len(host.started) == 1


@pytest.mark.parametrize("engine", ["colibri", "strata"])
def test_4_an_engine_that_offloads_needs_at_most_what_carlegid_can_free(tmp_path, engine):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path, gpu_used_mb=3000)
    big = tmp_path / "big.gguf"
    big.write_bytes(b"\0" * 1024)

    async def scenario():                                # weights of 20 GB: more than the card, it offloads
        coordinator_make = coordinator.make_room

        async def bigger(target, need=None, drain_s=None):
            return await coordinator_make(target, Need(weights_mb=20480), drain_s)
        coordinator.make_room = bigger
        return await ensure(life, engine)
    outcome = asyncio.run(scenario())
    assert outcome.ok and len(host.started) == 1 and ollama.unloaded == ["qwen3.5:9b"]


@pytest.mark.parametrize("engine", SERVERS)
def test_4_the_vram_must_come_back_and_settle(tmp_path, engine):
    life, host, _, ollama, _, _ = coordinated(tmp_path)
    reads = []

    async def runner_exiting():                          # /api/ps is clean, the 4 GB come back only slowly
        reads.append(1)
        held = 4096 if len(reads) < 6 else 0
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - held)
    life._gpu = runner_exiting
    outcome = asyncio.run(ensure(life, engine))
    assert outcome.ok and len(host.started) == 1 and len(reads) >= 7               # read again until it settled


@pytest.mark.parametrize("engine", SERVERS)
def test_4_an_acknowledged_unload_that_keeps_the_model_starts_nothing(tmp_path, engine):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)

    async def acknowledged(model):
        ollama.unloaded.append(model)
    ollama.unload_model = acknowledged
    outcome = asyncio.run(ensure(life, engine))
    assert not outcome.ok and "Ollama still holds qwen3.5:9b" in outcome.reason and not host.started
    assert coordinator.states.state("ollama") == rs.UNLOADING


def test_4_another_programs_model_is_never_unloaded(tmp_path):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)
    ollama.load("judge:7b", owner="other")
    outcome = asyncio.run(ensure(life, "colibri"))
    assert not outcome.ok and "judge:7b" in outcome.reason and ollama.unloaded == [] and not host.started
    assert coordinator.last.held == ["ollama"]


def test_4_the_need_of_each_engine(tmp_path):
    folder = tmp_path / "Inkling.colibri"
    folder.mkdir()
    (folder / "a.bin").write_bytes(b"\0" * (3 << 20))
    (folder / "b.bin").write_bytes(b"\0" * (2 << 20))
    assert path_mb(str(folder)) == 5 and path_mb(str(tmp_path / "missing")) == 0
    assert need_of("colibri", [], {"model_path": str(folder)}).mb(8192) == 5
    assert need_of("vllm", ["vllm", "serve", "--gpu-memory-utilization", "0.5"], {}).mb(8000) == 4000
    assert need_of("vllm", ["--gpu-memory-utilization=0.25"], {}).mb(8000) == 2000
    assert need_of("vllm", [], {}).mb(10000) == 9000


# --------------------------------------------------------------------------- #
# 5: the secondary GPU workers under the same coordinator
# --------------------------------------------------------------------------- #

class _Helpers:
    """engine.llm.residency.helper_gpu's surface: holding(), release_idle()."""

    def __init__(self, busy=False):
        self.names, self.busy, self.released = ["Parakeet"], busy, []

    def holding(self):
        return list(self.names)

    async def release_idle(self, min_idle_s):
        if not self.busy:
            self.released, self.names = list(self.names), []
        return self.released


@pytest.mark.parametrize("busy", [False, True])
def test_5_the_helper_workers_give_the_gpu_back_or_hold_the_start(tmp_path, monkeypatch, busy):
    import sys

    helpers = _Helpers(busy)
    monkeypatch.setitem(sys.modules, "engine.llm.residency.helper_gpu", helpers)
    life, host, *_ = coordinated(tmp_path)
    outcome = asyncio.run(ensure(life, "colibri"))
    assert outcome.ok is (not busy) and len(host.started) == int(not busy)
    if busy:
        assert "Parakeet answering a request" in outcome.reason


class Reranker:                                          # its module names it (coordinator.HOOKS)
    __module__ = "engine.knowledge.reranker_server"

    def __init__(self):
        self.stopped = 0

    async def stop(self):
        self.stopped += 1


def test_5_the_rerankers_server_is_drained_then_stopped(tmp_path):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)
    reranker = Reranker()
    ollama.gpu.add_release_hook(reranker.stop)

    async def scenario():
        request = await Running(ollama.gpu, rs.RERANK).start()
        ending(life, request, 2.0)
        return await ensure(life, "colibri"), request
    outcome, request = asyncio.run(scenario())
    assert outcome.ok and reranker.stopped == 1 and request.done.is_set()
    assert coordinator.states.state(rs.RERANK) == rs.STOPPED


def test_5_a_background_job_pauses_the_calibrations_own_lease_never(tmp_path):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path)

    async def scenario():
        async with ollama.gpu.preemptible("fine-tuning", 5) as job, ollama.gpu.preemptible("engine calibration", 5) \
                as calibration:
            job.holding(True)
            calibration.holding(True)

            async def pauses():
                while not job.requested:
                    await asyncio.sleep(0)
                job.holding(False)
            pausing = asyncio.create_task(pauses())
            outcome = await ensure(life, "colibri")
            await pausing
            return outcome, job.requested, calibration.requested
    outcome, job_asked, calibration_asked = asyncio.run(scenario())
    assert outcome.ok and job_asked and not calibration_asked
    assert coordinator.states.state(rs.BACKGROUND) == rs.SUSPENDED


# --------------------------------------------------------------------------- #
# 6: a Strata serving another model is drained and unloaded before its stop
# --------------------------------------------------------------------------- #

def _serving_one(probe):
    host = probe.host

    async def served(url, key=""):                       # the running Strata lists only the run config it serves
        alive = [pid for pid, proc in host.procs.items() if proc["alive"] and f":{proc['port']}/" in url]
        argv = host.started[alive[-1] - 4001][0] if alive else []
        return ["other-q4" if any("strata-other" in part for part in argv) else MODELS["strata"]]
    probe.served = served


def test_6_a_strata_serving_another_model_unloads_before_it_is_stopped(tmp_path):
    life, host, probe, ollama, _, _ = coordinated(tmp_path)
    _serving_one(probe)
    assert asyncio.run(ensure(life, "strata")).ok
    pid = life.owned("strata").pid
    outcome = asyncio.run(life.ensure("strata", "other-q4"))
    assert outcome.ok and outcome.started and probe.unloads and signalled(host, pid) == [signal.SIGINT]


def test_6_a_strata_answering_is_not_stopped_for_another_model(tmp_path):
    life, host, probe, ollama, _, _ = coordinated(tmp_path)
    _serving_one(probe)

    async def scenario():
        assert (await ensure(life, "strata")).ok
        request = await Running(ollama.gpu, "strata").start()
        outcome = await life.ensure("strata", "other-q4")
        request.done.set()
        await request.task
        return outcome
    outcome = asyncio.run(scenario())
    pid = owned_file(tmp_path)["strata"]["pid"]
    assert not outcome.ok and "answering 1 request" in outcome.reason
    assert signalled(host, pid) == [] and probe.unloads == [] and len(host.started) == 1


# --------------------------------------------------------------------------- #
# 7: process identity
# --------------------------------------------------------------------------- #

class Identity:
    """process_identity's reader on the fake host: each process's program, the listeners per port."""

    def __init__(self, host):
        self.host, self.exes, self.extra = host, {}, {}      # extra: port -> [pid | None] of other programs

    def exe(self, pid):
        proc = self.host.procs.get(pid)
        return self.exes.get(pid, "/opt/server/bin/python3.12") if proc and proc["alive"] else None

    def family(self, pid):
        return {pid}

    def listeners(self, port):
        own = [pid for pid, proc in self.host.procs.items() if proc["alive"] and str(proc["port"]) == str(port)]
        return own + list(self.extra.get(int(port), []))


@pytest.mark.parametrize("engine", SERVERS)
def test_7_the_program_is_recorded_once_the_server_answers(tmp_path, engine):
    life, host, *_ = coordinated(tmp_path)
    life.identity = Identity(host)
    assert asyncio.run(ensure(life, engine)).ok
    assert owned_file(tmp_path)[engine]["exe"] == "/opt/server/bin/python3.12"


@pytest.mark.parametrize("other", [5555, None])
@pytest.mark.parametrize("engine", SERVERS)
def test_7_a_port_taken_by_another_program_starts_nothing(tmp_path, engine, other):
    life, host, *_ = coordinated(tmp_path)
    life.identity = identity = Identity(host)
    port = int(life.url(engine).rsplit(":", 1)[1].split("/")[0])
    identity.extra[port] = [other]
    outcome = asyncio.run(ensure(life, engine))
    assert not outcome.ok and f"port {port} is already taken" in outcome.reason and not host.started
    assert ("pid 5555" if other else "another user's program") in outcome.reason


@pytest.mark.parametrize("engine", SERVERS)
def test_7_a_process_that_is_no_longer_ours_is_never_signalled(tmp_path, engine):
    life, host, *_ = coordinated(tmp_path)
    life.identity = identity = Identity(host)
    assert asyncio.run(ensure(life, engine)).ok
    pid = life.owned(engine).pid
    identity.exes[pid] = "/usr/bin/someone-else"
    host.procs[pid]["port"] = "1"                        # and it does not listen where ours did
    outcome = asyncio.run(life.stop(engine))
    assert not outcome.ok and "not the recorded" in outcome.reason and signalled(host, pid) == []
    assert engine not in owned_file(tmp_path)


@pytest.mark.parametrize("engine", SERVERS)
def test_7_an_exec_after_the_record_never_drops_our_own_server(tmp_path, engine):
    life, host, *_ = coordinated(tmp_path)
    life.identity = identity = Identity(host)
    assert asyncio.run(ensure(life, engine)).ok
    pid = life.owned(engine).pid
    identity.exes[pid] = "/opt/server/bin/vllm-worker"   # another program now, still answering on its port: ours
    assert asyncio.run(life.stop(engine)).ok and signalled(host, pid) == [signal.SIGINT]


def test_7_without_a_reader_nothing_is_decided(tmp_path):
    life, host, *_ = coordinated(tmp_path)
    assert life.identity is None and asyncio.run(ensure(life, "colibri")).ok
    assert "exe" not in owned_file(tmp_path)["colibri"]


@pytest.mark.parametrize("engine", SERVERS)
def test_1_the_snapshot_lists_states_requests_and_the_last_release(tmp_path, engine):
    life, host, _, ollama, _, coordinator = coordinated(tmp_path, llama=FakeLlama())

    async def scenario():
        assert (await ensure(life, engine)).ok
        request = await Running(ollama.gpu, engine).start()
        found = coordinator.snapshot()
        request.done.set()
        await request.task
        return found
    found = asyncio.run(scenario())
    assert found["runtimes"][engine]["state"] == rs.BUSY and found["requests"] == {engine: 1}
    assert found["runtimes"]["llamacpp"]["state"] == rs.STOPPED                  # it left the GPU for the start
    assert found["last_release"]["ok"] and set(found["last_release"]["released"]) == {"llamacpp", "ollama"}
    assert found["runtimes"][engine]["capabilities"] == rs.capabilities(engine).to_dict()
    asyncio.run(life.stop(engine))
    assert coordinator.snapshot()["runtimes"][engine]["state"] == rs.STOPPED
