"""
RT-8, engines.native_suspend (engine/llm/engines/native_suspend.py, suspend_adapters.py, suspend_costs.py; OFF by
default, with engines.runtime_coordinator on), on the real lifecycle and coordinator with the fakes of
test_engine_lifecycle.py / test_runtime_coordinator.py and fake admin endpoints: no process, no GPU, no model, no
network.

  1  off: the start commands, the spawn and every release exactly as before; the switch is wired only when on
  2  a capability table per engine, declared by its adapter
  3  the choice: suspend / unload / stop by measured cost (action now + its way back), unknown = as before
  4  never with a request running: drained first, else nothing is done
  5  a suspend counts only once the process's own GPU memory is measured down; too little for the next model = stopped
  6  every action and wake timed and recorded (vLLM's /wake_up, Strata's reload, llama-server's wake)
  7  vLLM's admin calls only to a loopback address, refused before any connection otherwise
  8  Strata's POST /unload generalised (timed, chosen against a stop), and RT-10's measure
  9  llama-server: --sleep-idle-seconds only with the switch, left asleep at its idle limit or in a handover only when
     measured cheaper, its VRAM then counted as free
"""

from __future__ import annotations

import asyncio
import json
import signal
from types import SimpleNamespace

import httpx
import pytest

from engine.core.settings.models import EnginesSettings
from engine.llm.engines import native_suspend as ns
from engine.llm.engines import runtime_states as rs
from engine.llm.engines import suspend_adapters as sa
from engine.llm.engines.coordinator import Need, RuntimeCoordinator
from engine.llm.engines.suspend_costs import FILE, KEPT, Costs, costs_in
from tests.unit.llm.engines.test_engine_strata_lifecycle import PACK, URL as STRATA_URL, signalled
from tests.unit.llm.engines.test_runtime_coordinator import Running, coordinated
from tests.unit.llm.engines.test_runtime_faults import MODELS

VLLM_URL = "http://127.0.0.1:8787/v1"
QWEN = MODELS["vllm"]


class FakeHttp(sa.Http):
    """vLLM's /sleep, /wake_up, /is_sleeping and llama-server's /props, /completion, behind the real loopback guard;
    `clock` (the lifecycle's) advances by `wake_s` at a wake."""

    def __init__(self, clock=None, wake_s: float = 3.0):
        self.calls, self.sleeping, self.clock, self.wake_s = [], {}, clock, wake_s
        self.wake_ok, self.sleep_status = True, "sleeping"

    async def call(self, method, url, path, *, key="", params=None, json=None, timeout_s=30.0):
        problem = sa.refused(url)
        if problem:
            return 0, problem
        root = sa.root_of(url)
        self.calls.append((method, root, path, params))
        if path == "/sleep":
            self.sleeping[root] = self.sleep_status == "sleeping"
            return 200, {"status": self.sleep_status, "level": 1}
        if path == "/wake_up":
            if not self.wake_ok:
                return 500, None
            if self.clock is not None:
                self.clock.now += self.wake_s
            self.sleeping[root] = False
            return 200, {"status": "awake", "tags": None}
        if path in ("/is_sleeping", "/props"):
            return 200, {"is_sleeping": self.sleeping.get(root, False)}
        if path == "/completion":
            return 200, "ok"
        return 404, None


def native_setup(tmp_path, *, memory: int = 64000, cold=None, llama=None, residual: int = 300):
    """(life, host, probe, ollama, coordinator, suspender, http, envs): the coordinated fakes with RT-8 on; the GPU's
    free memory and each process's own follow vLLM's sleep."""
    life, host, probe, ollama, settings, coordinator = coordinated(tmp_path, llama=llama)
    settings.engines.native_suspend = True
    http = FakeHttp(life._clock)
    colds = dict(cold or {})

    def held(pid) -> int:
        proc = host.procs.get(pid)
        if not proc or not proc["alive"]:
            return 0
        asleep = http.sleeping.get(f"http://127.0.0.1:{proc['port']}")
        return residual if asleep else 6000

    async def vram():
        return {pid: held(pid) for pid in host.procs}

    async def gpu():
        used = (sum(int(entry.get("size_vram") or 0) for entry in ollama.ps.values()) >> 20) + \
            sum(held(pid) for pid in host.procs)
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - used)
    life._gpu = gpu
    suspender = ns.NativeSuspend(life, coordinator, costs=Costs(life.folder, cold=lambda e, m: colds.get((e, m))),
                                 http=http, vram=vram, memory=lambda: memory)
    coordinator.suspend = life.suspender = suspender
    envs = []
    spawn = host.spawn

    def spawning(argv, cwd, log, env=None):
        envs.append(env)
        return spawn(argv, cwd, log)
    host.spawn = spawning
    return life, host, probe, ollama, coordinator, suspender, http, envs


def seed(costs: Costs, engine: str, model: str, **kinds) -> None:
    for kind, value in kinds.items():
        for _ in range(3):
            costs.record(engine, model, kind, value)


def vllm_suspend_wins(suspender, cold_s: float = 60.0):
    seed(suspender.costs, "vllm", QWEN, suspend_s=1.0, wake_suspend_s=4.0, stop_s=2.0)
    suspender.costs._cold = lambda e, m: cold_s if (e, m) == ("vllm", QWEN) else None


# --------------------------------------------------------------------------- #
# 1: off = as before; wiring
# --------------------------------------------------------------------------- #

def test_1_off_by_default_and_wired_only_with_the_coordinator():
    engines = EnginesSettings()
    assert engines.native_suspend is False and not engines.memory_reuse
    assert not EnginesSettings(native_suspend=True).memory_reuse                 # without the coordinator: nothing
    assert EnginesSettings(native_suspend=True, runtime_coordinator=True).memory_reuse


def test_1_off_the_coordinator_has_no_suspender_and_vllm_starts_and_stops_as_before(tmp_path):
    life, host, probe, ollama, settings, coordinator = coordinated(tmp_path)
    assert coordinator.suspend is None and life.suspender is None and "native_suspend" not in coordinator.snapshot()
    argv = life.plan("vllm", QWEN)[0]
    assert "--enable-sleep-mode" not in argv
    assert asyncio.run(life.ensure("vllm", QWEN)).ok                 # FakeHost.spawn(argv, cwd, log): no env passed
    assert host.started[-1][0] == argv
    pid = life.owned("vllm").pid
    assert asyncio.run(life.release("vllm")).ok and signalled(host, pid) == [signal.SIGINT]


def test_1_on_vllm_starts_with_its_sleep_mode_and_the_dev_api_only_in_its_environment(tmp_path):
    life, host, *_, envs = native_setup(tmp_path)
    suspender, life.suspender = life.suspender, None
    off = {engine: life.plan(engine)[0] for engine in ("vllm", "colibri", "strata")}
    life.suspender = suspender
    assert life.plan("vllm")[0] == off["vllm"] + ["--enable-sleep-mode"]
    assert life.plan("colibri")[0] == off["colibri"] and life.plan("strata")[0] == off["strata"]
    assert asyncio.run(life.ensure("vllm", QWEN)).ok and envs == [{"VLLM_SERVER_DEV_MODE": "1"}]
    assert host.started[-1][0][-1] == "--enable-sleep-mode"
    assert suspender.spawn_env("colibri") == {} and suspender.spawn_env("strata") == {}


def test_1_the_coordinator_attaches_and_detaches_it_with_the_switch(tmp_path):
    life, host, probe, ollama, settings, coordinator = coordinated(tmp_path)
    coordinator.detach()
    settings.engines.native_suspend = True
    services = SimpleNamespace(settings=settings, ollama=ollama, memory_planner=SimpleNamespace(runtime_turns=None))
    attached = RuntimeCoordinator(life, services).attach()
    assert isinstance(attached.suspend, ns.NativeSuspend) and life.suspender is attached.suspend
    assert attached.snapshot()["native_suspend"]["table"]["vllm"]["resume"] == "explicit"
    attached.detach()
    assert attached.suspend is None and life.suspender is None


def test_1_memory_reuse_wires_the_llama_cpp_side_only_with_both_switches(tmp_path):
    from engine.llm.engines import memory_reuse

    for native, coordinator, wired in ((False, True, False), (True, False, False), (True, True, True)):
        backend = SimpleNamespace(native_sleep=None)
        engines = EnginesSettings(native_suspend=native, runtime_coordinator=coordinator)
        services = SimpleNamespace(settings=SimpleNamespace(engines=engines, paths=SimpleNamespace(data_dir=tmp_path)),
                                   llamacpp=backend, ollama=SimpleNamespace())
        memory_reuse.attach(services)
        assert isinstance(backend.native_sleep, ns.LlamaSleep) == wired


# --------------------------------------------------------------------------- #
# 2: the capability table
# --------------------------------------------------------------------------- #

def test_2_each_engine_declares_its_native_actions():
    found = sa.table()
    assert set(found) == {"llamacpp", "vllm", "strata", "colibri", "ollama"}
    assert sa.native("vllm").actions() == ("suspend", "stop") and found["vllm"]["resume"] == "explicit"
    assert sa.native("llamacpp").actions() == ("suspend", "stop") and found["llamacpp"]["self_timed"]
    assert sa.native("strata").actions() == ("unload", "stop") and found["strata"]["today"] == "unload"
    assert sa.native("colibri").actions() == ("stop",) and found["ollama"] == {
        "suspend": False, "unload": True, "stop": False, "resume": "auto", "today": "unload", "self_timed": False}
    assert {engine: sa.native(engine).today for engine in found} == {
        "llamacpp": "stop", "vllm": "stop", "strata": "unload", "colibri": "stop", "ollama": "unload"}
    assert sa.native("unknown").actions() == ("stop",)


def test_2_the_adapters_add_only_what_their_engine_needs():
    assert sa.Vllm().start_args(["vllm", "serve", "m"]) == ["vllm", "serve", "m", "--enable-sleep-mode"]
    assert sa.Vllm().start_args(["vllm", "--enable-sleep-mode"]) == ["vllm", "--enable-sleep-mode"]
    assert sa.Strata().start_args(["strata"]) == ["strata"] and sa.Strata().start_env() == {}
    flags = {"--sleep-idle-seconds", "--jinja"}
    assert sa.LlamaServer.sleep_args(flags, 600) == ["--sleep-idle-seconds", "600"]
    assert sa.LlamaServer.sleep_args({"--jinja"}, 600) == [] and sa.LlamaServer.sleep_args(flags, 0) == []


# --------------------------------------------------------------------------- #
# 3: the choice by measured cost
# --------------------------------------------------------------------------- #

@pytest.fixture()
def chooser(tmp_path):
    colds = {}
    costs = Costs(tmp_path, cold=lambda e, m: colds.get((e, m)))
    return ns.Chooser(costs, memory=lambda: 64000), costs, colds


@pytest.mark.parametrize("engine", ["vllm", "strata", "colibri", "llamacpp"])
def test_3_unknown_costs_keep_what_was_done_before(chooser, engine):
    choose, *_ = chooser
    found = choose.choose(engine, "m", asleep=True)
    assert found.action == sa.native(engine).today and "not known yet" in found.reason
    assert all(value is None for value in found.totals.values())


def test_3_vllm_suspends_only_when_clearly_cheaper_than_a_stop_and_a_cold_start(chooser):
    choose, costs, colds = chooser
    seed(costs, "vllm", "m", suspend_s=1.0, wake_suspend_s=4.0, stop_s=2.0)
    assert choose.choose("vllm", "m").action == "stop"                         # the cold start never measured
    colds[("vllm", "m")] = 60.0
    found = choose.choose("vllm", "m", weights_mb=8000)
    assert found.action == "suspend" and found.totals == {"suspend": 5.0, "stop": 62.0}
    assert "suspend: 5.0 s" in found.reason and "stop 62.0 s" in found.reason
    colds[("vllm", "m")] = 3.2                                                 # 5.0 vs 5.2: not 10% and 0.5 s
    assert choose.choose("vllm", "m").action == "stop"
    colds[("vllm", "m")] = 60.0
    choose._memory = lambda: 9000                                              # its 8 GB of weights + 4 GB reserve
    found = choose.choose("vllm", "m", weights_mb=8000)
    assert found.action == "stop" and "not enough free RAM" in found.excluded["suspend"]
    choose._memory = lambda: None
    assert choose.choose("vllm", "m").action == "stop"                        # RAM not known: never assumed


def test_3_a_suspend_that_once_left_too_little_is_not_chosen_for_as_much(chooser):
    choose, costs, colds = chooser
    seed(costs, "vllm", "m", suspend_s=1.0, wake_suspend_s=4.0, stop_s=2.0)
    colds[("vllm", "m")] = 60.0
    costs.record("vllm", "m", "short_mb", 7900)
    assert choose.choose("vllm", "m", need_mb=5000).action == "suspend"
    found = choose.choose("vllm", "m", need_mb=7900)
    assert found.action == "stop" and "7900 MB before" in found.excluded["suspend"]


def test_3_strata_unloads_unless_a_stop_is_measured_cheaper(chooser):
    choose, costs, colds = chooser
    seed(costs, "strata", "m", stop_s=1.0)
    colds[("strata", "m")] = 3.0
    assert choose.choose("strata", "m").action == "unload"                    # its own cost not known: as before
    seed(costs, "strata", "m", unload_s=0.5, wake_unload_s=20.0)
    assert choose.choose("strata", "m").action == "stop"
    seed(costs, "strata", "m", wake_unload_s=1.0)
    seed(costs, "strata", "m", wake_unload_s=1.0)
    assert choose.choose("strata", "m").action == "unload"


def test_3_llama_server_suspends_only_by_its_own_timer_and_a_request_keeps_today(chooser):
    choose, costs, colds = chooser
    seed(costs, "llamacpp", "m", wake_suspend_s=2.0, stop_s=0.5)
    colds[("llamacpp", "m")] = 12.0
    awake = choose.choose("llamacpp", "m")
    assert awake.action == "stop" and "idle timer" in awake.excluded["suspend"]
    assert choose.choose("llamacpp", "m", asleep=True).totals["suspend"] == 2.0         # asleep: nothing to do now
    assert choose.choose("llamacpp", "m", asleep=True).action == "suspend"
    assert choose.choose("llamacpp", "m", asleep=True, busy=1).action == "stop"
    assert len(choose.decisions) == 4 and choose.decisions[-1]["action"] == "stop"


# --------------------------------------------------------------------------- #
# 4: never with a request running
# --------------------------------------------------------------------------- #

def test_4_a_request_running_on_vllm_is_never_put_to_sleep_or_cut(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_suspend_wins(suspender)

    async def scenario():
        assert (await life.ensure("vllm", QWEN)).ok
        request = await Running(ollama.gpu, "vllm").start()
        busy = await life.release("vllm", drain=False)
        handover = await life.ensure("colibri", "Inkling-Q4")
        request.done.set()
        await request.task
        return busy, handover, await life.release("vllm")
    busy, handover, after = asyncio.run(scenario())
    pid = life.owned("vllm").pid
    assert not busy.ok and "answering 1 request" in busy.reason and not handover.ok
    assert signalled(host, pid) == [] and [call for call in http.calls if call[2] == "/sleep"] == [(
        "POST", "http://127.0.0.1:8787", "/sleep", {"level": "1", "mode": "wait"})]   # only once it ended
    assert after.ok and life.released == {"vllm"} and host.alive(pid)


# --------------------------------------------------------------------------- #
# 5: the VRAM confirmed
# --------------------------------------------------------------------------- #

def test_5_a_suspend_whose_process_keeps_its_gpu_memory_is_stopped_instead(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path, residual=5000)
    vllm_suspend_wins(suspender)
    asyncio.run(life.ensure("vllm", QWEN))
    pid = life.owned("vllm").pid
    assert asyncio.run(life.release("vllm")).ok
    assert signalled(host, pid) == [signal.SIGINT] and life.released == set()
    assert suspender.costs.samples("vllm", QWEN, "residual_mb")[-1] == 5000


def test_5_a_gpu_that_cannot_be_measured_never_counts_as_released(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_suspend_wins(suspender)

    async def unreadable():
        return None
    suspender._vram = unreadable
    asyncio.run(life.ensure("vllm", QWEN))
    pid = life.owned("vllm").pid
    assert asyncio.run(life.release("vllm")).ok and signalled(host, pid) == [signal.SIGINT]


def test_5_a_suspended_vllm_that_leaves_too_little_for_the_next_model_is_stopped_and_remembered(tmp_path,
                                                                                                monkeypatch):
    monkeypatch.setitem(rs.CAPABILITIES, "colibri", rs.Capabilities(stop=True, offload=False))   # a strict need
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path, residual=900)
    vllm_suspend_wins(suspender)
    asyncio.run(life.ensure("vllm", QWEN))
    pid = life.owned("vllm").pid
    ollama.ps.clear()

    async def scenario():
        async with life._lock:
            return await coordinator.make_room("colibri", Need(weights_mb=7800))
    outcome = asyncio.run(scenario())
    assert outcome.ok and signalled(host, pid) == [signal.SIGINT] and life.owned("vllm") is None
    assert suspender.costs.samples("vllm", QWEN, "short_mb") == [7800] and suspender.need_mb == 0
    assert suspender.chooser.choose("vllm", QWEN, need_mb=7800).action == "stop"


def test_5_a_suspended_vllm_frees_the_card_for_the_next_engine(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_suspend_wins(suspender)

    async def scenario():
        assert (await life.ensure("vllm", QWEN)).ok
        return await life.ensure("colibri", "Inkling-Q4")
    assert asyncio.run(scenario()).ok
    vllm = json.loads((tmp_path / "data" / "engines" / "owned.json").read_text())["vllm"]
    assert host.alive(vllm["pid"]) and not signalled(host, vllm["pid"]) and life.released == {"vllm"}
    assert coordinator.states.state("vllm") == rs.SUSPENDED and coordinator.last.ok
    assert suspender.costs.samples("vllm", QWEN, "suspend_s") == [1.0, 1.0, 1.0, 0.0]


# --------------------------------------------------------------------------- #
# 6: the wake timed
# --------------------------------------------------------------------------- #

def test_6_vllm_is_woken_after_the_gpu_is_free_and_its_wake_recorded(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_suspend_wins(suspender)

    async def scenario():
        await life.ensure("vllm", QWEN)
        await life.release("vllm")
        ollama.load("qwen3.5:9b")                                    # CarlEgid's model loaded meanwhile
        return await life.ensure("vllm", QWEN)
    back = asyncio.run(scenario())
    assert back.ok and not back.started and len(host.started) == 1 and ollama.unloaded[-1] == "qwen3.5:9b"
    paths = [call[2] for call in http.calls]
    assert paths == ["/sleep", "/is_sleeping", "/wake_up"]
    assert suspender.costs.samples("vllm", QWEN, "wake_suspend_s")[-1] == 3.0 and life.released == set()
    assert coordinator.states.state("vllm") == rs.READY


def test_6_a_vllm_that_does_not_wake_is_stopped_and_started_again(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_suspend_wins(suspender)
    http.wake_ok = False

    async def scenario():
        await life.ensure("vllm", QWEN)
        pid = life.owned("vllm").pid
        await life.release("vllm")
        return pid, await life.ensure("vllm", QWEN)
    pid, back = asyncio.run(scenario())
    assert back.ok and back.started and signalled(host, pid) == [signal.SIGINT] and len(host.started) == 2


def test_6_strata_s_reload_after_its_unload_is_timed(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    answers = iter([False, False, False, True])
    probe.loaded = lambda url, key="": _value(next(answers, True))

    async def scenario():
        await life.ensure("strata", PACK)
        assert (await life.release("strata")).ok
        back = await life.ensure("strata", PACK)
        await suspender.settled()
        return back
    back = asyncio.run(scenario())
    assert back.ok and back.cold and probe.unloads == [(STRATA_URL, 5.0)]
    assert suspender.costs.samples("strata", PACK, "unload_s") == [0.0]
    assert suspender.costs.samples("strata", PACK, "wake_unload_s") == [1.0]        # loaded at the 4th poll


async def _value(value):
    return value


def test_6_a_sleeping_llama_server_s_wake_is_timed_at_its_next_request(tmp_path):
    clock = SimpleNamespace(now=0.0)
    http = FakeHttp()

    async def sleep(seconds):
        clock.now += seconds
        if clock.now >= 1.0:
            http.sleeping[server.base_url] = False
    sleeper = ns.LlamaSleep(Costs(tmp_path, cold=lambda e, m: None), http=http, clock=lambda: clock.now,
                            wall=lambda: 10_000.0, sleep=sleep)
    server = SimpleNamespace(base_url="http://127.0.0.1:9911", model="m:4b", sleep_s=600, pid=77, asleep=False)
    backend = SimpleNamespace(_last_used=10_000.0 - 700)
    http.sleeping[server.base_url] = True

    async def scenario():
        sleeper.note_request(backend, server)
        await sleeper.settled()
        backend._last_used = 10_000.0 - 5                     # used a moment ago: no wake to time
        sleeper.note_request(backend, server)
        await sleeper.settled()
    asyncio.run(scenario())
    assert sleeper.costs.samples("llamacpp", "m:4b", "wake_suspend_s") == [1.0]
    assert [call[2] for call in http.calls] == ["/props"] * 5


# --------------------------------------------------------------------------- #
# 7: loopback only
# --------------------------------------------------------------------------- #

@pytest.fixture()
def admin_http(monkeypatch):
    from engine.core.platform import http_client

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "sleeping", "is_sleeping": True})

    def fake_client(kind, pinned=False, *, check=None, timeout=None, **options):
        assert kind == "local"
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout, **options)
    monkeypatch.setattr(http_client, "make_client", fake_client)
    return seen


@pytest.mark.parametrize("url", ["http://10.0.0.5:8787/v1", "http://192.168.1.20:8787/v1", "http://example.org/v1",
                                 "ftp://127.0.0.1:8787/v1"])
def test_7_an_admin_call_to_another_computer_is_refused_before_any_connection(admin_http, url):
    status, why = asyncio.run(sa.Http().call("POST", url, "/sleep", params={"level": "1"}))
    assert status == 0 and why.startswith("refused: ") and admin_http == []
    assert asyncio.run(sa.Vllm().suspend(url)).startswith("refused: ") and admin_http == []
    assert asyncio.run(sa.Vllm().resume(url)).startswith("refused: ") and admin_http == []


def test_7_the_loopback_admin_calls_reach_vllm_s_endpoints(admin_http):
    for url in (VLLM_URL, "http://localhost:8787/v1", "http://[::1]:8787/v1"):
        assert asyncio.run(sa.Vllm().suspend(url, "k1")) == sa.SUSPENDED
    first, check = admin_http[0], admin_http[1]
    assert str(first.url) == "http://127.0.0.1:8787/sleep?level=1&mode=wait" and first.method == "POST"
    assert first.headers["authorization"] == "Bearer k1" and str(check.url) == "http://127.0.0.1:8787/is_sleeping"
    assert {request.url.host for request in admin_http} == {"127.0.0.1", "localhost", "::1"}
    assert asyncio.run(sa.LlamaServer().asleep("http://127.0.0.1:9911")) is True
    assert str(admin_http[-1].url) == "http://127.0.0.1:9911/props"


# --------------------------------------------------------------------------- #
# 8: Strata's unload generalised; RT-10's measure
# --------------------------------------------------------------------------- #

def test_8_strata_unloads_as_before_with_unknown_costs_and_stops_when_that_is_measured_cheaper(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    asyncio.run(life.ensure("strata", PACK))
    pid = life.owned("strata").pid
    assert asyncio.run(life.release("strata")).ok and probe.unloads == [(STRATA_URL, 5.0)] and not signalled(host, pid)
    assert suspender.chooser.decisions[-1]["action"] == "unload"
    life.released.clear()
    seed(suspender.costs, "strata", PACK, unload_s=0.5, wake_unload_s=40.0, stop_s=1.0)
    suspender.costs._cold = lambda e, m: 5.0
    assert asyncio.run(life.release("strata")).ok and signalled(host, pid) == [signal.SIGINT]
    assert len(probe.unloads) == 1 and suspender.costs.samples("strata", PACK, "stop_s")[-1] == 0.0


def test_8_rt10_measures_one_suspend_and_its_wake_on_vllm(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)

    async def scenario():
        await life.ensure("vllm", QWEN)
        return await suspender.measure("vllm")
    found = asyncio.run(scenario())
    assert found["measured"] and found["action"] == "suspend" and found["costs"]["wake_suspend_s"]["median"] == 3.0
    assert found["costs"]["residual_mb"]["median"] == 300 and life.released == set()
    assert asyncio.run(suspender.measure("strata"))["reason"] == "not started by CarlEgid"
    assert asyncio.run(suspender.measure("colibri"))["reason"] == "no native suspend of its own to measure here"


# --------------------------------------------------------------------------- #
# 9: llama-server
# --------------------------------------------------------------------------- #

def idle_backend(tmp_path, *, asleep_answer=True, vram=300, cold=12.0):
    http = FakeHttp()
    server = SimpleNamespace(base_url="http://127.0.0.1:9911", model="m:4b", sleep_s=600, pid=77)
    http.sleeping[server.base_url] = asleep_answer

    async def gpu():
        return {77: vram}
    wall = SimpleNamespace(now=10_000.0)
    sleeper = ns.LlamaSleep(Costs(tmp_path, cold=lambda e, m: cold), http=http, vram=gpu, wall=lambda: wall.now)
    backend = SimpleNamespace(_settings=SimpleNamespace(idle_timeout_s=600), _active=0, _last_used=wall.now - 610,
                              keep_alive_policy=None, _server=server)
    return sleeper, backend, server, http, wall


def test_9_the_sleep_flag_only_with_the_switch_and_a_build_that_lists_it(tmp_path):
    sleeper, backend, *_ = idle_backend(tmp_path)
    features = SimpleNamespace(has=lambda flag: flag == "--sleep-idle-seconds")
    assert sleeper.start_args(backend, features, "m:4b") == ["--sleep-idle-seconds", "600"]
    assert sleeper.start_args(backend, SimpleNamespace(has=lambda flag: False), "m:4b") == []
    assert sleeper.start_args(backend, features, "m:4b", ["--sleep-idle-seconds", "5"]) == []   # the user's own
    backend._settings.idle_timeout_s = 0
    assert sleeper.start_args(backend, features, "m:4b") == []                  # never stopped: never put to sleep
    backend._settings.idle_timeout_s = 600
    backend.keep_alive_policy = SimpleNamespace(idle_s=lambda model, configured, size: 1800.0)
    assert sleeper.start_args(backend, features, "m:4b") == ["--sleep-idle-seconds", "1800"]


def test_9_at_its_idle_limit_it_is_stopped_as_before_unless_staying_asleep_is_measured_cheaper(tmp_path):
    sleeper, backend, server, http, wall = idle_backend(tmp_path)
    assert not asyncio.run(sleeper.at_idle(backend, server)) and server.asleep        # unknown: stopped, no slot
    seed(sleeper.costs, "llamacpp", "m:4b", wake_suspend_s=2.0, stop_s=0.5)
    server.asleep = False
    assert asyncio.run(sleeper.at_idle(backend, server)) and server.asleep
    assert sleeper.costs.samples("llamacpp", "m:4b", "residual_mb") == [300]
    wall.now += ns.ASLEEP_MAX_S + 1
    assert not asyncio.run(sleeper.at_idle(backend, server))                     # asleep for an hour: stopped
    backend._active = 1
    assert not asyncio.run(sleeper.at_idle(backend, server))


def test_9_its_own_sleep_is_awaited_a_little_and_its_vram_must_be_measured_free(tmp_path):
    sleeper, backend, server, http, wall = idle_backend(tmp_path, asleep_answer=False)
    seed(sleeper.costs, "llamacpp", "m:4b", wake_suspend_s=2.0, stop_s=0.5)
    assert asyncio.run(sleeper.at_idle(backend, server))                         # not asleep yet: within the grace
    backend._last_used = wall.now - 600 - ns.GRACE_S - 1
    assert not asyncio.run(sleeper.at_idle(backend, server))
    sleeper, backend, server, http, wall = idle_backend(tmp_path / "b", vram=4000)
    seed(sleeper.costs, "llamacpp", "m:4b", wake_suspend_s=2.0, stop_s=0.5)
    assert not asyncio.run(sleeper.at_idle(backend, server)) and not server.asleep   # its VRAM stayed: stopped
    no_flag = SimpleNamespace(base_url="http://127.0.0.1:9911", model="m:4b", sleep_s=0, pid=77)
    assert not asyncio.run(sleeper.at_idle(backend, no_flag)) and http.calls[-1][2] == "/props"


def test_9_a_llama_server_asleep_is_left_running_in_a_handover_only_when_cheaper(tmp_path):
    from tests.unit.llm.engines.test_engine_lifecycle import FakeLlama

    for costs_known, left in ((False, False), (True, True)):
        llama = FakeLlama()
        llama._server = SimpleNamespace(model="qwen3-coder:30b", base_url="http://127.0.0.1:9911", pid=77)
        llama._active = 0
        (tmp_path / str(costs_known)).mkdir()
        life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path / str(costs_known),
                                                                                    llama=llama)
        http.sleeping["http://127.0.0.1:9911"] = True
        if costs_known:
            seed(suspender.costs, "llamacpp", "qwen3-coder:30b", wake_suspend_s=2.0, stop_s=0.5)
            suspender.costs._cold = lambda e, m: 15.0
        outcome = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
        assert outcome.ok and (llama.yields == []) == left
        assert (coordinator.states.state("llamacpp") == rs.SUSPENDED) == left
        assert (llama._server is not None and llama._server.asleep) if left else llama._server is None


def test_9_an_asleep_server_holds_no_vram_for_the_residency_and_keeps_no_slot(tmp_path):
    import time

    from engine.llm.backends.llamacpp.slot_keep import SlotKeeper
    from engine.llm.backends.llamacpp.vram_yield import VramYieldMixin

    class Backend(VramYieldMixin):
        def __init__(self, server):
            self._server, self._active, self._lock, self.held = server, 0, asyncio.Lock(), False
            self._settings, self._last_used = SimpleNamespace(yield_to_ollama=True), time.time() - 999

        def handles(self, model):
            return False
    server = SimpleNamespace(model="m:4b", vram_mb=5000, alive=True, context=8192)
    backend = Backend(server)
    awake = (backend.gpu_holder(), backend.served_model()["size_vram"], backend.reclaimable_vram_mb("other"))
    server.asleep = True
    assert awake == (("m:4b", 5000), 5000 << 20, 5000)
    assert backend.gpu_holder() is None and backend.served_model()["size_vram"] == 0
    assert backend.reclaimable_vram_mb("other") == 0
    assert asyncio.run(SlotKeeper(SimpleNamespace(_data_dir=tmp_path))._keep(server)) is False


# --------------------------------------------------------------------------- #
# The cost store
# --------------------------------------------------------------------------- #

def test_the_costs_are_kept_versioned_bounded_and_read_again(tmp_path):
    costs = Costs(tmp_path, cold=lambda e, m: None)
    assert costs.median("vllm", "m", "wake_suspend_s") is None and costs.snapshot() == {}
    for value in range(KEPT + 3):
        costs.record("vllm", "m", "wake_suspend_s", float(value))
    costs.record("vllm", "m", "nonsense", 1.0)
    costs.record("vllm", "m", "stop_s", -1.0)
    stored = json.loads((tmp_path / FILE).read_text())
    assert stored["version"] == 1 and list(stored["costs"]) == ["vllm|m"]
    assert stored["costs"]["vllm|m"] == {"wake_suspend_s": [float(v) for v in range(3, KEPT + 3)]}
    again = Costs(tmp_path, cold=lambda e, m: None)
    assert again.median("vllm", "m", "wake_suspend_s") == 7.5 and again.snapshot()["vllm|m"]["wake_suspend_s"]["n"] == KEPT
    (tmp_path / FILE).write_text("{not json")
    assert Costs(tmp_path).samples("vllm", "m", "wake_suspend_s") == []
    (tmp_path / FILE).write_text(json.dumps({"version": 1, "costs": {"x|y": {"stop_s": [1, "a", 2]}, "z": 3}}))
    assert Costs(tmp_path).samples("x", "y", "stop_s") == [1.0, 2.0]
    assert costs_in(tmp_path) is costs_in(tmp_path / "." )


def test_the_cold_start_is_rt5_s_measured_load(tmp_path, monkeypatch):
    from engine.llm.engines import load_profile
    from engine.llm.engines.suspend_costs import rt5_cold

    rows = [{"engine": "vllm", "model": "m", "ok": True, "load_s": 40.0},
            {"engine": "vllm", "model": "m", "ok": True, "load_s": 60.0},
            {"engine": "vllm", "model": "m", "ok": False, "load_s": 1.0},
            {"engine": "strata", "model": "m", "ok": True, "load_s": 9.0}]
    monkeypatch.setattr(load_profile, "recent", lambda data_dir: rows)
    cold = rt5_cold(tmp_path)
    assert cold("vllm", "m") == 50.0 and cold("strata", "m") == 9.0 and cold("colibri", "m") is None
