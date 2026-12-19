"""
RT-8, engines.native_suspend (engine/llm/engines/native_suspend.py, suspend_adapters.py, suspend_costs.py; OFF by
default, with engines.runtime_coordinator on), on the real lifecycle and coordinator with the fakes of
test_engine_lifecycle.py / test_runtime_coordinator.py and fake admin endpoints: no process, no GPU, no model, no
network.

  1  off: the start commands, the spawn and every release exactly as before; the switch is wired only when on
  2  a capability table per engine, declared by its adapter
  3  the choice: suspend / unload / stop by measured cost (action now + its way back), unknown = as before
  4  never with a request running: drained first, else nothing is done
  5  vLLM is only ever stopped (owner, 2026-12-19): never started with --enable-sleep-mode nor VLLM_SERVER_DEV_MODE,
     never sent /sleep, /wake_up or /is_sleeping, even with the switch on and its old suspend costs measured cheaper;
     a llama-server asleep that leaves too little for the next model is stopped after all and remembered
  6  every action and wake timed and recorded (Strata's reload, llama-server's wake)
  7  the admin calls (llama-server's /props) only to a loopback address, refused before any connection otherwise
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

QWEN = MODELS["vllm"]


FORBIDDEN = ("/sleep", "/wake_up", "/is_sleeping")         # vLLM's development API: never called


class FakeHttp(sa.Http):
    """llama-server's /props, behind the real loopback guard; every call recorded."""

    def __init__(self):
        self.calls, self.sleeping = [], {}

    async def call(self, method, url, path, *, key="", params=None, json=None, timeout_s=30.0):
        problem = sa.refused(url)
        if problem:
            return 0, problem
        root = sa.root_of(url)
        self.calls.append((method, root, path, params))
        if path == "/props":
            return 200, {"is_sleeping": self.sleeping.get(root, False)}
        return 404, None


def native_setup(tmp_path, *, cold=None, llama=None, llama_mb: int = 300):
    """(life, host, probe, ollama, coordinator, suspender, http, spawns): the coordinated fakes with RT-8 on; each
    process CarlEgid started holds 6000 MB while alive, a llama-server (pid 77) llama_mb while it runs; `spawns` keeps
    the keywords of every spawn (none = the call as before)."""
    life, host, probe, ollama, settings, coordinator = coordinated(tmp_path, llama=llama)
    settings.engines.native_suspend = True
    http = FakeHttp()
    colds = dict(cold or {})

    def held(pid) -> int:
        proc = host.procs.get(pid)
        return 6000 if proc and proc["alive"] else 0

    def llama_held() -> int:
        return llama_mb if llama is not None and getattr(llama, "_server", None) is not None else 0

    async def vram():
        return {**{pid: held(pid) for pid in host.procs}, 77: llama_held()}

    async def gpu():
        used = (sum(int(entry.get("size_vram") or 0) for entry in ollama.ps.values()) >> 20) + \
            sum(held(pid) for pid in host.procs) + llama_held()
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - used)
    life._gpu = gpu
    suspender = ns.NativeSuspend(life, coordinator, costs=Costs(life.folder, cold=lambda e, m: colds.get((e, m))),
                                 http=http, vram=vram)
    coordinator.suspend = life.suspender = suspender
    spawns = []
    spawn = host.spawn

    def spawning(argv, cwd, log, **keywords):
        spawns.append(keywords)
        return spawn(argv, cwd, log)
    host.spawn = spawning
    return life, host, probe, ollama, coordinator, suspender, http, spawns


def seed(costs: Costs, engine: str, model: str, **kinds) -> None:
    for kind, value in kinds.items():
        for _ in range(3):
            costs.record(engine, model, kind, value)


def vllm_old_suspend_cheaper(suspender, cold_s: float = 60.0):
    """The costs that made vLLM sleep before the owner's decision: a suspend measured far cheaper than a stop."""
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


def test_1_on_every_server_starts_exactly_as_off(tmp_path):
    life, host, *_, spawns = native_setup(tmp_path)
    suspender, life.suspender = life.suspender, None
    off = {engine: life.plan(engine)[0] for engine in ("vllm", "colibri", "strata")}
    life.suspender = suspender
    assert {engine: life.plan(engine)[0] for engine in off} == off
    assert not hasattr(suspender, "start_args") and not hasattr(suspender, "spawn_env")


def test_1_the_coordinator_attaches_and_detaches_it_with_the_switch(tmp_path):
    life, host, probe, ollama, settings, coordinator = coordinated(tmp_path)
    coordinator.detach()
    settings.engines.native_suspend = True
    services = SimpleNamespace(settings=settings, ollama=ollama, memory_planner=SimpleNamespace(runtime_turns=None))
    attached = RuntimeCoordinator(life, services).attach()
    assert isinstance(attached.suspend, ns.NativeSuspend) and life.suspender is attached.suspend
    assert attached.snapshot()["native_suspend"]["table"]["vllm"] == {
        "suspend": False, "unload": False, "stop": True, "resume": "", "today": "stop", "self_timed": False}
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
    assert sa.native("vllm").actions() == ("stop",) and found["vllm"]["resume"] == ""
    assert sa.native("llamacpp").actions() == ("suspend", "stop") and found["llamacpp"]["self_timed"]
    assert sa.native("strata").actions() == ("unload", "stop") and found["strata"]["today"] == "unload"
    assert sa.native("colibri").actions() == ("stop",) and found["ollama"] == {
        "suspend": False, "unload": True, "stop": False, "resume": "auto", "today": "unload", "self_timed": False}
    assert {engine: sa.native(engine).today for engine in found} == {
        "llamacpp": "stop", "vllm": "stop", "strata": "unload", "colibri": "stop", "ollama": "unload"}
    assert sa.native("unknown").actions() == ("stop",)


def test_2_no_adapter_for_vllm_and_none_changes_a_command_line_or_suspends_on_request():
    assert set(sa.ADAPTERS) == {"llamacpp", "strata"} and not hasattr(sa, "Vllm")
    for name in ("start_args", "start_env", "suspend", "resume"):
        assert not hasattr(sa.Adapter, name)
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
    return ns.Chooser(costs), costs, colds


@pytest.mark.parametrize("engine", ["vllm", "strata", "colibri", "llamacpp"])
def test_3_unknown_costs_keep_what_was_done_before(chooser, engine):
    choose, *_ = chooser
    found = choose.choose(engine, "m", asleep=True)
    assert found.action == sa.native(engine).today and "not known yet" in found.reason
    assert all(value is None for value in found.totals.values())


def test_3_vllm_is_stopped_even_when_a_suspend_was_measured_cheaper(chooser):
    choose, costs, colds = chooser
    seed(costs, "vllm", "m", suspend_s=1.0, wake_suspend_s=4.0, stop_s=2.0)    # e.g. measured by an older CarlEgid
    colds[("vllm", "m")] = 60.0
    found = choose.choose("vllm", "m")
    assert found.action == "stop" and found.totals == {"stop": 62.0} and found.excluded == {}


def test_3_a_suspend_that_once_left_too_little_is_not_chosen_for_as_much(chooser):
    choose, costs, colds = chooser
    seed(costs, "llamacpp", "m", wake_suspend_s=2.0, stop_s=0.5)
    colds[("llamacpp", "m")] = 12.0
    costs.record("llamacpp", "m", "short_mb", 7900)
    assert choose.choose("llamacpp", "m", asleep=True, need_mb=5000).action == "suspend"
    found = choose.choose("llamacpp", "m", asleep=True, need_mb=7900)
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

def test_4_a_request_running_on_vllm_is_never_cut_and_vllm_is_stopped_only_once_it_ended(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    vllm_old_suspend_cheaper(suspender)

    async def scenario():
        assert (await life.ensure("vllm", QWEN)).ok
        pid = life.owned("vllm").pid
        request = await Running(ollama.gpu, "vllm").start()
        busy = await life.release("vllm", drain=False)
        handover = await life.ensure("colibri", "Inkling-Q4")
        during = list(signalled(host, pid))
        request.done.set()
        await request.task
        return pid, busy, handover, during, await life.release("vllm")
    pid, busy, handover, during, after = asyncio.run(scenario())
    assert not busy.ok and "answering 1 request" in busy.reason and not handover.ok and during == []
    assert after.ok and signalled(host, pid) == [signal.SIGINT] and life.released == set() and http.calls == []


# --------------------------------------------------------------------------- #
# 5: vLLM only stopped; a llama-server asleep short of the need stopped after all
# --------------------------------------------------------------------------- #

def test_5_vllm_starts_without_its_sleep_mode_or_dev_api_and_a_release_stops_it(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, spawns = native_setup(tmp_path)
    vllm_old_suspend_cheaper(suspender)

    async def scenario():
        assert (await life.ensure("vllm", QWEN)).ok
        pid = life.owned("vllm").pid
        handover = await life.ensure("colibri", "Inkling-Q4")         # vLLM gives the GPU back: stopped
        return pid, handover
    pid, handover = asyncio.run(scenario())
    argv = host.started[0][0]
    assert "--enable-sleep-mode" not in argv and not any("VLLM_SERVER_DEV_MODE" in part for part in argv)
    assert spawns and all(keywords == {} for keywords in spawns)                # no environment added to any start
    assert handover.ok and signalled(host, pid) == [signal.SIGINT] and life.owned("vllm") is None
    assert life.released == set() and http.calls == [] and coordinator.states.state("vllm") == rs.STOPPED
    assert suspender.chooser.decisions[-1]["engine"] == "vllm" and suspender.chooser.decisions[-1]["action"] == "stop"
    assert suspender.costs.samples("vllm", QWEN, "suspend_s") == [1.0, 1.0, 1.0]   # nothing suspended


def test_5_the_real_process_host_adds_nothing_to_the_environment(tmp_path, monkeypatch):
    import subprocess

    from engine.llm.engines import process_host

    seen = []

    class Popen:
        pid = 4242

        def __init__(self, argv, **keywords):
            seen.append((argv, keywords))
    monkeypatch.delenv("VLLM_SERVER_DEV_MODE", raising=False)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    assert process_host.ProcessHost().spawn(["vllm", "serve", "m"], None, tmp_path / "log" / "vllm.log") == 4242
    (argv, keywords), = seen
    assert argv == ["vllm", "serve", "m"] and keywords.get("env") is None        # CarlEgid's own, inherited


def test_5_a_llama_server_left_asleep_short_of_the_next_model_is_stopped_and_remembered(tmp_path, monkeypatch):
    from tests.unit.llm.engines.test_engine_lifecycle import FakeLlama

    monkeypatch.setitem(rs.CAPABILITIES, "colibri", rs.Capabilities(stop=True, offload=False))   # a strict need
    llama = FakeLlama()
    llama._server = SimpleNamespace(model="qwen3-coder:30b", base_url="http://127.0.0.1:9911", pid=77)
    llama._active = 0
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path, llama=llama, llama_mb=900)
    http.sleeping["http://127.0.0.1:9911"] = True
    seed(suspender.costs, "llamacpp", "qwen3-coder:30b", wake_suspend_s=2.0, stop_s=0.5)
    suspender.costs._cold = lambda e, m: 15.0
    ollama.ps.clear()

    async def scenario():
        async with life._lock:
            return await coordinator.make_room("colibri", Need(weights_mb=7800))
    outcome = asyncio.run(scenario())
    assert outcome.ok and llama._server is None and llama.yields
    assert suspender.costs.samples("llamacpp", "qwen3-coder:30b", "short_mb") == [7800] and suspender.need_mb == 0
    assert suspender.chooser.choose("llamacpp", "qwen3-coder:30b", asleep=True, need_mb=7800).action == "stop"


# --------------------------------------------------------------------------- #
# 6: the wake timed
# --------------------------------------------------------------------------- #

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
        return httpx.Response(200, json={"is_sleeping": True})

    def fake_client(kind, pinned=False, *, check=None, timeout=None, **options):
        assert kind == "local"
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout, **options)
    monkeypatch.setattr(http_client, "make_client", fake_client)
    return seen


@pytest.mark.parametrize("url", ["http://10.0.0.5:8787/v1", "http://192.168.1.20:8787/v1", "http://example.org/v1",
                                 "ftp://127.0.0.1:8787/v1"])
def test_7_an_admin_call_to_another_computer_is_refused_before_any_connection(admin_http, url):
    status, why = asyncio.run(sa.Http().call("GET", url, "/props"))
    assert status == 0 and why.startswith("refused: ") and admin_http == []
    assert asyncio.run(sa.LlamaServer().asleep(url)) is None and admin_http == []


def test_7_the_loopback_admin_calls_reach_llama_server_s_props(admin_http):
    for url in ("http://127.0.0.1:9911", "http://localhost:9911/v1", "http://[::1]:9911/v1"):
        assert asyncio.run(sa.LlamaServer().asleep(url, "k1")) is True
    first = admin_http[0]
    assert str(first.url) == "http://127.0.0.1:9911/props" and first.method == "GET"
    assert first.headers["authorization"] == "Bearer k1"
    assert {request.url.host for request in admin_http} == {"127.0.0.1", "localhost", "::1"}
    assert {request.url.path for request in admin_http} == {"/props"}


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


def test_8_rt10_measures_strata_s_unload_and_reload_and_never_vllm(tmp_path):
    life, host, probe, ollama, coordinator, suspender, http, _ = native_setup(tmp_path)
    assert asyncio.run(suspender.measure("strata"))["reason"] == "not started by CarlEgid"
    answers = iter([False, True])
    probe.loaded = lambda url, key="": _value(next(answers, True))

    async def scenario():
        await life.ensure("strata", PACK)
        found = await suspender.measure("strata")
        await suspender.settled()
        return found, await suspender.measure("vllm")
    found, vllm = asyncio.run(scenario())
    assert found["measured"] and found["action"] == "unload" and probe.unloads == [(STRATA_URL, 5.0)]
    assert suspender.costs.samples("strata", PACK, "unload_s") == [0.0]
    assert vllm == {"engine": "vllm", "measured": False, "reason": "no native suspend of its own to measure here"}
    assert asyncio.run(suspender.measure("colibri"))["measured"] is False and http.calls == []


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
