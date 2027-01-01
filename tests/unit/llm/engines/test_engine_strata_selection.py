"""
Strata in the engine selector (engine/llm/engines/registry.py, calibration.py, proposals.py) with fake services, a
fake process host and /health and a fake measuring driver: no GPU, no server, no model.

  - a run config made with --model-path of the model's own GGUF is the same weights: the model's Strata engine,
    offered without a note; a "<id>@strata" model is served by Strata and by the Ollama model of the same blob;
  - a Strata pack (another quantisation) is another model: never offered, measured or proposed, until the owner
    declares it (remote_models.strata.same_as); then it is the model's Strata engine with "other_file" saying that
    its answers differ, measured in a group of its own (the blob's measures kept apart) and proposed with "pack";
    nothing changes until the owner accepts; a declared pack whose file is unreadable is refused and logged once;
  - never offered to users connected from the network.
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from engine.core.settings.models import ColibriSettings, EnginesSettings, StrataSettings, VllmSettings
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.engines import routing
from engine.llm.engines.calibration import Calibrator
from engine.llm.engines.calibration_store import ACCEPTED, Result
from engine.llm.engines.registry import selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.support.ollama_owner_fakes import LoadedModels
from tests.unit.llm.engines.test_engine_lifecycle import FakeHost

BLOB = "sha256-" + "cd" * 32
MODEL, PACK, SAME = "quill:9b", "quill-sq-10", "quill-q4"


class Models:
    def __init__(self, infos):
        self.infos = {i.name: i for i in infos}

    async def get(self, name):
        return self.infos.get(name)

    async def list_models(self):
        return list(self.infos.values())

    def sync_extra(self):
        pass


class Probe:
    """No Strata answers now: it can only be started (by the fake host)."""

    async def healthy(self, url):
        return False

    async def served(self, url, key=""):
        return []

    async def loaded(self, url, key=""):
        return None


class Driver:
    def __init__(self):
        self.calls, self.speeds = [], {"ollama": 40.0, "strata": 70.0}

    async def build(self, engine):
        return "b1"

    async def measure(self, engine, target):
        self.calls.append((engine, target))
        return Result(engine=engine, target=target, ok=True, ttft_s=0.3, decode_tps=self.speeds[engine],
                      prompt_tps=900.0, load_s=4.0)


def run_config(folder, model_name, model_file, flag="--native"):
    (folder / f"strata-{model_name}.json").write_text(json.dumps({
        "exe": "component:strata-inkling", "args": [flag, str(model_file), "--max-context", "131072"],
        "model_name": model_name}), encoding="utf-8")


@pytest.fixture()
def world(tmp_path):
    blob = tmp_path / "blobs" / BLOB
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF-ollama-quill" + b"\0" * 100_000)
    pack = tmp_path / "strata" / "models" / "Quill-SQ-10.strata"
    pack.parent.mkdir(parents=True)
    pack.write_bytes(b"STRATA-quill-sq-10" + b"\0" * 70_000)
    install = tmp_path / "install"
    install.mkdir()
    run_config(install, PACK, pack)
    strata = StrataSettings(enabled=True, model_path=str(install))
    settings = SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), ollama=SimpleNamespace(default_model=MODEL),
        engines=EnginesSettings(selector=True, calibration_idle_s=0),
        remote_models=SimpleNamespace(colibri=ColibriSettings(), vllm=VllmSettings(), strata=strata))

    class Ollama(LoadedModels):
        gpu = GpuCoordinator()

        async def show_model(self, model):
            return {"modelfile": f"FROM {blob}"} if model == MODEL else {"modelfile": "FROM /none"}

    infos = [ModelInfo(name=MODEL, capabilities=["completion", "tools", "thinking"], architecture="qwen35",
                       quantization="Q4_K_M", size_bytes=blob.stat().st_size)]
    services = SimpleNamespace(settings=settings, models=Models(infos), ollama=Ollama(), llamacpp=None,
                               residency=SimpleNamespace(turn_active=False, is_idle=lambda: True),
                               scheduler=SimpleNamespace(running={}))
    selector = selector_of(services)
    selector.lifecycle.host, selector.lifecycle.probe = FakeHost(), Probe()
    driver = Driver()

    async def free():
        return ""

    selector.calibrator = Calibrator(services, selector, driver=driver, gpu_probe=free, clock=lambda: 1_000_000.0)
    yield SimpleNamespace(services=services, selector=selector, calibrator=selector.calibrator, driver=driver,
                          blob=blob, pack=pack, install=install, settings=settings)
    routing.set_calibration(None)


def declare(world, **same_as):
    world.settings.remote_models.strata = StrataSettings(enabled=True, model_path=str(world.install),
                                                         same_as=same_as or {PACK: MODEL})


def option(world, engine="strata", model=MODEL, **kwargs):
    return asyncio.run(world.selector.option(model, engine, **kwargs))


def test_a_run_config_of_the_models_own_gguf_is_the_same_weights(world):
    run_config(world.install, SAME, world.blob, flag="--model")             # `strata launch --model-path <blob>`
    found = option(world)
    assert found.available and found.target == f"{SAME}@strata" and found.other_file == ""
    assert found.startable and found.running is False
    back = option(world, "ollama", model=f"{SAME}@strata")                   # the "<id>@strata" model: Ollama too
    assert back.available and back.target == MODEL
    assert option(world, model=f"{SAME}@strata").target == f"{SAME}@strata"
    assert asyncio.run(world.calibrator.tick()) == f"measured: {MODEL} on Ollama, Strata"
    [(key, group)] = world.calibrator.store.groups().items()
    assert "+" not in key and "pack" not in group and group["members"] == {"ollama": MODEL, "strata": f"{SAME}@strata"}
    [proposal] = world.calibrator.listing()
    assert proposal["engine"] == "strata" and "pack" not in proposal


def test_a_pack_is_another_model_until_the_owner_declares_it(world):
    refused = option(world)
    assert not refused.available and "another quantisation is another model" in refused.reason
    assert "remote_models.strata.same_as" in refused.reason and world.selector.pack(MODEL) == {}
    assert asyncio.run(world.calibrator.tick()) != f"measured: {MODEL} on Ollama, Strata"
    assert ("strata", f"{PACK}@strata") not in world.driver.calls and world.calibrator.listing() == []
    declare(world)
    found = option(world)
    assert found.available and found.target == f"{PACK}@strata"
    assert found.other_file == (f"Strata reads another file of {MODEL}: Quill-SQ-10.strata (a Strata pack, another "
                                f"quantisation), not the same weights. Its answers differ: a faster measure is a "
                                f"change of quality as well as of speed.")
    pack = world.selector.pack(MODEL)
    assert pack["engine"] == "strata" and pack["pack"] is True and pack["file"] == "Quill-SQ-10.strata"
    assert pack["path"] == str(world.pack) and pack["note"] == found.other_file


def test_a_declared_pack_is_measured_apart_and_proposed_saying_the_answers_differ(world):
    declare(world)
    assert asyncio.run(world.calibrator.tick()) == f"measured: {MODEL} on Ollama, Strata"
    assert world.driver.calls == [("ollama", MODEL), ("strata", f"{PACK}@strata")]
    [(key, group)] = world.calibrator.store.groups().items()
    assert key.count("+") == 1 and group["pack"]["target"] == f"{PACK}@strata"
    assert group["pack"]["path"] == str(world.pack)
    [proposal] = world.calibrator.listing()
    assert proposal["engine"] == "strata" and proposal["target"] == f"{PACK}@strata" and proposal["today"] == "ollama"
    assert proposal["pack"] == {"engine": "strata", "target": f"{PACK}@strata", "file": "Quill-SQ-10.strata",
                                "pack": True, "note": option(world).other_file}
    assert world.selector.preferences.get(None, MODEL) == "auto"           # nothing changed by itself
    assert asyncio.run(world.calibrator.decide(proposal["id"], True, None))["status"] == ACCEPTED
    assert world.selector.preferences.get(None, MODEL) == "strata"


def test_a_declared_pack_whose_file_is_unreadable_is_refused_once(world, caplog):
    declare(world)
    world.pack.unlink()
    with caplog.at_level(logging.WARNING, logger="engine.llm.engines.registry"):
        assert not option(world).available and not option(world).available
    refused = [r.getMessage() for r in caplog.records if "same_as" in r.getMessage()]
    assert len(refused) == 1 and f"remote_models.strata.same_as {PACK}: not used for {MODEL}" in refused[0]


def test_never_offered_to_network_users_nor_while_off(world):
    declare(world)
    assert "never used by users connected from the network" in option(world, restricted=True).reason
    world.settings.remote_models.strata = StrataSettings(model_path=str(world.install), same_as={PACK: MODEL})
    assert option(world).reason == "Strata is off (remote_models.strata.enabled)"
