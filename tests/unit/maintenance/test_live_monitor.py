"""
`carlegid monitor`'s engine side (engine/maintenance/live_monitor.py, machine_sample.py) and the read-only pieces it
uses, all with fakes (no GPU, no Ollama, no process started):

- the snapshot: readiness problems only, who holds the GPU, what is resident and whose (CarlEgid's llama-server, Ollama
  models CarlEgid's / another program's / leaving, colibrì / vLLM from the lifecycle's peek), the running turns with
  the engine that serves them, the last turns newest first, the jobs, the calibration; a slow or stopped Ollama and a
  part that raises make only that part unknown; an engine with nothing wired answers all unknown;
- the machine: the first CPU reading has no share (None, never 0), the next one has; readings are cached; no
  nvidia-smi or no psutil is None;
- the pieces: GpuCoordinator.state, ollama_owners.classify's leaving models, EngineLifecycle.peek (never forgets an
  entry), Readiness.report(wait=False) (a stale answer, no wait), the tracker's live and whole-turn speeds,
  ChatRunner.live_turns (never the label, detail or thinking reason) and the speeds of finished turns,
  RequestLog.recent.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import deque
from types import SimpleNamespace

import pytest

from engine.agents.chat.streaming import PRIVATE_ACTIVITY, TurnStreamingMixin
from engine.agents.runs.activity.tracker import ActivityTracker
from engine.api.compat import monitor
from engine.app import readiness as readiness_module
from engine.llm.engines.ollama_owners import classify
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.maintenance import live_monitor, machine_sample
from engine.maintenance.live_monitor import engine_of, snapshot
from engine.maintenance.machine_sample import MachineSampler
from tests.support.ollama_owner_fakes import GB, LoadedModels
from tests.unit.app.test_readiness import _fake_services
from tests.unit.llm.engines.test_engine_lifecycle import make as make_lifecycle


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeSampler:
    def __init__(self, gpus=None, system=None, fail_gpus=False):
        self._gpus, self._system, self.fail_gpus = gpus, system or {}, fail_gpus

    async def gpus(self):
        if self.fail_gpus:
            raise RuntimeError("nvidia-smi broke")
        return self._gpus

    async def system(self):
        return self._system


class FakeReadiness:
    async def report(self, services, wait=True):
        assert wait is False                                  # the monitor never waits for a probe
        return {"status": "degraded", "components": {
            "ollama": {"state": "ready"}, "comfyui": {"state": "missing", "reason": "not started"},
            "sandbox": {"state": "degraded", "reason": "no bubblewrap"}}}


class Lifecycle:
    def __init__(self, owned=None):
        self.owned = owned or {}

    def peek(self, engine):
        return self.owned.get(engine)


def services(ollama=None, **overrides):
    ollama = ollama if ollama is not None else LoadedModels()
    ollama.gpu = GpuCoordinator()
    parts = dict(
        readiness=FakeReadiness(), ollama=ollama,
        llamacpp=SimpleNamespace(_server=SimpleNamespace(alive=True, model="Qwen3-4B-Q4.gguf", vram_mb=3100,
                                                         pid=4242, context=16384)),
        engines=SimpleNamespace(lifecycle=Lifecycle({"colibri": {"pid": 77, "model_id": "inkling"}}),
                                calibrator=SimpleNamespace(state={"running": True, "model": "qwen3:4b",
                                                                  "engine": "ollama", "stopped_because": "",
                                                                  "secret": "x"})),
        scheduler=SimpleNamespace(running={"j1": SimpleNamespace(kind="indexing", title="docs", detail="12 of 40",
                                                                 tokens=0, started_at=time.time() - 5)}),
        settings=SimpleNamespace(server=SimpleNamespace(max_parallel_turns=2)))
    parts.update(overrides)
    return SimpleNamespace(**parts)


def runner(running=None, recent=()):
    return SimpleNamespace(live_turns=lambda: [dict(row) for row in (running or [])],
                           recent_turns=deque(recent, maxlen=20))


def take(svc, run=None, requests=None, sampler=None):
    return asyncio.run(snapshot(svc, run, requests, sampler or FakeSampler()))


# --------------------------------------------------------------------------- #
# The snapshot
# --------------------------------------------------------------------------- #

def test_the_snapshot_says_who_holds_the_gpu_and_whose_models_are_resident():
    ollama = LoadedModels()
    ollama.load("qwen3:4b", owner="carlegid")
    ollama.load("llama3:8b", owner="other")
    ollama.load("gemma3:1b", owner="carlegid")
    ollama.leaving("gemma3:1b")
    svc = services(ollama)
    gpus = [{"index": "0", "name": "RTX", "memory_used_mb": 7000, "memory_total_mb": 8192}]
    system = {"machine": {"cpu_pct": 12.5}, "processes": {"count": 3}, "uptime_s": 60.0}
    data = take(svc, sampler=FakeSampler(gpus, system))
    assert data["ready"] == {"status": "degraded", "problems": {"sandbox": "no bubblewrap"}}
    assert data["ollama"] == "ok" and data["uptime_s"] == 60.0 and data["machine"] == {"cpu_pct": 12.5}
    assert data["gpu"]["devices"] == gpus and data["processes"] == {"count": 3}
    assert data["gpu"]["holders"] == {"requests": 0, "generation_running": False, "generations_waiting": 0,
                                      "background": []}
    rows = {row["model"]: row for row in data["gpu"]["resident"]}
    assert rows["Qwen3-4B-Q4.gguf"] == {"engine": "llama-server", "model": "Qwen3-4B-Q4.gguf", "owner": "carlegid",
                                        "vram_mb": 3100, "pid": 4242, "context": 16384}
    assert rows["qwen3:4b"]["owner"] == "carlegid" and rows["qwen3:4b"]["vram_mb"] == 4 * GB // live_monitor.MB
    assert rows["llama3:8b"]["owner"] == "other" and rows["gemma3:1b"]["owner"] == "leaving"
    assert rows["inkling"] == {"engine": "colibri", "model": "inkling", "owner": "carlegid", "vram_mb": None,
                               "pid": 77}
    assert data["jobs"][0]["kind"] == "indexing" and data["jobs"][0]["elapsed_s"] >= 4
    assert data["jobs"][0]["tokens"] is None                                # 0 tokens: not measured, unknown
    assert data["calibration"] == {"running": True, "model": "qwen3:4b", "engine": "ollama", "stopped_because": ""}


def test_the_turns_name_their_engine_and_the_last_turns_come_newest_first():
    ollama = LoadedModels()
    ollama.load("qwen3:4b")
    running = [{"conversation": "abcd1234", "model": "qwen3:4b", "waiting_slot": False, "phase": "writing"},
               {"conversation": "efgh5678", "model": "inkling@colibri", "waiting_slot": False},
               {"conversation": "ijkl9012", "model": "unknown-model", "waiting_slot": True}]
    recent = [{"model": f"m{index}", "tokens_per_s": float(index)} for index in range(12)]
    turns = take(services(ollama), runner(running, recent))["turns"]
    assert [row["engine"] for row in turns["running"]] == ["ollama", "colibri", None]
    assert turns["waiting"] == 1 and turns["max_parallel"] == 2
    assert [row["model"] for row in turns["recent"]] == [f"m{index}" for index in range(11, 3, -1)]


def test_a_turn_that_waits_for_the_model_says_so_and_for_how_long():
    queue = SimpleNamespace(waited=lambda: {"conversation-two": 12.5})
    fake = SimpleNamespace(_active={"conversation-one": FakeTask(), "conversation-two": FakeTask()}, _broadcasts={},
                           _turn_models={}, _slot_waiting=set(), _services=SimpleNamespace(model_queue=queue))
    first, second = TurnStreamingMixin.live_turns(fake)
    assert "waiting_model_s" not in first and second["waiting_model_s"] == 12.5


def test_a_turn_on_an_alias_of_a_local_model_names_the_llama_server():
    """Once "unknown" in the metrics: a chat on "inkling-2-mini-base" runs on CarlEgid's
    llama-server as its local model "inkling-2-mini"; the monitor named its engine unknown."""
    aliases = {"inkling-2-mini-base": "inkling-2-mini"}
    llamacpp = SimpleNamespace(_server=SimpleNamespace(alive=True, model="inkling-2-mini", vram_mb=5200, pid=4243,
                                                       context=40960),
                               served_name=lambda model: aliases.get(model, model))
    running = [{"conversation": "abcd1234", "model": "inkling-2-mini-base", "waiting_slot": False},
               {"conversation": "efgh5678", "model": "unknown-model", "waiting_slot": False}]
    turns = take(services(llamacpp=llamacpp), runner(running, []))["turns"]
    assert [row["engine"] for row in turns["running"]] == ["llama-server", None]


def test_engine_of_reads_the_suffix_then_the_resident_models():
    resident = [{"engine": "llama-server", "model": "a.gguf"}, {"engine": "ollama", "model": "qwen3:latest"}]
    assert engine_of("qwen3", resident) == "ollama"                 # "m" and "m:latest" are one model
    assert engine_of("a.gguf", resident) == "llama-server"
    assert engine_of("x@vllm", resident) == "vllm"
    assert engine_of("", resident) is None and engine_of("other", resident) is None


def test_a_slow_or_stopped_ollama_is_unknown_and_never_late(monkeypatch):
    class Slow(LoadedModels):
        async def loaded_models(self, max_age=0):
            await asyncio.sleep(5)

    class Stopped(LoadedModels):
        async def loaded_models(self, max_age=0):
            raise ConnectionError("refused")

    monkeypatch.setattr(live_monitor, "OLLAMA_WAIT_S", 0.05)
    started = time.perf_counter()
    data = take(services(Slow()))
    assert time.perf_counter() - started < 2
    assert data["ollama"] == "slow" and [row["engine"] for row in data["gpu"]["resident"]] == ["llama-server",
                                                                                               "colibri"]
    assert take(services(Stopped()))["ollama"] == "unreachable"


def test_a_part_that_raises_is_unknown_and_the_rest_answers():
    class Broken:
        @property
        def running(self):
            raise RuntimeError("scheduler broke")

    data = take(services(scheduler=Broken()), runner([{"conversation": "a", "model": "m"}]),
                sampler=FakeSampler(fail_gpus=True, system={"uptime_s": 5.0}))
    assert data["gpu"]["devices"] is None and data["jobs"] is None
    assert data["uptime_s"] == 5.0 and data["turns"]["running"][0]["conversation"] == "a"


def test_an_engine_with_nothing_wired_answers_all_unknown():
    data = take(SimpleNamespace())
    assert data["ready"] is None and data["ollama"] == "unknown" and data["uptime_s"] is None
    assert data["gpu"] == {"devices": None, "holders": None, "resident": []}
    assert data["machine"] is None and data["processes"] is None
    assert data["turns"] is None and data["jobs"] is None and data["calibration"] is None
    assert isinstance(data["version"], str) and data["time"] > 0


# --------------------------------------------------------------------------- #
# The machine
# --------------------------------------------------------------------------- #

class FakeProcess:
    def __init__(self, pid, name, rss_mb, spent, created, children=()):
        self.pid, self._name, self.rss, self.spent, self.created = pid, name, rss_mb * machine_sample.MB, spent, created
        self._children, self.gone = list(children), False

    def children(self, recursive=False):
        return self._children

    def oneshot(self):
        from contextlib import nullcontext
        return nullcontext()

    def _check(self):
        if self.gone:
            raise FakePsutil.Error("gone")

    def cpu_times(self):
        self._check()
        return SimpleNamespace(user=self.spent, system=0.0)

    def memory_info(self):
        return SimpleNamespace(rss=self.rss)

    def name(self):
        return self._name

    def create_time(self):
        return self.created


class Times(tuple):
    @property
    def idle(self):
        return self[1]


class FakePsutil:
    class Error(Exception):
        pass

    def __init__(self, engine):
        self.engine, self.busy, self.total = engine, 100.0, 1000.0

    def cpu_times(self):
        return Times((self.busy, self.total - self.busy))                 # sum() is the total

    def virtual_memory(self):
        return SimpleNamespace(total=16 * 1024 * machine_sample.MB, available=12 * 1024 * machine_sample.MB)

    def Process(self):                                                    # noqa: N802 - psutil's name
        return self.engine


@pytest.fixture
def fake_psutil(monkeypatch):
    child = FakeProcess(11, "llama-server", 3000, 5.0, time.time() - 100)
    engine = FakeProcess(10, "python", 900, 20.0, time.time() - 600, children=[child])
    fake = FakePsutil(engine)
    monkeypatch.setitem(sys.modules, "psutil", fake)
    return fake


def test_the_first_cpu_reading_has_no_share_and_the_next_one_has(fake_psutil):
    sampler = MachineSampler(Clock())
    first = sampler.read_system()
    assert first["machine"]["cpu_pct"] is None                              # never a made-up 0
    assert first["machine"]["ram_total_mb"] == 16384 and first["machine"]["ram_used_mb"] == 4096
    assert first["processes"]["count"] == 2 and first["processes"]["rss_mb"] == 3900
    assert first["processes"]["cpu_pct"] is None
    assert [row["name"] for row in first["processes"]["top"]] == ["llama-server", "python"]
    assert 590 <= first["uptime_s"] <= 610
    fake_psutil.busy, fake_psutil.total = 150.0, 1100.0                       # 50 busy of 100 seconds
    fake_psutil.engine.spent += 1.0
    second = sampler.read_system()
    assert second["machine"]["cpu_pct"] == 50.0
    assert second["processes"]["cpu_pct"] is not None


def test_a_process_that_ends_is_left_out(fake_psutil):
    sampler = MachineSampler(Clock())
    sampler.read_system()
    fake_psutil.engine._children[0].gone = True
    assert sampler.read_system()["processes"]["count"] == 1


def test_without_psutil_everything_is_unknown(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert MachineSampler().read_system() == {"machine": None, "processes": None, "uptime_s": None}


def test_the_gpu_readings_are_cached_and_none_without_nvidia_smi(monkeypatch):
    from engine.core.platform import sensors

    calls = []

    async def readings():
        calls.append(1)
        return [{"index": 0, "name": "RTX", "memory_used": 615, "memory_total": 8192, "load": 3, "temp": None,
                 "power": 18.04}]

    monkeypatch.setattr(sensors, "nvidia_readings", readings)
    clock = Clock()
    sampler = MachineSampler(clock, other_cards=lambda: [])      # no AMD, Intel or Apple card

    async def three():
        first = await sampler.gpus()
        second = await sampler.gpus()
        clock.now += machine_sample.GPU_EVERY_S
        await sampler.gpus()
        return first, second

    first, second = asyncio.run(three())
    assert first == second == [{"index": "0", "name": "RTX", "memory_used_mb": 615, "memory_total_mb": 8192,
                                "utilization_pct": 3, "temperature_c": None, "power_w": 18.0, "power_limit_w": None,
                                "clock_sm_mhz": None, "clock_mem_mhz": None, "clock_sm_max_mhz": None}]
    assert len(calls) == 2

    async def none():
        return None

    monkeypatch.setattr(sensors, "nvidia_readings", none)
    assert asyncio.run(MachineSampler(clock, other_cards=lambda: []).gpus()) is None


def test_the_system_readings_are_cached(monkeypatch):
    clock, reads = Clock(), []
    sampler = MachineSampler(clock)
    monkeypatch.setattr(sampler, "read_system", lambda: reads.append(1) or {"uptime_s": float(len(reads))})

    async def three():
        await sampler.system()
        await sampler.system()
        clock.now += machine_sample.SYSTEM_EVERY_S
        return await sampler.system()

    assert asyncio.run(three()) == {"uptime_s": 2.0} and len(reads) == 2


# --------------------------------------------------------------------------- #
# The read-only pieces
# --------------------------------------------------------------------------- #

def test_the_coordinator_state_lists_requests_generations_and_leases():
    async def run():
        gpu = GpuCoordinator()
        async with gpu.shared(), gpu.preemptible("training", wait_s=0) as lease:
            lease.holding(True)
            holding = gpu.state()
            lease.holding(False)
            await lease.preempt("a turn")
            paused = gpu.state()
        return holding, paused, gpu.state()

    holding, paused, after = asyncio.run(run())
    assert holding == {"requests": 1, "generation_running": False, "generations_waiting": 0,
                       "background": [{"holder": "training", "holding": True, "asked_to_pause": False,
                                       "reason": ""}]}
    assert paused["background"] == [{"holder": "training", "holding": False, "asked_to_pause": True,
                                     "reason": "a turn"}]
    assert after == {"requests": 0, "generation_running": False, "generations_waiting": 0, "background": []}


def test_classify_names_the_models_ollama_is_unloading():
    ollama = LoadedModels()
    ollama.load("a:1b")
    ollama.load("b:1b", owner="other")
    ollama.load("c:1b")
    ollama.leaving("c:1b")
    found = classify(ollama, list(ollama.ps.values()))
    assert found.own == ["a:1b"] and found.foreign == ["b:1b"] and found.leaving == ["c:1b"]
    assert classify(ollama, None).own == []


def test_peek_reads_the_owned_process_and_never_forgets_it(tmp_path):
    life, host, *_ = make_lifecycle(tmp_path)
    host.procs[5001] = {"create": 2000.0, "alive": True}
    life._save({"colibri": {"pid": 5001, "create_time": 2000.0, "model_id": "inkling", "url": "http://x",
                            "started_at": 1.0}})
    assert life.peek("colibri") == {"pid": 5001, "model_id": "inkling", "url": "http://x", "started_at": 1.0}
    assert life.peek("vllm") is None
    host.procs[5001]["alive"] = False
    assert life.peek("colibri") is None and "colibri" in life._load()             # left for owned() to drop
    host.procs[5001] = {"create": 2001.0, "alive": True}                          # another process got the pid
    assert life.peek("colibri") is None


def test_readiness_without_wait_answers_a_stale_result_at_once():
    async def slow():
        await asyncio.sleep(30)
        return False

    svc = _fake_services(ollama=slow, comfyui=slow)
    old = time.monotonic() - readiness_module.PROBE_TTL_S - 1
    svc.readiness._results.update({"ollama": (old, True), "comfyui": (old, True)})

    async def run():
        started = time.perf_counter()
        report = await svc.readiness.report(svc, wait=False)
        return report, time.perf_counter() - started

    report, seconds = asyncio.run(run())
    assert seconds < 0.5
    assert report["components"]["ollama"]["state"] == readiness_module.READY


def test_the_tracker_gives_the_live_and_the_whole_turn_speeds():
    clock = Clock()
    tracker = ActivityTracker(lambda event: None, clock=clock)
    tracker.activate()
    tracker.step_start("m", 8192, 100, main=False, loaded=True, gpu_busy=False)
    assert tracker.live()["step_tokens_per_s"] is None
    tracker.chunk(thinking=False, content=True)
    assert tracker.live()["step_tokens_per_s"] is None                          # one fragment: no speed yet
    for _ in range(10):
        clock.now += 0.1
        tracker.chunk(thinking=False, content=True)
    live = tracker.live()
    assert live["step_tokens"] == 11 and live["step_tokens_per_s"] == 10.0 and live["prompt_tokens_per_s"] is None
    tracker.step_end(eval_count=12, prompt_eval_count=500, eval_seconds=1.5, num_ctx=8192, main=False,
                     prompt_read=400, prompt_seconds=0.5)
    live = tracker.live()
    assert live["step_tokens"] == 0 and live["step_tokens_per_s"] is None and live["prompt_tokens_per_s"] == 800.0
    assert tracker.speeds() == {"tokens_per_s": 8.0, "prompt_tokens_per_s": 800.0}
    tracker.step_start("m", 8192, 100, main=False, loaded=True, gpu_busy=False)
    tracker.step_end(eval_count=0, prompt_eval_count=0, eval_seconds=0, num_ctx=8192, main=False)   # unmeasured
    assert tracker.speeds() == {"tokens_per_s": 8.0, "prompt_tokens_per_s": 800.0}


class FakeTask:
    def __init__(self, done=False):
        self._done = done

    def done(self):
        return self._done


def test_live_turns_never_carry_a_text_and_finished_turns_keep_their_speeds():
    tracker = ActivityTracker(lambda event: None)
    tracker.activate()
    tracker.step_start("qwen3:4b", 8192, 100, main=False, loaded=True, gpu_busy=False)
    tracker.set_phase("tool", label="Running a tool", detail="cat /home/someone/secret.txt")
    fake = SimpleNamespace(
        _active={"conversation-one": FakeTask(), "conversation-two": FakeTask(), "ended": FakeTask(done=True)},
        _broadcasts={"conversation-one": SimpleNamespace(activity=tracker)},
        _turn_models={"conversation-two": "llama3:8b"}, _slot_waiting={"conversation-two"},
        recent_turns=deque(maxlen=20))
    rows = TurnStreamingMixin.live_turns(fake)
    assert [row["conversation"] for row in rows] == ["conversa", "conversa"]           # an id prefix only
    first, second = rows
    assert first["model"] == "qwen3:4b" and first["waiting_slot"] is False and "step_tokens_per_s" in first
    assert not set(PRIVATE_ACTIVITY) & set(first) and "secret" not in repr(rows)
    assert second == {"conversation": "conversa", "waiting_slot": True, "model": "llama3:8b"}

    TurnStreamingMixin._remember_speeds(fake, "conversation-one", SimpleNamespace(activity=tracker))
    assert not fake.recent_turns                                               # not finished: nothing kept
    tracker.final = {"elapsed_s": 3.0, "output_tokens": 40, "steps": 2}
    TurnStreamingMixin._remember_speeds(fake, "conversation-one", SimpleNamespace(activity=tracker))
    kept = fake.recent_turns[0]
    assert kept["model"] == "qwen3:4b" and kept["output_tokens"] == 40 and kept["steps"] == 2
    assert set(kept) == {"ended_at", "model", "elapsed_s", "output_tokens", "steps", "tokens_per_s",
                         "prompt_tokens_per_s"}


def test_the_request_log_gives_the_newest_records_without_aggregates():
    log = monitor.RequestLog(5)
    for index in range(7):
        log.add(monitor.V1Record(started=time.time(), endpoint="POST /v1/chat/completions", model=f"m{index}",
                                 status=200, total_ms=float(index)))
    recent = log.recent(3)
    assert recent["enabled"] is True and recent["total"] == 7
    assert [row["model"] for row in recent["records"]] == ["m6", "m5", "m4"]
    assert log.recent(0)["records"] == [] and len(log.recent(50)["records"]) == 5
    off = monitor.RequestLog(0)
    assert off.recent(10) == {"enabled": False, "total": 0, "records": []}
