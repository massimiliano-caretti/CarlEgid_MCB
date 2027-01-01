"""
A calibration that cannot lie (RT-4: engine/llm/engines/calibration_probe.py, calibration_driver.py,
calibration_store.py) with fakes, for every engine the calibration drives (Ollama, llama.cpp, colibrì, Strata; vLLM is
never in a group): no GPU, no model, no server, no network.

Each request is told apart (ok, empty, EOS / special token only, too few tokens, runtime error, timeout, out of memory);
an EOS-only warm-up (the false failures seen with Inkling) is asked again with another prompt and the engine is
measured; repeated rounds give medians and p95, cold apart from warm, so one slow outlier moves the p95 and never the
median the selector reads; a runtime error is a failed attempt that never replaces the last valid measure (per engine,
model and machine), and an older CarlEgid's failed result written over a valid one is put right by the migration.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.llm.engines import turn_route
from engine.llm.engines import calibration_probe as probes
from engine.llm.engines.calibration_driver import COLD_TOKENS, WARM_UPS, EngineDriver
from engine.llm.engines.calibration_prompts import KINDS
from engine.llm.engines.calibration_store import CalibrationStore, Result, migrate
from engine.llm.engines.lifecycle import Outcome
from engine.llm.engines.proposals import faster
from tests.support.ollama_owner_fakes import LoadedModels

TARGETS = {"ollama": "quill:q4", "llamacpp": "quill:q4", "colibri": "Quill@colibri",
           "strata": "inkling-2-mini@strata"}
ENGINES = list(TARGETS)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Scripted(LoadedModels):
    """chat_stream answers each request by `script(index, text)` -> ("text", tokens, step_s[, extra first-token s]) |
    ("eos",) | ("empty",) | an exception to raise; the first piece after `ttft` seconds (plus `load_s` for the first
    request after a load); a request bound to llama.cpp starts the fake llama-server."""

    def __init__(self, clock, script=None, ttft=0.3, step=0.02, load_s=4.0):
        super().__init__()
        self.clock, self.ttft, self.step, self.load_s = clock, ttft, step, load_s
        self.script = script or (lambda index, text: ("text", 64, step))
        self.texts: list[str] = []
        self.served_by: dict = {}
        self.cold, self.llama = True, None

    async def unload_model(self, name):
        self.cold = True
        await super().unload_model(name)

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        text = messages[-1]["content"]
        self.texts.append(text)
        engine = turn_route.current(model)
        self.served_by[model] = "llamacpp" if engine == "llamacpp" else ""
        if engine == "llamacpp" and self.llama is not None:
            self.llama._server = object()
        if not self.served_by[model] and "@" not in model:
            self.load(model)
        plan = self.script(len(self.texts) - 1, text)
        if isinstance(plan, BaseException):
            raise plan
        self.clock.now += self.ttft + (self.load_s if self.cold else 0.0)
        self.cold = False
        if plan[0] == "eos":
            yield {"message": {"content": "<|im_end|>"}, "done": False}
            yield {"message": {"content": ""}, "done": True, "eval_count": 1, "prompt_eval_count": 12}
            return
        if plan[0] == "empty":
            yield {"message": {"content": ""}, "done": True, "eval_count": 0, "prompt_eval_count": 12}
            return
        _, tokens, step, *extra = plan
        self.clock.now += extra[0] if extra else 0.0
        count = min(tokens, options["num_predict"])
        for index in range(count):
            self.clock.now += 0.0 if index == 0 else step
            yield {"message": {"content": "w "}, "done": False}
        yield {"message": {"content": ""}, "done": True, "eval_count": count, "prompt_eval_count": 250}


class Llama:
    def __init__(self, ollama):
        self._server, self.ollama = None, ollama

    def route_turns(self):
        pass

    async def yield_to_chat(self, model, idle_s):
        self._server, self.ollama.cold = None, True

    def binary(self):
        return None


class Lifecycle:
    def __init__(self, ollama):
        self.ollama, self.ensured, self.released = ollama, [], []

    async def ensure(self, engine, model_id=""):
        self.ensured.append(engine)
        return Outcome(True, engine, started=True)

    async def release(self, engine):
        self.released.append(engine)
        self.ollama.cold = True
        return Outcome(True, engine)

    def config(self, engine):
        return SimpleNamespace(start_command="serve", model_path="/m", url="http://127.0.0.1:1/v1")


def make(engine, script=None, *, repeats=3, cold_runs=2, clock=None):
    clock = clock or Clock()
    ollama = Scripted(clock, script)
    planner = SimpleNamespace(gpu=lambda fresh=False: _gpu())
    ollama.llama = Llama(ollama)
    services = SimpleNamespace(
        ollama=ollama, llamacpp=ollama.llama, models=SimpleNamespace(sync_extra=lambda: None), memory_planner=planner,
        remote_models=SimpleNamespace(endpoints={"colibri": object(), "strata": object()}, probe=_probe),
        settings=SimpleNamespace(ollama=SimpleNamespace(num_ctx=16384), engines=SimpleNamespace(
            calibration_repeats=repeats, calibration_cold_runs=cold_runs)))
    selector = SimpleNamespace(lifecycle=Lifecycle(ollama), strata_configs=lambda: [])
    return EngineDriver(services, selector, clock=clock), ollama, selector


async def _gpu():
    return SimpleNamespace(available=True, free_mb=7000, total_mb=8192)


async def _probe(name):
    return None


def measure(engine, script=None, **kwargs):
    driver, ollama, selector = make(engine, script, **kwargs)
    return asyncio.run(driver.measure(engine, TARGETS[engine])), ollama, selector


# ---------------------------------------------------------------------------------------------- the outcomes
@pytest.mark.parametrize("text, chunks, eval_count, outcome", [
    ("Hello there, a full answer", 20, 20, probes.OK),
    ("Hi", 2, 2, probes.FEW),
    ("", 0, 0, probes.EMPTY),
    ("  \n", 2, 2, probes.EMPTY),
    ("<|im_end|>", 1, 1, probes.EOS),
    ("</s>", 1, 1, probes.EOS),
    ("<end_of_turn>", 1, 1, probes.EOS),
    ("", 0, 1, probes.EOS),                                  # a token counted that wrote nothing: its EOS
])
def test_each_answer_is_told_apart(text, chunks, eval_count, outcome):
    assert probes.classify_answer(text, chunks, eval_count) == outcome


@pytest.mark.parametrize("exc, outcome", [
    (TimeoutError(), probes.TIMEOUT), (asyncio.TimeoutError(), probes.TIMEOUT),
    (type("ReadTimeout", (Exception,), {})("read"), probes.TIMEOUT),
    (RuntimeError("CUDA error: out of memory"), probes.OOM), (RuntimeError("cudaMalloc failed"), probes.OOM),
    (RuntimeError("model crashed"), probes.ERROR),
])
def test_each_error_is_told_apart(exc, outcome):
    assert probes.classify_error(exc) == outcome


def test_median_and_p95():
    assert probes.spread([10, 11, 12, 13, 1000]) == {"median": 12.0, "p95": 802.6, "n": 5}
    assert probes.spread([5.0]) == {"median": 5.0, "p95": 5.0, "n": 1}
    assert probes.spread([0, 0.0]) is None and probes.percentile([], 0.95) == 0.0


# ---------------------------------------------------------------------------------------------- every engine
@pytest.mark.parametrize("engine", ENGINES)
def test_repeated_measures_keep_cold_and_warm_apart(engine):
    result, ollama, _ = measure(engine)
    assert result.ok and result.method == probes.METHOD and result.reason == ""
    assert result.warm["decode_tps"]["n"] == 3 * len(KINDS) and result.cold["load_s"]["n"] == 2
    assert result.decode_tps == pytest.approx(1 / 0.02) and result.ttft_s == pytest.approx(0.3)
    assert result.load_s == pytest.approx(4.3) and result.cold["ttft_s"]["median"] == pytest.approx(4.3)
    assert result.outcomes == {"ok": 2 + 3 * len(KINDS)}
    assert ollama.texts[0] == WARM_UPS[0] and len(set(ollama.texts[1:1 + 3 * len(KINDS)])) == 3 * len(KINDS)
    conditions = result.conditions                           # each round's prompts are its own: no prompt cache
    assert conditions["context"] == 16384 and conditions["free_vram_mb"] == 7000 and len(conditions["fingerprint"]) == 12
    assert isinstance(conditions["resident"], list)


@pytest.mark.parametrize("engine", ENGINES)
def test_an_eos_only_warm_up_is_asked_again_and_the_engine_measured(engine):
    def inkling(index, text):
        return ("eos",) if text == WARM_UPS[0] else ("text", 64, 0.02)

    result, ollama, _ = measure(engine, inkling, cold_runs=1)
    assert result.ok and ollama.texts[:2] == list(WARM_UPS[:2])
    assert result.outcomes == {"eos_or_special_only": 1, "ok": 1 + 3 * len(KINDS)}
    assert result.load_s == pytest.approx(4.3)               # the load: to the engine's first answer, EOS or not


@pytest.mark.parametrize("engine", ENGINES)
def test_an_engine_that_only_ends_at_once_is_a_failed_attempt_with_its_reason(engine):
    result, ollama, _ = measure(engine, lambda index, text: ("eos",), cold_runs=1)
    assert not result.ok and result.reason == probes.EOS and "ended its answers at once" in result.error
    assert ollama.texts == list(WARM_UPS)


@pytest.mark.parametrize("engine", ENGINES)
def test_a_single_slow_outlier_moves_the_p95_never_the_median(engine):
    steady, _, _ = measure(engine)
    noisy, _, _ = measure(engine, lambda index, text: ("text", 64, 0.2, 3.0) if index == 4 else ("text", 64, 0.02))
    assert noisy.ok and noisy.decode_tps == steady.decode_tps and noisy.ttft_s == steady.ttft_s
    assert noisy.warm["ttft_s"]["p95"] > steady.warm["ttft_s"]["p95"] + 1.0         # the outlier is seen there
    assert faster(steady, noisy) is None and faster(noisy, steady) is None      # the same engine, no proposal


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("error, reason", [(RuntimeError("model crashed"), probes.ERROR),
                                           (TimeoutError(), probes.TIMEOUT),
                                           (RuntimeError("CUDA error: out of memory"), probes.OOM)])
def test_a_fatal_answer_stops_the_attempt_and_cleans_up(engine, error, reason):
    result, ollama, selector = measure(engine, lambda index, text: error if index == 3 else ("text", 64, 0.02))
    assert not result.ok and result.reason == reason and len(ollama.texts) == 4
    assert turn_route.current(TARGETS[engine]) is None
    if engine in ("colibri", "strata"):
        assert selector.lifecycle.released == [engine]


@pytest.mark.parametrize("engine", ENGINES)
def test_too_few_good_warm_answers_is_a_failed_attempt(engine):
    result, _, _ = measure(engine, lambda index, text: ("text", 3, 0.02) if index >= 2 else ("text", 64, 0.02),
                           cold_runs=1)
    assert not result.ok and result.reason == probes.FEW


def test_the_cold_request_asks_for_enough_tokens():
    _, ollama, _ = measure("ollama", cold_runs=1)
    assert COLD_TOKENS >= probes.MIN_TOKENS and ollama.texts[0] == WARM_UPS[0]


# ---------------------------------------------------------------------------------------------- the store
def valid(engine="ollama", machine="pc", at=10.0, decode=50.0):
    return Result(engine=engine, target="m", ok=True, machine=machine, build="b1", measured_at=at, ttft_s=0.3,
                  decode_tps=decode, prompt_tps=900.0, load_s=4.0, warm={"decode_tps": {"median": decode}})


def test_a_runtime_error_keeps_the_last_valid_record(tmp_path):
    store = CalibrationStore(tmp_path)
    store.put_result("k", valid())
    failed = Result(engine="ollama", target="m", ok=False, machine="pc", build="b1", measured_at=20.0,
                    reason=probes.ERROR, error="RuntimeError: model crashed")
    store.put_result("k", failed)
    store.put_result("k", Result(**{**failed.to_dict(), "measured_at": 30.0}))
    assert store.result("k", "ollama").decode_tps == 50.0 and store.valid("k", "ollama", "pc").measured_at == 10.0
    attempt = store.attempt("k", "ollama")
    assert attempt.reason == probes.ERROR and attempt.measured_at == 30.0 and not attempt.ok
    assert store.attempts()[0]["failures"] == 2 and store.attempts()[0]["reason"] == probes.ERROR
    store.put_result("k", valid(at=40.0, decode=60.0))       # a valid one again: the attempts are over
    assert store.attempt("k", "ollama") is None and store.result("k", "ollama").decode_tps == 60.0


def test_the_last_valid_record_per_machine(tmp_path):
    store = CalibrationStore(tmp_path)
    store.put_result("k", valid(machine="home", decode=50.0))
    store.put_result("k", valid(machine="lab", at=20.0, decode=80.0))
    assert store.result("k", "ollama").machine == "lab" and store.valid("k", "ollama", "home").decode_tps == 50.0
    assert store.activate("home") and store.result("k", "ollama").decode_tps == 50.0
    assert not store.activate("home")                        # already: nothing written


def test_an_older_carlegids_failure_over_a_valid_record_is_put_right():
    good = valid().to_dict()
    raw = {"version": 1, "groups": {"k": {"members": {"ollama": "m"}, "results": {"ollama": good}}}, "proposals": {}}
    first, changed, _ = migrate(raw)
    lean = {key: value for key, value in good.items() if key != "samples"}     # the archive keeps no samples
    assert changed and first["groups"]["k"]["valid"]["pc"]["ollama"] == lean
    first["groups"]["k"]["results"]["ollama"] = {"engine": "ollama", "target": "m", "ok": False, "machine": "pc",
                                                 "build": "b1", "measured_at": 50.0, "error": "no token answered"}
    second, changed, _ = migrate(json.loads(json.dumps(first)))
    group = second["groups"]["k"]
    assert changed and group["results"]["ollama"] == lean                      # put back (its samples gone)
    assert group["attempts"]["ollama"]["measured_at"] == 50.0
    assert migrate(second) == (second, False, True)          # idempotent


def test_the_previous_version_reads_the_new_records():
    """The previous CarlEgid's Result keeps only its own fields: the medians it reads are the new ones."""
    old_fields = ("engine", "target", "ok", "machine", "build", "measured_at", "error", "ttft_s", "decode_tps",
                  "prompt_tps", "load_s", "samples")
    result, _, _ = measure("ollama")
    raw = json.loads(json.dumps(result.to_dict()))
    old = Result(**{key: raw[key] for key in old_fields})
    assert old.ok and old.decode_tps == result.warm["decode_tps"]["median"] and old.load_s == result.cold["load_s"][
        "median"]


def test_a_stored_record_without_a_method_is_the_old_one_sample_measure():
    legacy = {key: value for key, value in valid().to_dict().items() if key not in ("method", "warm", "cold")}
    assert Result.from_dict(legacy).method == 0 and Result.from_dict(valid().to_dict()).method == probes.METHOD
    assert faster(Result.from_dict(legacy), valid(decode=90.0)) is None    # two methods are never compared
