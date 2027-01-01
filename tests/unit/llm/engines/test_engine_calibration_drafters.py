"""
The drafter calibration (engine/llm/engines/calibration_drafters.py, the drafter rule's measures) with a fake
llama.cpp backend: no GPU, no server, no model. With the selector off it still runs for a local model's declared draft
(llamacpp.draft_rule), never for the default n-grams alone (nothing switched on: no job, engine/app/main.py); it
waits for the GPU to stay free like the engine calibration; it starts the model without and with its
drafter (force_draft), sends each kind's prompts, keeps the tokens per second per kind in data/drafter_gain.json and
gives the rule back (force None, the server stopped); a fresh measure is not taken again, another drafter or build
is; another program's model on Ollama stops it with no result; a start that ran without the drafter is an error kept.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.core.settings.models import EnginesSettings
from engine.llm.context import request_kind
from engine.llm.engines.calibration import Calibrator
from engine.llm.engines.calibration_drafters import KIND_ORDER, NUM_PREDICT, PROMPTS, DrafterCalibration, Job, wanted
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.speeds import drafter_gain
from engine.llm.speeds.store import machine_key
from tests.support.ollama_owner_fakes import LoadedModels

# Tokens per second of the fake server: the owner's measure of Inkling 2 Mini (no draft / DFlash2, 2026-12-09)
SPEEDS = {False: {"chat": 17.3, "code": 17.1, "edit": 16.6, "quote": 16.6},
          True: {"chat": 11.3, "code": 19.1, "edit": 20.2, "quote": 16.5}}


class DraftLlama:
    """The llama.cpp backend's drafter side: one local model whose speculation is a DFlash2 drafter."""
    _active = 0

    def __init__(self, tmp_path):
        self.binary_path = tmp_path / "llama-server"
        self.binary_path.write_text("b13043")
        self.draft = tmp_path / "draft.gguf"
        self.draft.write_bytes(b"GGUF")
        self.args = ["--spec-type", "draft-dflash2", "--model-draft", str(self.draft)]
        self._server = None
        self.forced: dict[str, bool] = {}
        self.calls: list = []
        self.refuse_drafter = False

    local_names = ["inkling"]
    enabled_models: set = set()

    def local_model(self, name):
        return None

    def handles(self, model, messages=None):
        return False

    def binary(self):
        return str(self.binary_path)

    declared = True                                      # its llamacpp.local_models entry declares the draft
    ngram_model = "qwen3.6:35b"                          # an opted-in Ollama model: the default n-grams only

    def explicit_drafts(self):
        return ["inkling"] if self.declared else []

    def drafter_candidates(self, explicit_only=False):
        return self.explicit_drafts() if explicit_only else ["inkling", self.ngram_model]

    async def speculation_of(self, model):
        return ["--spec-type", "ngram-mod"] if model == self.ngram_model else list(self.args)

    def force_draft(self, model, on):
        self.calls.append(("force", model, on))
        if on is None:
            self.forced.pop(model, None)
        else:
            self.forced[model] = on

    async def yield_to_chat(self, name, wait_s):
        self.calls.append(("stop",))
        self._server = None

    async def chat_stream(self, model, messages, think=None, options=None):
        if self._server is None:                         # the request starts the server in the forced mode
            on = self.forced.get(model, True) and not self.refuse_drafter
            self._server = SimpleNamespace(speculation="draft-dflash2" if on else "none", on=on)
        kind = request_kind.current()
        self.calls.append(("request", kind, self._server.speculation, options["num_predict"]))
        tps = SPEEDS[self._server.on][kind]
        yield {"message": {"role": "assistant", "content": "x"}, "done": False}
        yield {"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": NUM_PREDICT,
               "eval_duration": int(NUM_PREDICT / tps * 1e9),
               "prompt_eval_duration": int((0.46 if self._server.on else 0.33) * 1e9)}


class Residency:
    turn_active, idle = False, True

    def is_idle(self):
        return self.idle and not self.turn_active


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture()
def world(tmp_path):
    drafter_gain.forget()
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                               ollama=SimpleNamespace(default_model="quill:q4"),
                               engines=EnginesSettings(selector=False, calibration_idle_s=600),
                               llamacpp=SimpleNamespace(draft_rule=True, draft_min_gain=0.10))

    class Ollama(LoadedModels):
        gpu = GpuCoordinator()

    backend, clock = DraftLlama(tmp_path), Clock()
    services = SimpleNamespace(settings=settings, ollama=Ollama(), llamacpp=backend, residency=Residency(),
                               scheduler=SimpleNamespace(running={}))

    async def gpu_probe():
        return ""

    calibrator = Calibrator(services, None, driver=SimpleNamespace(), gpu_probe=gpu_probe, clock=clock)
    yield SimpleNamespace(services=services, backend=backend, calibrator=calibrator, clock=clock,
                          store=drafter_gain.store_at(tmp_path / "data"), machine=machine_key(0))
    drafter_gain.forget()


def tick(world):
    return asyncio.run(world.calibrator.tick())


def measured_after_idle(world):
    assert tick(world) == "waiting for the GPU to stay free"
    world.clock.now += 601
    return tick(world)


def test_the_selector_off_still_measures_the_drafters_and_off_means_off(world):
    assert world.calibrator.on is False and world.calibrator.drafters.on is True
    world.services.settings.llamacpp.draft_rule = False
    assert tick(world) == "off"
    world.services.settings.llamacpp.draft_rule, world.services.settings.engines.calibration = True, False
    assert tick(world) == "off" and world.backend.calls == []


def test_nothing_switched_on_never_measures_the_default_ngrams(world):
    """Owner's decision (2026-12-09): with the selector off, only a local model's declared draft starts a measure."""
    from engine.app.main import engine_calibration_wanted

    settings, backend = world.services.settings, world.backend
    assert wanted(settings, backend) and engine_calibration_wanted(world.services)
    backend.declared = False                             # local models and opted-in models, none with a draft
    assert not wanted(settings, backend) and not engine_calibration_wanted(world.services)
    world.clock.now += 10_000
    assert tick(world) == "off" and backend.calls == []
    settings.engines.selector = True                     # the owner switched the selector on: the job runs
    assert wanted(settings, backend) and engine_calibration_wanted(world.services)
    settings.engines.calibration = False
    assert not wanted(settings, backend) and not engine_calibration_wanted(world.services)
    assert not wanted(settings, None)


def test_selector_off_measures_only_the_declared_draft_this_build_runs(world):
    jobs = asyncio.run(world.calibrator.drafters.pending(world.machine, fresh=True))
    assert [(job.model, job.mode) for job in jobs] == [("inkling", "draft-dflash2")]    # not the n-gram model
    world.backend.args = ["--spec-type", "ngram-mod"]    # its draft not listed by this build: n-grams instead
    assert asyncio.run(world.calibrator.drafters.pending(world.machine, fresh=True)) == []
    world.services.settings.engines.selector = True      # selector on: every model's speculation
    jobs = asyncio.run(world.calibrator.drafters.pending(world.machine, fresh=True))
    assert [(job.model, job.mode) for job in jobs] == [("inkling", "ngram-mod"), ("qwen3.6:35b", "ngram-mod")]


def test_it_measures_without_then_with_the_drafter_and_gives_the_rule_back(world):
    outcome = measured_after_idle(world)
    assert outcome == "drafter draft-dflash2 of inkling: quote -1%, edit +22%, code +12%, chat -35%"
    requests = [call for call in world.backend.calls if call[0] == "request"]
    assert [(kind, mode) for _, kind, mode, _ in requests] == \
        [(kind, mode) for mode in ("none", "draft-dflash2") for kind in KIND_ORDER for _ in PROMPTS[kind]]
    assert {tokens for *_, tokens in requests} == {NUM_PREDICT}
    assert world.backend.calls[-2:] == [("force", "inkling", None), ("stop",)] and world.backend.forced == {}
    entry = world.store.get("inkling", world.machine)
    assert entry["drafter"] == drafter_gain.drafter_key(world.backend.args) and entry["error"] == ""
    assert entry["mode"] == "draft-dflash2" and entry["build"].startswith(world.backend.binary())
    assert entry["kinds"]["code"]["on_tps"] == pytest.approx(19.1, rel=1e-3)
    assert entry["kinds"]["code"]["off_tps"] == pytest.approx(17.1, rel=1e-3)
    assert entry["kinds"]["chat"]["on_ttft_s"] == pytest.approx(0.46) and entry["kinds"]["chat"]["tokens"] == 512
    verdicts = {kind: drafter_gain.choose(entry, 0.10, kind)[0] for kind in drafter_gain.KINDS}
    assert verdicts == {"chat": False, "code": True, "edit": True, "quote": False}
    assert world.calibrator.state["running"] is False and world.calibrator.state["last_outcome"] == outcome


def test_a_fresh_measure_is_kept_another_drafter_or_build_measured_again(world):
    measured_after_idle(world)
    world.clock.now += 601
    assert tick(world) == "nothing to measure"
    world.backend.args = world.backend.args + ["--spec-draft-n-max", "5"]          # another drafter
    world.calibrator.drafters._plan = None
    world.clock.now += 601
    assert tick(world).startswith("drafter draft-dflash2 of inkling")
    world.backend.binary_path.write_text("b13044, a longer build")                 # another llama-server
    world.calibrator.drafters._plan = None
    world.clock.now += 601
    assert tick(world).startswith("drafter draft-dflash2 of inkling")
    world.clock.now += 31 * 86400                                                   # past calibration_max_age_days
    world.calibrator.drafters._plan = None
    assert tick(world).startswith("drafter draft-dflash2 of inkling")


def test_another_programs_model_stops_it_with_no_result(world):
    world.services.ollama.load("judge:7b", owner="other")
    world.services.ollama.load("quill:q4")
    outcome = measured_after_idle(world)
    assert outcome.startswith("busy: another program's model judge:7b")
    world.services.ollama.leaving("judge:7b")
    jobs = asyncio.run(world.calibrator.drafters.pending(world.machine))
    world.services.ollama.load("judge:7b", owner="other")
    outcome = asyncio.run(world.calibrator.run_drafter(jobs[0]))
    assert outcome.startswith("stopped (another program's model judge:7b") and world.store.entries() == []
    assert world.backend.forced == {} and world.services.ollama.unloaded == []


def test_a_start_that_left_the_drafter_out_is_an_error_kept_for_a_day(world):
    world.backend.refuse_drafter = True                 # the drafter did not fit: the start ran without it
    assert measured_after_idle(world) == "drafter of inkling not measured (RuntimeError)"
    entry = world.store.get("inkling", world.machine)
    assert "ran none speculation" in entry["error"] and entry["kinds"] == {}
    assert drafter_gain.choose(entry, 0.10, "code") == (None, "")          # no verdict: as configured
    world.clock.now += 601
    world.calibrator.drafters._plan = None
    assert tick(world) == "nothing to measure"
    world.clock.now += 86400
    world.calibrator.drafters._plan = None
    world.backend.refuse_drafter = False
    assert tick(world).startswith("drafter draft-dflash2 of inkling")


def test_a_failed_measure_never_replaces_the_last_valid_one(world):
    measured_after_idle(world)
    valid = world.store.get("inkling", world.machine)
    world.backend.binary_path.write_text("b13044, a longer build")                 # measured again: it fails
    world.backend.refuse_drafter = True
    world.calibrator.drafters._plan = None
    world.clock.now += 601
    assert tick(world) == "drafter of inkling not measured (RuntimeError)"
    entry = world.store.get("inkling", world.machine)
    assert entry["kinds"] == valid["kinds"] and entry["error"] == "" and entry["build"] == valid["build"]
    assert "ran none speculation" in entry["last_failure"]["error"] and entry["last_failure"]["reason"] == \
        "runtime_error"
    assert drafter_gain.choose(entry, 0.10, "code")[0] is True                  # the valid verdict holds
    world.calibrator.drafters._plan = None
    world.clock.now += 601
    assert tick(world) == "nothing to measure"                                   # tried again only after a day


def test_own_idle_ollama_models_are_unloaded_first(world):
    world.services.ollama.load("quill:q4")
    measured_after_idle(world)
    assert world.services.ollama.unloaded == ["quill:q4"]


def test_no_drafter_nothing_to_measure(world):
    world.backend.args = []
    assert measured_after_idle(world) == "nothing to measure"
    assert DrafterCalibration(world.services).build().startswith(world.backend.binary())
    assert Job("m", "k", "none") == Job("m", "k", "none")
