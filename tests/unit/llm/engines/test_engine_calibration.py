"""
The engine calibration (engine/llm/engines/calibration.py) with fake services and a fake driver: no GPU, no server,
no model. It does nothing with the selector or engines.calibration off; it waits for the GPU to stay free; it measures
only the engines that serve the SAME weights (never one the owner did not configure), today's first; a faster engine
becomes a proposal and changes nothing until it is accepted (and an accepted engine measured clearly slower later is
proposed back, again only a proposal); a turn, a generation or another program stops a run (its GPU memory, or a
model of its own on the same Ollama: never unloaded, the calibration waits; the GPU's utilisation is the run's own),
which cleans up and keeps what it measured; a stale or failed measure is taken again, a fresh one never.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.core.settings.models import ColibriSettings, EnginesSettings, VllmSettings
from engine.llm.engines import identity, routing
from engine.llm.engines.calibration import LEASE, Calibrator, calibrator_of, foreign_gpu_use, weights_key
from engine.llm.engines.calibration_driver import GpuTaken
from engine.llm.engines.calibration_probe import METHOD
from engine.llm.engines.calibration_store import ACCEPTED, DISMISSED, OPEN, FILE_NAME, Result, VERSION
from engine.llm.engines.preferences import LOCAL_USER
from engine.llm.engines.registry import selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.support.ollama_owner_fakes import LoadedModels

BLOB = "sha256-" + "ab" * 32
SPEEDS = {"ollama": 50.0, "llamacpp": 54.0, "colibri": 70.0}


class Models:
    def __init__(self, infos):
        self.infos = {i.name: i for i in infos}

    async def get(self, name):
        return self.infos.get(name)

    async def list_models(self):
        return list(self.infos.values())

    def sync_extra(self):
        pass


class Llama:
    _server, _active = None, 0

    def __init__(self):
        self.routed = False

    def local_model(self, name):
        return None

    local_names: list = []

    def handles(self, model, messages=None):
        return False

    def binary(self):
        return "/usr/bin/llama-server"

    def route_turns(self):
        self.routed = True


class Residency:
    def __init__(self):
        self.turn_active, self.idle = False, True

    def is_idle(self):
        return self.idle and not self.turn_active


class FakeDriver:
    """The two methods of EngineDriver; `gate` (an Event) holds the measures of the engines in `hold` until set;
    the engines of `taken` find another program's model on the GPU (GpuTaken)."""

    def __init__(self, speeds=None):
        self.speeds, self.calls, self.cleaned, self.builds = dict(speeds or SPEEDS), [], [], {}
        self.gate: asyncio.Event | None = None
        self.hold = set(SPEEDS)
        self.taken: dict[str, str] = {}

    async def build(self, engine):
        return self.builds.get(engine, "b1")

    async def measure(self, engine, target):
        self.calls.append((engine, target))
        try:
            if engine in self.taken:
                raise GpuTaken(self.taken[engine])
            if self.gate is not None and engine in self.hold:
                await self.gate.wait()
            speed = self.speeds.get(engine)
            if speed is None:
                return Result(engine=engine, target=target, ok=False, error="would not start")
            return Result(engine=engine, target=target, ok=True, ttft_s=0.3, decode_tps=speed, prompt_tps=900.0,
                          load_s=4.0)
        finally:
            self.cleaned.append(engine)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def world(tmp_path):
    blob = tmp_path / "blobs" / BLOB
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF-quill" + b"\0" * 5000)
    source = tmp_path / "models" / "Quill-Q4.gguf"
    source.parent.mkdir()
    source.write_bytes(blob.read_bytes())
    folder = tmp_path / "colibri" / "Quill-Q4.colibri"
    folder.mkdir(parents=True)
    (folder / "gguf.json").write_text(json.dumps({"format": identity.COLIBRI_FORMAT, "gguf": str(source), "parts": 1,
                                                  "size": source.stat().st_size}))
    settings = SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), ollama=SimpleNamespace(default_model="quill:q4"),
        engines=EnginesSettings(selector=True, calibration_idle_s=600),
        remote_models=SimpleNamespace(colibri=ColibriSettings(enabled=True, url="http://127.0.0.1:8788/v1",
                                                              model_path=str(folder)), vllm=VllmSettings()))

    class Ollama(LoadedModels):
        gpu = GpuCoordinator()

        async def show_model(self, model):
            return {"modelfile": f"FROM {blob}"} if model == "quill:q4" else {"modelfile": "FROM /none"}

    info = SimpleNamespace(name="quill:q4", source="ollama", size_bytes=blob.stat().st_size)
    services = SimpleNamespace(settings=settings, models=Models([info, SimpleNamespace(name="other:1b",
                                                                                         source="ollama")]),
                               ollama=Ollama(), llamacpp=Llama(), residency=Residency(),
                               scheduler=SimpleNamespace(running={}))
    selector = selector_of(services)

    async def healthy(url):
        return False

    selector.lifecycle.probe.healthy = healthy
    selector.lifecycle.plan = lambda engine, model_id="": (["coli"], None, {})
    clock, driver = Clock(), FakeDriver()
    probes: list = []

    async def gpu_probe():
        probes.append(1)
        return ""

    calibrator = Calibrator(services, selector, driver=driver, gpu_probe=gpu_probe, clock=clock)
    selector.calibrator = calibrator
    yield SimpleNamespace(services=services, selector=selector, calibrator=calibrator, driver=driver, clock=clock,
                          probes=probes, data=tmp_path / "data")
    routing.set_calibration(None)


def tick(world):
    return asyncio.run(world.calibrator.tick())


def measured_after_idle(world):
    assert tick(world) == "waiting for the GPU to stay free"
    world.clock.now += 601
    return tick(world)


# ------------------------------------------------------------------ when
def test_off_does_nothing(world):
    world.services.settings.engines.selector = False
    assert tick(world) == "off"
    world.services.settings.engines.selector, world.services.settings.engines.calibration = True, False
    world.clock.now += 10_000
    assert tick(world) == "off" and world.driver.calls == [] and not (world.data / FILE_NAME).exists()


def test_it_waits_for_the_gpu_to_stay_free(world):
    world.services.residency.idle = False
    assert tick(world) == "busy: CarlEgid is not idle (a chat turn ran recently)"
    world.services.residency.idle = True
    assert tick(world) == "waiting for the GPU to stay free"
    world.clock.now += 300
    assert tick(world) == "waiting for the GPU to stay free"
    world.services.ollama.gpu._exclusive_waiting = 1                 # a generation waits: the count starts again
    assert tick(world) == "busy: an image, video or music generation"
    world.services.ollama.gpu._exclusive_waiting = 0
    world.clock.now += 599
    assert tick(world) == "waiting for the GPU to stay free"
    assert world.driver.calls == [] and world.probes == []


def test_another_program_on_the_gpu_postpones_the_run(world):
    async def busy_gpu():
        return "another program uses the GPU (python, 5000 MB)"

    world.calibrator._gpu_probe = busy_gpu
    assert measured_after_idle(world) == "busy: another program uses the GPU (python, 5000 MB)"
    assert world.driver.calls == [] and world.calibrator._free_since is None


def test_another_programs_model_on_ollama_postpones_the_run_and_stays(world):
    ollama = world.services.ollama
    ollama.load("judge:7b", owner="other")              # another application keeps it warm on the same Ollama
    ollama.load("quill:q4")                             # CarlEgid's own, idle: it would move
    assert measured_after_idle(world) == "busy: another program's model judge:7b is loaded on Ollama (CarlEgid " \
                                         "never unloads it)"
    assert world.driver.calls == [] and world.calibrator._free_since is None and ollama.unloaded == []
    ollama.leaving("judge:7b")                          # it leaves by itself: the run may start
    assert measured_after_idle(world).startswith("measured: quill:q4")


def test_another_programs_model_found_by_a_measure_stops_the_run_without_a_result(world):
    world.driver.taken["llamacpp"] = "another program's model judge:7b is loaded on Ollama (CarlEgid never unloads it)"
    outcome = measured_after_idle(world)
    assert outcome == "stopped (another program's model judge:7b is loaded on Ollama (CarlEgid never unloads it)): " \
                      "quill:q4 on Ollama"
    assert [engine for engine, _ in world.driver.calls] == ["ollama", "llamacpp"]
    group = next(iter(world.calibrator.store.groups().values()))
    assert set(group["results"]) == {"ollama"} and world.calibrator._free_since is None


def test_the_gpus_utilisation_during_a_run_is_the_runs_own(world, monkeypatch):
    from engine.llm.residency import contention

    async def command(args):
        return "95" if any("utilization" in part for part in args) else ""

    monkeypatch.setattr(contention, "run_command", command)
    assert asyncio.run(foreign_gpu_use()) == "the GPU is 95% busy"
    assert asyncio.run(foreign_gpu_use(utilisation=False)) == ""
    plain = Calibrator(world.services, world.selector, driver=FakeDriver(), clock=world.clock)
    assert asyncio.run(plain._gpu_probe()) == "the GPU is 95% busy" and asyncio.run(plain._run_probe()) == ""


def test_a_scheduled_task_or_a_request_postpones_it(world):
    world.services.scheduler.running = {"j": SimpleNamespace(kind="task")}
    assert tick(world) == "busy: a scheduled task runs"
    world.services.scheduler.running = {"j": SimpleNamespace(kind="system")}
    world.services.llamacpp._active = 1
    assert tick(world) == "busy: llama-server answers a request"


# ------------------------------------------------------------------ what
def test_the_engines_of_the_same_weights_are_measured_todays_first(world):
    outcome = measured_after_idle(world)
    assert outcome == "measured: quill:q4 on Ollama, llama.cpp, colibrì"
    assert world.driver.calls == [("ollama", "quill:q4"), ("llamacpp", "quill:q4"), ("colibri", "Quill-Q4@colibri")]
    assert world.driver.cleaned == ["ollama", "llamacpp", "colibri"] and world.probes == [1]
    data = json.loads((world.data / FILE_NAME).read_text())
    assert data["version"] == VERSION and len(data["groups"]) == 1
    group = next(iter(data["groups"].values()))
    assert group["model"] == "quill:q4" and group["today"] == "ollama" and set(group["results"]) == set(SPEEDS)
    assert all(row["machine"] and row["build"] == "b1" and row["measured_at"] for row in group["results"].values())
    assert world.selector.preferences.get(None, "quill:q4") == "auto"           # nothing changed by itself
    assert not routing.calibrated()


def test_a_server_the_owner_did_not_configure_is_never_measured(world):
    world.selector.lifecycle.plan = lambda engine, model_id="": "no model to start colibrì with"
    measured_after_idle(world)
    assert [engine for engine, _ in world.driver.calls] == ["ollama", "llamacpp"]


def test_a_model_of_one_engine_is_not_measured(world):
    world.services.llamacpp.binary = lambda: None
    world.services.settings.remote_models.colibri.enabled = False
    assert measured_after_idle(world) == "nothing to measure" and world.driver.calls == []


def test_fresh_measures_are_never_taken_again_stale_ones_are(world):
    measured_after_idle(world)
    world.clock.now += 601
    assert tick(world) == "nothing to measure"
    world.driver.builds["colibri"] = "b2"                             # a new colibrì
    world.calibrator._plan = None
    world.clock.now += 601
    assert tick(world).startswith("measured") and world.driver.calls[-1][0] == "colibri"
    assert len(world.driver.calls) == 4
    world.clock.now += 31 * 86400                                    # engines.calibration_max_age_days
    world.calibrator._plan = None
    tick(world)
    assert len(world.driver.calls) == 7


def test_a_failed_engine_is_tried_again_after_a_day(world):
    world.driver.speeds["colibri"] = None
    measured_after_idle(world)
    world.calibrator._plan = None
    world.clock.now += 3600
    assert tick(world) == "nothing to measure"
    world.calibrator._plan = None
    world.clock.now += 86400
    tick(world)
    assert world.driver.calls[-1][0] == "colibri" and len(world.driver.calls) == 4


def test_a_failed_attempt_keeps_the_last_valid_measure_in_use(world):
    measured_after_idle(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    world.driver.speeds["colibri"], world.driver.builds["colibri"] = None, "b2"     # a new colibrì that fails
    world.calibrator._plan = None
    world.clock.now += 601
    assert tick(world).startswith("measured") and world.driver.calls[-1][0] == "colibri"
    key = next(iter(world.calibrator.store.groups()))
    assert world.calibrator.store.result(key, "colibri").decode_tps == 70.0       # the last valid one stays
    [failed] = world.calibrator.status()["failed"]
    assert failed["engine"] == "colibri" and failed["reason"] == "runtime_error" and failed["error"] == "would not start"
    assert routing.calibrated()
    world.calibrator._plan = None
    world.clock.now += 3600
    assert tick(world) == "nothing to measure"                                   # tried again only after a day


def test_a_one_sample_measure_of_before_is_measured_again_and_used_meanwhile(world):
    measured_after_idle(world)
    path = world.data / FILE_NAME
    data = json.loads(path.read_text())
    for group in data["groups"].values():
        group.pop("valid", None)
        for raw in group["results"].values():
            for name in ("method", "cold", "warm", "outcomes", "conditions", "reason"):
                raw.pop(name)
    path.write_text(json.dumps(data))
    key = next(iter(data["groups"]))
    assert world.calibrator.store.result(key, "ollama").method == 0
    world.calibrator._plan = None
    world.clock.now += 601
    assert tick(world) == "measured: quill:q4 on Ollama, llama.cpp, colibrì"
    assert world.calibrator.store.result(key, "ollama").method == METHOD


def test_this_machines_own_last_valid_measures_come_back(world):
    measured_after_idle(world)
    store, machine = world.calibrator.store, world.calibrator._machine
    key = next(iter(store.groups()))
    store.put_result(key, Result(engine="colibri", target="Quill-Q4@colibri", ok=True, machine="other-pc", build="b1",
                                 measured_at=world.clock.now + 1, ttft_s=0.3, decode_tps=10.0))
    assert store.result(key, "colibri").machine == "other-pc"
    world.calibrator._machine = ""
    asyncio.run(world.calibrator._machine_key())
    assert store.result(key, "colibri").machine == machine and store.result(key, "colibri").decode_tps == 70.0


# ------------------------------------------------------------------ proposals
def test_a_faster_engine_is_proposed_and_accepted_only_by_the_owner(world):
    measured_after_idle(world)
    calibrator = world.calibrator
    [proposal] = calibrator.listing()
    assert proposal["engine"] == "colibri" and proposal["status"] == OPEN and proposal["model"] == "quill:q4"
    assert proposal["gain"]["decode_pct"] == pytest.approx(40.0) and not routing.calibrated()
    decided = asyncio.run(calibrator.decide(proposal["id"], True, None))
    assert decided["status"] == ACCEPTED and decided["decided_by"] == LOCAL_USER
    assert world.selector.preferences.get(None, "quill:q4") == "colibri"
    assert routing.calibrated() and routing.covers("quill:q4") and routing.covers("Quill-Q4@colibri")
    context = routing.ChoiceContext(model="quill:q4", kind="ollama", today="ollama", options=("ollama", "colibri"),
                                    loaded_engine="colibri")
    assert routing.choose_engine("quill:q4", context).engine == "colibri"       # another user on "auto"
    with pytest.raises(ValueError):
        asyncio.run(calibrator.decide(proposal["id"], False, None))
    with pytest.raises(KeyError):
        asyncio.run(calibrator.decide("nope", True, None))


def test_a_dismissed_proposal_comes_back_only_with_a_new_build(world):
    measured_after_idle(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], False, "owner"))
    assert world.selector.preferences.get("owner", "quill:q4") == "auto" and not routing.calibrated()
    world.clock.now += 31 * 86400
    world.calibrator._plan = None
    tick(world)
    assert [p["status"] for p in world.calibrator.listing()] == [DISMISSED]
    world.driver.builds["colibri"] = "b2"
    world.calibrator._plan = None
    world.clock.now += 601
    tick(world)
    assert [p["status"] for p in world.calibrator.listing()] == [OPEN, DISMISSED]


def test_an_accepted_engine_measured_slower_is_no_longer_used_by_auto(world):
    measured_after_idle(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    world.driver.speeds["colibri"] = 45.0
    world.clock.now += 31 * 86400
    world.calibrator._plan = None
    tick(world)
    [accepted] = world.calibrator.listing()
    assert accepted["status"] == ACCEPTED and accepted["still_faster"] is False
    context = routing.ChoiceContext(model="quill:q4", kind="ollama", today="ollama", options=("ollama", "colibri"),
                                    loaded_engine="colibri")
    assert routing.choose_engine("quill:q4", context).engine == "ollama"


def _accepted_then_updated(world, speed):
    """colibrì proposed and accepted by the owner, then updated (another build) and measured again at `speed`."""
    measured_after_idle(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    world.driver.speeds["colibri"], world.driver.builds["colibri"] = speed, "b2"
    world.calibrator._plan = None
    world.clock.now += 601
    assert tick(world) == "measured: quill:q4 on colibrì"
    return proposal


def test_an_accepted_engine_measured_clearly_slower_is_proposed_back(world):
    accepted = _accepted_then_updated(world, 40.0)
    back, before = world.calibrator.listing()
    assert back["status"] == OPEN and back["engine"] == "ollama" and back["today"] == "colibri"
    assert back["replaces"] == accepted["id"] and back["measured"]["colibri"]["build"] == "b2"
    assert before["id"] == accepted["id"] and before["status"] == ACCEPTED and before["still_faster"] is False
    assert world.selector.preferences.get(None, "quill:q4") == "colibri"          # nothing changed by itself
    asyncio.run(world.calibrator.decide(back["id"], True, None))
    assert world.selector.preferences.get(None, "quill:q4") == "ollama"
    world.clock.now += 31 * 86400                                               # measured again: nothing new
    world.calibrator._plan = None
    tick(world)
    assert [p["status"] for p in world.calibrator.listing()] == [ACCEPTED, ACCEPTED]


def test_no_proposal_back_once_the_owner_chose_otherwise(world):
    _accepted_then_updated(world, 40.0)
    assert len(world.calibrator.listing()) == 2                                 # the proposal back
    world.selector.preferences.set(None, "quill:q4", "auto")                    # auto drops a slower engine itself
    world.calibrator._plan = None
    world.clock.now += 31 * 86400
    tick(world)
    [accepted] = world.calibrator.listing()
    assert accepted["status"] == ACCEPTED and accepted["still_faster"] is False


def test_an_open_proposal_no_longer_holding_is_withdrawn(world):
    measured_after_idle(world)
    assert len(world.calibrator.listing()) == 1
    world.driver.speeds["colibri"] = 52.0
    world.clock.now += 31 * 86400
    world.calibrator._plan = None
    tick(world)
    assert world.calibrator.listing() == []


# ------------------------------------------------------------------ never in the way
async def _run_until_stopped(world, stop):
    world.driver.gate = asyncio.Event()
    world.calibrator._free_since = world.clock.now - 10_000
    run = asyncio.create_task(world.calibrator.tick())
    for _ in range(100):
        await asyncio.sleep(0.01)
        if world.driver.calls:
            break
    assert world.services.ollama.gpu.background_holders == [LEASE]
    await stop()
    outcome = await asyncio.wait_for(run, timeout=5)
    return outcome


def test_a_turn_stops_the_run_which_cleans_up(world):
    async def turn():
        world.services.residency.turn_active = True

    outcome = asyncio.run(_run_until_stopped(world, turn))
    assert outcome == "stopped (a chat turn runs): quill:q4 on no engine"
    assert world.driver.cleaned == ["ollama"] and world.services.ollama.gpu.background_holders == []
    group = next(iter(world.calibrator.store.groups().values()))
    assert group["results"] == {} and world.calibrator._free_since is None


def test_another_programs_model_loaded_during_a_run_stops_it(world):
    async def judge():
        world.services.ollama.load("quill:q4", owner="other")    # the model measured: the run's own, not a reason
        world.services.ollama.load("judge:7b", owner="other")
        world.clock.now += 10                                    # the watchdog's look at the other programs

    outcome = asyncio.run(_run_until_stopped(world, judge))
    assert outcome == "stopped (another program's model judge:7b is loaded on Ollama (CarlEgid never unloads it)): " \
                      "quill:q4 on no engine"
    assert world.driver.cleaned == ["ollama"] and world.services.ollama.unloaded == []


def test_a_generation_preempts_the_run_through_its_lease(world):
    async def generation():
        assert await world.services.ollama.gpu.preempt_background("a generation needs the whole GPU")

    outcome = asyncio.run(_run_until_stopped(world, generation))
    assert outcome.startswith("stopped (a generation needs the whole GPU)")
    assert world.driver.cleaned == ["ollama"]


def test_what_was_measured_before_a_stop_is_kept(world):
    async def scenario():
        world.driver.gate, world.driver.hold = asyncio.Event(), {"llamacpp"}
        world.calibrator._free_since = world.clock.now - 10_000
        run = asyncio.create_task(world.calibrator.tick())
        while len(world.driver.calls) < 2:
            await asyncio.sleep(0.01)
        world.services.residency.turn_active = True
        return await asyncio.wait_for(run, timeout=5)

    outcome = asyncio.run(scenario())
    assert outcome.startswith("stopped (a chat turn runs): quill:q4 on Ollama")
    group = next(iter(world.calibrator.store.groups().values()))
    assert set(group["results"]) == {"ollama"}


def test_shutdown_stops_a_run(world):
    async def scenario():
        world.driver.gate = asyncio.Event()
        world.calibrator._free_since = world.clock.now - 10_000
        run = asyncio.create_task(world.calibrator.tick())
        while not world.driver.calls:
            await asyncio.sleep(0.01)
        await world.selector.shutdown()
        return await asyncio.wait_for(run, timeout=5)

    world.selector.lifecycle.shutdown = _nothing
    assert asyncio.run(scenario()).startswith("stopped (the engine stops)")
    assert world.driver.cleaned == ["ollama"]


async def _nothing():
    return None


# ------------------------------------------------------------------ the file and the wiring
def test_a_newer_calibration_file_stops_the_calibration(world):
    world.data.mkdir(parents=True)
    path = world.data / FILE_NAME
    path.write_text(json.dumps({"version": VERSION + 5, "groups": {}}))
    assert "newer CarlEgid" in tick(world)
    assert world.driver.calls == [] and json.loads(path.read_text())["version"] == VERSION + 5


def test_the_stored_accepted_proposals_are_installed_at_the_first_tick(world):
    measured_after_idle(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    routing.set_calibration(None)
    fresh = Calibrator(world.services, world.selector, driver=FakeDriver(), clock=world.clock)
    world.services.residency.idle = False
    asyncio.run(fresh.tick())
    assert routing.covers("quill:q4")


def test_calibrator_of_is_made_once(world):
    world.selector.calibrator = None
    made = calibrator_of(world.services)
    assert calibrator_of(world.services) is made and made.status()["enabled"]


def test_weights_key_is_the_same_for_the_same_bytes(tmp_path):
    first, second = tmp_path / "a.gguf", tmp_path / "b.gguf"
    first.write_bytes(b"x" * 3000)
    second.write_bytes(b"x" * 3000)
    keys = {weights_key(identity.weights_of_file(path)) for path in (first, second)}
    assert len(keys) == 1 and next(iter(keys)).startswith("gguf-3000-")
