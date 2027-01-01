"""
How one engine is measured (engine/llm/engines/calibration_driver.py) with fakes (no model, no server, no GPU): the
engine made cold (only CarlEgid's own Ollama models unloaded: another program's model on the GPU stops the measure
with GpuTaken, nothing unloaded), the turn's binding while the requests run, the speeds from the streamed tokens, an
answer of another program than the engine measured is a failed result (never the same program measured twice), and
what the measure started stopped afterwards: the colibrì server it started (never one already running), the
llama-server it started, the Ollama model it loaded while still CarlEgid's; a failed start or request is a failed
result, never an exception.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.engines import turn_route
from engine.llm.engines.calibration_driver import COLD_TOKENS, NUM_PREDICT, EngineDriver, GpuTaken, summarise
from engine.llm.engines.calibration_probe import METHOD, Probe
from engine.llm.engines.calibration_prompts import KINDS
from engine.llm.engines.lifecycle import Outcome
from tests.support.ollama_owner_fakes import LoadedModels


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Ollama(LoadedModels):
    """chat_stream answers `tokens` tokens: the first after `ttft` seconds, then one every `step` seconds; an Ollama
    model's request loads it as CarlEgid's (served_by: "" = Ollama, "llamacpp" when bound to it, or `answered_by`)."""

    def __init__(self, clock, tokens=NUM_PREDICT, ttft=0.3, step=0.02):
        super().__init__()
        self.clock, self.tokens, self.ttft, self.step = clock, tokens, ttft, step
        self.requests, self.fail, self.answered_by, self.served_by = [], None, None, {}
        self.routes: list = []

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append((model, options["num_predict"]))
        engine = turn_route.current(model)
        self.routes.append(engine)
        if self.fail:
            raise self.fail
        served = self.answered_by if self.answered_by is not None else ("llamacpp" if engine == "llamacpp" else "")
        if not served and "@" not in model:
            self.load(model)                             # CarlEgid's request: Ollama holds the model now
        self.served_by[model] = served
        count = min(self.tokens, options["num_predict"])
        for index in range(count):
            self.clock.now += self.ttft if index == 0 else self.step
            yield {"message": {"content": "x"}, "done": False}
        yield {"message": {"content": ""}, "done": True, "eval_count": count, "prompt_eval_count": 250}


class Llama:
    def __init__(self, running=False):
        self._server = object() if running else None
        self.routed, self.yielded = False, []

    def route_turns(self):
        self.routed = True

    async def yield_to_chat(self, model, idle_s):
        self.yielded.append(model)
        self._server = None

    def binary(self):
        return None


class Lifecycle:
    def __init__(self, outcome):
        self.outcome, self.ensured, self.stopped = outcome, [], []

    async def ensure(self, engine, model_id=""):
        self.ensured.append((engine, model_id))
        return self.outcome

    async def stop(self, engine):
        self.stopped.append(engine)
        return Outcome(True, engine)

    async def release(self, engine):                     # a colibrì cannot unload: stopped (lifecycle.release)
        return await self.stop(engine)

    def config(self, engine):
        return SimpleNamespace(start_command="coli serve {model_path}", model_path="/m", url="http://127.0.0.1:8788/v1")


class Remote:
    endpoints = {"colibri": object()}

    def __init__(self):
        self.probed = []

    async def probe(self, name):
        self.probed.append(name)


def driver(clock, *, ollama=None, llama=None, outcome=None, remote=True, repeats=1, cold_runs=1):
    """One load and one round of the prompts unless asked (engines.calibration_cold_runs / calibration_repeats)."""
    settings = SimpleNamespace(engines=SimpleNamespace(calibration_repeats=repeats, calibration_cold_runs=cold_runs))
    services = SimpleNamespace(ollama=ollama or Ollama(clock), llamacpp=llama, models=SimpleNamespace(
        sync_extra=lambda: None), remote_models=Remote() if remote else None, settings=settings)
    selector = SimpleNamespace(lifecycle=Lifecycle(outcome or Outcome(True, "colibri", started=True)))
    return EngineDriver(services, selector, clock=clock), services, selector


def test_summarise_takes_medians_and_the_longest_prompt():
    warm = [Probe("ok", "short", ttft_s=0.2, decode_s=1.0, eval_tokens=51, prompt_tokens=20),
            Probe("ok", "code", ttft_s=0.4, decode_s=2.0, eval_tokens=81, prompt_tokens=30),
            Probe("ok", "long", ttft_s=0.8, decode_s=1.0, eval_tokens=41, prompt_tokens=400)]
    cold = [Probe("ok", "warm-up 1", first_s=2.9, ttft_s=2.9, decode_s=1.0, eval_tokens=32)]
    result = summarise("ollama", "m", cold, warm, [3.0])
    assert result.ok and result.ttft_s == 0.4 and result.decode_tps == 40.0 and result.method == METHOD
    assert result.prompt_tps == pytest.approx(500.0) and result.load_s == 3.0 and len(result.samples) == 4
    assert result.warm["decode_tps"]["n"] == 3 and result.cold["load_s"] == {"median": 3.0, "p95": 3.0, "n": 1}
    few = summarise("ollama", "m", cold, [Probe("too_few_tokens", "short", ttft_s=0.2, eval_tokens=1)], [1.0])
    assert not few.ok and few.reason == "too_few_tokens" and few.outcomes == {"ok": 1, "too_few_tokens": 1}


def test_a_colibri_server_started_for_the_measure_is_stopped_after_it():
    clock = Clock()
    measuring, services, selector = driver(clock)
    result = asyncio.run(measuring.measure("colibri", "Quill@colibri"))
    assert result.ok and result.decode_tps == pytest.approx(1 / 0.02) and result.ttft_s == pytest.approx(0.3)
    assert selector.lifecycle.ensured == [("colibri", "Quill")] and selector.lifecycle.stopped == ["colibri"]
    assert services.remote_models.probed == ["colibri"] and services.ollama.unloaded == []
    assert services.ollama.requests[0] == ("Quill@colibri", COLD_TOKENS) and len(services.ollama.requests) == 1 + len(KINDS)


def test_a_server_already_running_is_used_and_left_running():
    clock = Clock()
    measuring, _, selector = driver(clock, outcome=Outcome(True, "colibri", started=False))
    assert asyncio.run(measuring.measure("colibri", "Quill@colibri")).ok
    assert selector.lifecycle.stopped == []


def test_a_server_that_cannot_start_is_a_failed_result():
    clock = Clock()
    measuring, services, selector = driver(clock, outcome=Outcome(False, "colibri", "no model to start it with"))
    result = asyncio.run(measuring.measure("colibri", "Quill@colibri"))
    assert not result.ok and result.error == "no model to start it with"
    assert services.ollama.requests == [] and selector.lifecycle.stopped == []


def test_ollama_is_measured_cold_bound_for_the_measure_and_unloaded_after_it():
    clock = Clock()
    llama, ollama = Llama(running=True), Ollama(clock)
    ollama.load("other:1b")                              # CarlEgid's own idle model: moved for the cold start
    measuring, services, _ = driver(clock, ollama=ollama, llama=llama)
    result = asyncio.run(measuring.measure("ollama", "quill:q4"))
    assert result.ok and ollama.unloaded == ["other:1b", "quill:q4"] and ollama.ps == {}
    assert set(ollama.routes) == {"ollama"} and llama.routed and llama.yielded == ["\x00engine-calibration"]
    assert turn_route.current("quill:q4") is None


def test_a_model_loaded_before_stays_loaded():
    clock = Clock()
    ollama = Ollama(clock)
    ollama.load("quill:q4")
    measuring, services, _ = driver(clock, ollama=ollama)
    assert asyncio.run(measuring.measure("ollama", "quill:q4")).ok
    assert ollama.unloaded == ["quill:q4"] and "quill:q4" in ollama.ps       # cold for the measure, loaded after it


@pytest.mark.parametrize("engine, target", [("ollama", "quill:q4"), ("llamacpp", "quill:q4"),
                                            ("colibri", "Quill@colibri")])
def test_another_programs_model_is_never_unloaded_and_nothing_is_measured(engine, target):
    clock = Clock()
    ollama = Ollama(clock)
    ollama.load("judge:7b", owner="other")               # another application keeps it warm on the same Ollama
    ollama.load("quill:q4")
    measuring, services, selector = driver(clock, ollama=ollama, llama=Llama())
    with pytest.raises(GpuTaken, match="another program's model judge:7b"):
        asyncio.run(measuring.measure(engine, target))
    assert ollama.unloaded == [] and ollama.requests == [] and selector.lifecycle.ensured == []
    assert turn_route.current(target) is None and set(ollama.ps) == {"judge:7b", "quill:q4"}


def test_the_target_another_program_used_meanwhile_stays_loaded():
    clock = Clock()
    ollama = Ollama(clock)
    stream = ollama.chat_stream

    async def shared(model, messages, tools=None, think=None, options=None):
        async for chunk in stream(model, messages, tools, think, options):
            yield chunk
        ollama.load(model, owner="after")                # another program's request after CarlEgid's

    ollama.chat_stream = shared
    measuring, _, _ = driver(clock, ollama=ollama)
    assert asyncio.run(measuring.measure("ollama", "quill:q4")).ok
    assert ollama.unloaded == [] and "quill:q4" in ollama.ps


def test_a_model_in_ram_or_leaving_is_no_reason_to_wait():
    clock = Clock()
    ollama = Ollama(clock)
    ollama.load("embed:small", owner="other", vram=False)
    ollama.load("old:1b", owner="other")
    ollama.leaving("old:1b")
    measuring, _, _ = driver(clock, ollama=ollama)
    assert asyncio.run(measuring.measure("ollama", "quill:q4")).ok
    assert ollama.unloaded == ["quill:q4"] and set(ollama.ps) == {"embed:small", "old:1b"}


@pytest.mark.parametrize("engine, answered_by, error", [
    ("llamacpp", "", "Ollama answered, not llama.cpp"),            # llama-server fell back to Ollama
    ("ollama", "llamacpp", "llama.cpp answered, not Ollama"),      # a YaRN / local model: llama-server always
])
def test_an_answer_of_another_engine_is_never_measured_as_this_one(engine, answered_by, error):
    clock = Clock()
    ollama = Ollama(clock)
    ollama.answered_by = answered_by
    measuring, _, _ = driver(clock, ollama=ollama, llama=Llama())
    result = asyncio.run(measuring.measure(engine, "quill:q4"))
    assert not result.ok and error in result.error and len(ollama.requests) == 1     # the warm-up told it


def test_llamacpp_started_for_the_measure_is_stopped_after_it():
    clock = Clock()
    llama = Llama(running=False)
    ollama = Ollama(clock)
    measuring, services, _ = driver(clock, ollama=ollama, llama=llama)

    async def stream(model, messages, tools=None, think=None, options=None):
        llama._server = object()                         # the request started llama-server
        async for chunk in Ollama.chat_stream(ollama, model, messages, tools, think, options):
            yield chunk

    services.ollama.chat_stream = stream
    assert asyncio.run(measuring.measure("llamacpp", "quill:q4")).ok
    assert set(ollama.routes) == {"llamacpp"} and llama.yielded == ["\x00engine-calibration"]


def test_llamacpp_without_its_backend_is_a_failed_result():
    clock = Clock()
    measuring, services, _ = driver(clock)
    result = asyncio.run(measuring.measure("llamacpp", "quill:q4"))
    assert not result.ok and "not part of this profile" in result.error and services.ollama.requests == []


def test_a_failed_request_is_a_failed_result_and_still_cleans_up():
    clock = Clock()
    ollama = Ollama(clock)
    ollama.fail = RuntimeError("model crashed")
    measuring, _, selector = driver(clock, ollama=ollama)
    result = asyncio.run(measuring.measure("colibri", "Quill@colibri"))
    assert not result.ok and "model crashed" in result.error and selector.lifecycle.stopped == ["colibri"]


def test_a_cancelled_measure_cleans_up():
    clock = Clock()
    measuring, services, selector = driver(clock)
    gate = asyncio.Event()

    async def stream(model, messages, tools=None, think=None, options=None):
        await gate.wait()
        yield {"done": True}

    services.ollama.chat_stream = stream

    async def scenario():
        task = asyncio.create_task(measuring.measure("colibri", "Quill@colibri"))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert selector.lifecycle.stopped == ["colibri"]


def test_builds():
    clock = Clock()
    measuring, services, _ = driver(clock, llama=Llama())
    first = asyncio.run(measuring.build("colibri"))
    assert len(first) == 16 and asyncio.run(measuring.build("llamacpp")) == ""
    services.ollama._base_url = ""
    assert asyncio.run(measuring.build("ollama")) == ""


class StrataLifecycle(Lifecycle):
    """A Strata of CarlEgid's: released (unloaded) after a measure, never stopped."""

    def __init__(self, outcome):
        super().__init__(outcome)
        self.released = []

    async def release(self, engine):
        self.released.append(engine)
        return Outcome(True, engine)


def strata_driver(clock, outcome):
    services = SimpleNamespace(ollama=Ollama(clock), llamacpp=None, models=SimpleNamespace(sync_extra=lambda: None),
                               remote_models=SimpleNamespace(endpoints={"strata": object()},
                                                             probe=Remote().probe),
                               settings=SimpleNamespace(engines=SimpleNamespace(calibration_cold_runs=1)))
    config = SimpleNamespace(exe="component:strata-inkling", cwd="/home/u/strata/terminal/0.1.78")
    selector = SimpleNamespace(lifecycle=StrataLifecycle(outcome), strata_configs=lambda: [config])
    return EngineDriver(services, selector, clock=clock), selector


@pytest.mark.parametrize("outcome, released", [
    (Outcome(True, "strata", started=True, cold=True), ["strata"]),     # started for the measure
    (Outcome(True, "strata", cold=True), ["strata"]),                   # woken from unloaded: unloaded again
    (Outcome(True, "strata"), []),                                      # loaded already: left as it was
])
def test_a_strata_the_measure_loaded_is_unloaded_after_it_never_stopped(outcome, released):
    measuring, selector = strata_driver(Clock(), outcome)
    result = asyncio.run(measuring.measure("strata", "inkling-2-mini-sq-10@strata"))
    assert result.ok and selector.lifecycle.ensured == [("strata", "inkling-2-mini-sq-10")]
    assert selector.lifecycle.released == released and selector.lifecycle.stopped == []


def test_a_strata_build_names_its_terminal_and_its_installed_engines(monkeypatch):
    from engine.llm.engines import identity

    measuring, selector = strata_driver(Clock(), Outcome(True, "strata"))
    monkeypatch.setattr(identity, "strata_engine_versions", lambda: ["shapes/inkling2/engine/0.1.73-linux"])
    first = asyncio.run(measuring.build("strata"))
    monkeypatch.setattr(identity, "strata_engine_versions", lambda: ["shapes/inkling2/engine/0.1.74-linux"])
    newer = asyncio.run(measuring.build("strata"))
    selector.strata_configs()[0].cwd = "/home/u/strata/terminal/0.1.79"
    terminal = asyncio.run(measuring.build("strata"))
    assert len({first, newer, terminal}) == 3 and all(len(build) == 16 for build in (first, newer, terminal))
