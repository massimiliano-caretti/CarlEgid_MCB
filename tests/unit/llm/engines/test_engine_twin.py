"""
A twin the owner declared (llamacpp.local_models.<name>.same_as: another file of an Ollama model, the same
quantisation, with its MTP head) with fake services and a fake driver: no GPU, no server, no model.

It is the model's llama.cpp engine (its option's name), measured against Ollama in a group of its own (the blob's
group keeps its measures), and proposed like any engine with "twin" saying it is another file; accepting writes the
owner's llama.cpp choice and his turns answer with the twin, a message with attachments staying on Ollama when the
twin reads no pictures. A twin that would change the answers (another quantisation...) is never offered, measured or
proposed (logged once); a model llama.cpp already serves from its own file keeps it; an accepted twin is used by
"auto" only while llama.cpp still serves the model as the twin, and a proposal whose name changed is not accepted.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from engine.core.settings.models import ColibriSettings, EnginesSettings, VllmSettings
from engine.llm.backends.llamacpp.local_models import LocalModel
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.engines import routing, turn_route
from engine.llm.engines.calibration import Calibrator
from engine.llm.engines.calibration_store import ACCEPTED, Result
from engine.llm.engines.registry import selector_of
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.support.ollama_owner_fakes import LoadedModels

BLOB = "sha256-" + "ef" * 32
MODEL, TWIN = "quill:9b", "quill-mtp"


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

    def __init__(self, local):
        self.local, self.enabled, self.routed = local, set(), False

    def local_model(self, name):
        return self.local if self.local is not None and name in (self.local.name, f"{self.local.name}-base") else None

    @property
    def local_names(self):
        return [self.local.name, f"{self.local.name}-base"] if self.local is not None else []

    def handles(self, model, messages=None):
        return model in self.enabled or self.local_model(model) is not None

    def binary(self):
        return "/usr/bin/llama-server"

    def route_turns(self):
        self.routed = True


class Driver:
    def __init__(self):
        self.calls, self.speeds = [], {"ollama": 58.0, "llamacpp": 86.0}

    async def build(self, engine):
        return "b1"

    async def measure(self, engine, target):
        self.calls.append((engine, target))
        return Result(engine=engine, target=target, ok=True, ttft_s=0.3, decode_tps=self.speeds[engine],
                      prompt_tps=900.0, load_s=4.0)


@pytest.fixture()
def world(tmp_path):
    blob = tmp_path / "blobs" / BLOB
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF-ollama-quill" + b"\0" * 100_000)
    twin = tmp_path / "models" / "Quill-9B-Q4_K_M.gguf"
    twin.parent.mkdir()
    twin.write_bytes(b"GGUF-unsloth-quill-mtp" + b"\0" * 104_000)        # another file: an MTP head more
    settings = SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), ollama=SimpleNamespace(default_model=MODEL),
        engines=EnginesSettings(selector=True, calibration_idle_s=0),
        remote_models=SimpleNamespace(colibri=ColibriSettings(), vllm=VllmSettings()))

    class Ollama(LoadedModels):
        gpu = GpuCoordinator()

        async def show_model(self, model):
            return {"modelfile": f"FROM {blob}"} if model == MODEL else {"modelfile": "FROM /none"}

    infos = [ModelInfo(name=MODEL, capabilities=["completion", "vision", "tools", "thinking"], architecture="qwen35",
                       quantization="Q4_K_M", size_bytes=blob.stat().st_size),
             ModelInfo(name=TWIN, source="llamacpp", capabilities=["completion", "tools", "thinking"],
                       architecture="qwen35", quantization="Q4_K_M", size_bytes=twin.stat().st_size)]
    local = LocalModel(name=TWIN, gguf=str(twin), draft_type="draft-mtp", same_as=MODEL)
    services = SimpleNamespace(settings=settings, models=Models(infos), ollama=Ollama(), llamacpp=Llama(local),
                               residency=SimpleNamespace(turn_active=False, is_idle=lambda: True),
                               scheduler=SimpleNamespace(running={}))
    selector = selector_of(services)
    driver = Driver()

    async def free():
        return ""

    selector.calibrator = Calibrator(services, selector, driver=driver, gpu_probe=free, clock=lambda: 1_000_000.0)
    yield SimpleNamespace(services=services, selector=selector, calibrator=selector.calibrator, driver=driver,
                          blob=blob, twin=twin, infos=services.models.infos)
    routing.set_calibration(None)


def measured(world):
    return asyncio.run(world.calibrator.tick())                          # engines.calibration_idle_s 0: at once


def option(world, engine="llamacpp"):
    return asyncio.run(world.selector.option(MODEL, engine))


def turn(world, attachments=()):
    events = []

    async def emit(event):
        events.append(event.data["text"])

    async def run():
        request = SimpleNamespace(user_id=None, restricted=False, attachment_ids=list(attachments))
        chosen = await routing.apply(world.services, world.infos[MODEL], request, emit)
        return chosen, turn_route.snapshot()

    chosen, bound = asyncio.run(run())
    return chosen, bound, events


def test_same_as_is_a_setting_of_a_local_model():
    from engine.core.settings.integration_sections import LocalModelSection, section_problems
    from engine.llm.backends.llamacpp.local_models import parse_local_model

    raw = {"gguf": "~/m/Q.gguf", "draft": {"type": "mtp"}, "same_as": " qwen3.5:9b "}
    assert parse_local_model("q-mtp", raw).same_as == "qwen3.5:9b"
    assert parse_local_model("q", {"gguf": "q.gguf"}).same_as == ""
    assert section_problems("llamacpp.local_models.q-mtp", raw, LocalModelSection) == []


def test_the_twin_is_measured_against_ollama_in_a_group_of_its_own_and_proposed_as_another_file(world):
    assert option(world).target == TWIN and option(world, "ollama").target == MODEL
    assert measured(world) == f"measured: {MODEL} on Ollama, llama.cpp"
    assert world.driver.calls == [("ollama", MODEL), ("llamacpp", TWIN)]
    [(key, group)] = world.calibrator.store.groups().items()
    assert key.count("+gguf-") == 1 and group["members"] == {"ollama": MODEL, "llamacpp": TWIN}
    assert group["twin"]["target"] == TWIN and group["twin"]["path"] == str(world.twin)
    [proposal] = world.calibrator.listing()
    assert proposal["engine"] == "llamacpp" and proposal["target"] == TWIN and proposal["today"] == "ollama"
    assert proposal["twin"] == {"engine": "llamacpp", "target": TWIN, "file": world.twin.name, "quant": "Q4_K_M",
                                "draft": "draft-mtp", "text_only": True}
    assert world.selector.preferences.get(None, MODEL) == "auto"         # nothing changed by itself


def test_accepting_the_twin_makes_the_owners_turns_answer_with_it(world):
    measured(world)
    [proposal] = world.calibrator.listing()
    assert asyncio.run(world.calibrator.decide(proposal["id"], True, None))["status"] == ACCEPTED
    assert world.selector.preferences.get(None, MODEL) == "llamacpp"
    chosen, bound, events = turn(world)
    assert chosen.name == TWIN and bound == {TWIN: "llamacpp"} and world.services.llamacpp.routed
    assert events == [f"Answering with llama.cpp ({TWIN})."]
    chosen, bound, events = turn(world, attachments=["picture-1"])     # the twin reads no pictures: Ollama answers
    assert chosen.name == MODEL and bound == {}
    assert events == [f"llama.cpp not used for {MODEL} ({TWIN} reads no pictures, and the message has attachments): "
                      f"answering on the default path."]


def test_auto_uses_an_accepted_twin_only_while_llamacpp_serves_the_model_as_the_twin(world):
    measured(world)
    [proposal] = world.calibrator.listing()
    asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    context = routing.ChoiceContext(model=MODEL, kind="ollama", today="ollama", options=("ollama", "llamacpp"),
                                    loaded_engine="llamacpp", targets={"ollama": MODEL, "llamacpp": TWIN})
    assert routing.choose_engine(MODEL, context).engine == "llamacpp"
    context.targets["llamacpp"] = MODEL                                  # the twin taken away: the blob, unmeasured
    assert routing.choose_engine(MODEL, context).engine == "ollama"


def test_a_proposal_whose_name_changed_is_not_accepted(world):
    measured(world)
    [proposal] = world.calibrator.listing()
    world.services.llamacpp.local = None                                 # same_as removed from the settings
    assert option(world).target == MODEL
    with pytest.raises(ValueError, match="measured again first"):
        asyncio.run(world.calibrator.decide(proposal["id"], True, None))
    assert world.selector.preferences.get(None, MODEL) == "auto"


def test_a_twin_of_another_quantisation_is_never_offered_measured_or_proposed(world, caplog):
    world.infos[TWIN].quantization = "Q8_0"
    with caplog.at_level(logging.WARNING, logger="engine.llm.engines.registry"):
        assert option(world).target == MODEL and option(world).target == MODEL
    refused = [r.getMessage() for r in caplog.records if "same_as" in r.getMessage()]
    assert refused == [f"llamacpp.local_models.{TWIN}.same_as {MODEL}: not used for {MODEL} (another quantisation "
                       f"(Q8_0, the model is Q4_K_M): another model)"]                      # once
    measured(world)
    assert world.driver.calls == [("ollama", MODEL), ("llamacpp", MODEL)]                   # the blob, as before
    [(key, group)] = world.calibrator.store.groups().items()
    assert "+" not in key and "twin" not in group
    assert all("twin" not in proposal for proposal in world.calibrator.listing())


def test_a_model_llamacpp_already_serves_keeps_its_own_file(world):
    world.services.llamacpp.enabled.add(MODEL)                           # llamacpp.models: today's engine
    assert option(world).target == MODEL
    assert asyncio.run(world.selector.twin(MODEL, None)) == ("", {})


def test_a_twin_measure_is_never_the_blobs(world):
    from engine.llm.engines.calibration import weights_key
    from engine.llm.engines.identity import weights_of_file

    blob_key = weights_key(weights_of_file(str(world.blob)))         # measured before same_as was written
    world.calibrator.store.put_group(blob_key, model=MODEL, kind="ollama", today="ollama",
                                     members={"ollama": MODEL, "llamacpp": MODEL}, weights={})
    world.calibrator.store.put_result(blob_key, Result(engine="llamacpp", target=MODEL, ok=True, ttft_s=0.3,
                                                       decode_tps=60.0, machine="m", build="b1",
                                                       measured_at=1_000_000.0))
    measured(world)
    groups = world.calibrator.store.groups()
    assert set(groups) == {blob_key, f"{blob_key}+{weights_key(weights_of_file(str(world.twin)))}"}
    assert groups[blob_key]["results"]["llamacpp"]["decode_tps"] == 60.0                    # left as it was
    stale = world.calibrator._stale
    assert not stale(blob_key, "llamacpp", "m", "b1", 1_000_000.0, MODEL)
    assert stale(blob_key, "llamacpp", "m", "b1", 1_000_000.0, TWIN)                         # another name: stale


def test_the_page_shows_the_models_own_measures_never_the_twins(world):
    from engine.llm.engines.calibration import weights_key
    from engine.llm.engines.identity import weights_of_file

    measured(world)                                                      # the twin's group: Ollama 58, llama.cpp 86
    machine = asyncio.run(world.calibrator._machine_key())
    blob_key = weights_key(weights_of_file(str(world.blob)))
    world.calibrator.store.put_group(blob_key, model=MODEL, kind="ollama", today="ollama",
                                     members={"ollama": MODEL, "llamacpp": MODEL}, weights={})
    for engine, rate, where in (("ollama", 52.04, machine), ("llamacpp", 60.0, "another machine")):
        world.calibrator.store.put_result(blob_key, Result(engine=engine, target=MODEL, ok=True, ttft_s=0.333,
                                                           decode_tps=rate, machine=where, measured_at=2.0))
    assert asyncio.run(world.calibrator.measured(MODEL)) == {
        "ollama": {"decode_tps": 52.0, "ttft_s": 0.33, "measured_at": 2.0}}
    assert asyncio.run(world.calibrator.measured("other:1b")) == {}
