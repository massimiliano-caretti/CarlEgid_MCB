"""
RT-3: the model catalogue and the real engine's attribution, on the real runtime code with the project's fakes
(test_engine_lifecycle.py, test_engine_strata_lifecycle.py, test_engine_routing.py): no process, no GPU, no model, no
network. Each guarantee on every engine it applies to.

  A  configured / startable / loaded / ready are apart: a colibrì / vLLM / Strata model that only its stopped server
     would list is not refused by the chat turn's model check; the selector starts its server ("auto" included) and
     the turn answers with the listed model; Ollama / llama.cpp names are untouched (a missing one is refused as before)
  B  after a start, ready = health + served model + the weights it reports + tool calls + one real answer; any part
     that fails stops the server and says why
  C  a stable mapping: logical name <-> runtime id <-> weights identity, the same token for the same bytes on every
     engine that reads them (the 2026-12-12 trial's inkling-iq2 <-> Inkling-2-Mini-UD-IQ2_XXS@colibri)
  D  every request records the engine requested, the engine used, the real model, a fallback and its reason (the
     live metrics' records, the turn's trace)
"""

from __future__ import annotations

import asyncio
import json
import signal
from types import SimpleNamespace

import pytest

from engine.llm.backends.call_metering import metered_call
from engine.llm.backends.openai_compatible.local_server import SERVERS as LOCAL, server_endpoints
from engine.llm.engines import ENGINES, SERVERS, identity, model_states, readiness, routing, turn_route
from engine.llm.engines.registry import selector_of
from engine.llm.speeds import inference_metrics
from tests.unit.llm.engines.test_engine_lifecycle import owned_file
from tests.unit.llm.engines.test_engine_routing import Llama
from tests.unit.llm.engines.test_engine_strata_lifecycle import run_config, signalled
from tests.unit.llm.engines.test_runtime_faults import MODELS, build, start

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")


@pytest.fixture(autouse=True)
def store():
    fresh = inference_metrics.reset()
    yield fresh
    inference_metrics.reset()


# --------------------------------------------------------------------------- #
# A: a server model its stopped server alone would list
# --------------------------------------------------------------------------- #

class Listed:
    """The model list: what Ollama has, plus what a RUNNING server lists (nothing while it is stopped)."""

    def __init__(self, *infos):
        self.infos = {item.name: item for item in infos}

    async def get(self, name):
        return self.infos.get(name)

    async def list_models(self):
        return list(self.infos.values())

    def sync_extra(self):
        pass


class Servers:
    """The OpenAI-compatible backend's local endpoints: probe() lists a server's model once it runs."""

    def __init__(self, section, models: Listed, life):
        self.endpoints = {name: entry for server in LOCAL.values() for name, entry in
                          server_endpoints(server, section).items()}
        self.models, self.life, self.probed = models, life, []

    async def probe(self, name):
        self.probed.append(name)
        url = self.life.url(name)
        if await self.life.probe.healthy(url):
            for model_id in await self.life.probe.served(url):
                self.models.infos[f"{model_id}@{name}"] = SimpleNamespace(
                    name=f"{model_id}@{name}", source="remote", capabilities=["tools", "thinking"], has_vision=False)
        return {"ok": True}


def services_for(tmp_path, engine, *, selector=True):
    life, host, probe, ollama, settings = build(tmp_path, engine)
    settings.engines.selector = selector
    settings.paths = SimpleNamespace(data_dir=tmp_path / "data")
    models = Listed(SimpleNamespace(name="qwen3.5:9b", source="ollama", capabilities=["tools"], size_bytes=0,
                                    has_vision=False))
    services = SimpleNamespace(settings=settings, models=models, ollama=ollama, llamacpp=None,
                               remote_models=Servers(settings.remote_models, models, life))
    selector_of(services).lifecycle = life
    return SimpleNamespace(services=services, life=life, host=host, probe=probe, name=f"{MODELS[engine]}@{engine}")


async def _turn_model(services, name):
    """prepare.py's check: the model list, then (only for a name it does not hold) the stand-in."""
    found = await services.models.get(name)
    return found if found is not None else model_states.stand_in(services, name)


@pytest.mark.parametrize("engine", SERVERS)
def test_a_a_stopped_server_model_is_startable_not_refused(tmp_path, engine):
    world = services_for(tmp_path, engine)
    info = asyncio.run(_turn_model(world.services, world.name))
    assert info is not None and info.startable_only and info.source == "remote" and "tools" in info.capabilities
    where = asyncio.run(model_states.state(selector_of(world.services), world.name, engine))
    assert where.state == model_states.STARTABLE and "not running" in where.reason
    assert not world.host.started                                           # the check starts nothing


@pytest.mark.parametrize("engine", SERVERS)
def test_a_auto_starts_the_models_own_server_and_answers_with_the_listed_model(tmp_path, engine):
    world = services_for(tmp_path, engine)
    stand_in = asyncio.run(_turn_model(world.services, world.name))

    async def run():
        chosen = await routing.apply(world.services, stand_in, SimpleNamespace(user_id=None, restricted=False),
                                     _ignore)
        return chosen, turn_route.attributed(chosen.name)

    chosen, asked = asyncio.run(run())
    assert len(world.host.started) == 1 and chosen.name == world.name and not getattr(chosen, "startable_only", False)
    assert asked.engine == engine and not asked.reason
    assert world.life.state(engine)["ready"]["ok"] is True
    where = asyncio.run(model_states.state(selector_of(world.services), world.name, engine))
    assert where.state == model_states.READY


@pytest.mark.parametrize("engine", SERVERS)
def test_a_a_server_model_that_cannot_be_started_is_refused_as_before(tmp_path, engine):
    world = services_for(tmp_path, engine, selector=False)
    assert asyncio.run(_turn_model(world.services, world.name)) is None      # the selector off: as before
    where = asyncio.run(model_states.state(selector_of(world.services), world.name, engine))
    assert where.state == model_states.CONFIGURED and "selector is off" in where.reason
    (tmp_path / "other").mkdir()
    world = services_for(tmp_path / "other", engine)
    assert asyncio.run(_turn_model(world.services, f"nobody-q4@{engine}")) is None   # no weights serve that id


@pytest.mark.parametrize("name", ["qwen3.5:9b", "not-pulled:7b", "local-gguf"])
@pytest.mark.parametrize("engine", ["ollama", "llamacpp"])
def test_a_ollama_and_llamacpp_names_are_untouched(tmp_path, engine, name):
    world = services_for(tmp_path, "colibri")
    world.services.llamacpp = Llama(local={"local-gguf": SimpleNamespace(name="local-gguf", gguf="/m/x.gguf")}) \
        if engine == "llamacpp" else None
    found = asyncio.run(_turn_model(world.services, name))
    assert found is world.services.models.infos.get(name)                    # listed as is, or refused (None)


# --------------------------------------------------------------------------- #
# B: ready after a start
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("engine", SERVERS)
def test_b_a_start_is_ready_after_one_real_answer_with_tools(tmp_path, engine):
    life, host, probe, _, _ = build(tmp_path, engine)
    outcome = start(life, engine)
    assert outcome.ok and outcome.started
    (url, payload), = probe.inferred
    assert url == life.url(engine) and payload["model"] == MODELS[engine] and payload["stream"] is False
    assert payload["tools"][0]["function"]["name"] == readiness.TOOL["function"]["name"]
    assert payload["max_tokens"] == readiness.MAX_TOKENS and payload["messages"][0]["content"] == readiness.PROMPT
    ready = life.state(engine)["ready"]
    assert ready["ok"] and ready["checks"] == {"health": "ok", "served": "ok", "weights": "named by the start command",
                                               "tools": "ok", "answer": "ok"}
    assert owned_file(tmp_path)[engine]["ready"]["ok"] is True


FAILED_ANSWERS = {
    "an error": ((500, {"error": "CUDA error: an illegal memory access"}), "HTTP 500"),
    "no answer": ((0, "ReadTimeout: timed out"), "no answer to a test request"),
    "no choice": ((200, {"choices": []}), "no choice"),
    "nothing generated": ((200, {"choices": [{"message": {"content": ""}}], "usage": {"completion_tokens": 0}}),
                          "empty"),
    "tools refused": ((400, {"error": {"message": '"auto" tool choice requires --enable-auto-tool-choice and '
                                                  '--tool-call-parser to be set'}}), "refuses tool calls"),
}


@pytest.mark.parametrize("case", FAILED_ANSWERS)
@pytest.mark.parametrize("engine", SERVERS)
def test_b_a_server_that_cannot_answer_for_real_is_not_ready_and_is_stopped(tmp_path, engine, case):
    life, host, probe, _, _ = build(tmp_path, engine)
    probe.answer, words = FAILED_ANSWERS[case]
    outcome = start(life, engine)
    assert not outcome.ok and "is not ready" in outcome.reason and words in outcome.reason
    assert "(stopped)" in outcome.reason and signalled(host, host.next_pid)[:1] == [signal.SIGINT]
    assert owned_file(tmp_path) == {}


@pytest.mark.parametrize("engine", SERVERS)
def test_b_an_eos_only_answer_proves_the_engine_works(tmp_path, engine):
    life, _, probe, _, _ = build(tmp_path, engine)
    probe.answer = (200, {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
                          "usage": {"completion_tokens": 1}})
    assert start(life, engine).ok


@pytest.mark.parametrize("engine", SERVERS)
def test_b_the_weights_the_server_reports_must_be_the_ones_it_was_started_with(tmp_path, engine):
    life, host, probe, _, _ = build(tmp_path, engine)
    probe.rows[MODELS[engine]] = {"root": str(tmp_path / "elsewhere" / "Other-Model")}
    outcome = start(life, engine)
    assert not outcome.ok and "another file is another model" in outcome.reason and not probe.inferred
    assert owned_file(tmp_path) == {}
    (tmp_path / "again").mkdir()
    life, host, probe, _, _ = build(tmp_path / "again", engine)
    started_with = life.plan(engine, MODELS[engine])[2]["model_path"]
    probe.rows[MODELS[engine]] = {"root": started_with}
    assert start(life, engine).ok
    assert life.state(engine)["ready"]["checks"]["weights"] == f"reported: {started_with}"


def test_b_a_colibri_import_and_a_strata_run_config_may_report_their_gguf(tmp_path):
    gguf = tmp_path / "Inkling.gguf"
    gguf.write_bytes(b"GGUF" + b"\0" * 64)
    folder = tmp_path / "Inkling-Q4.colibri"
    folder.mkdir()
    (folder / "gguf.json").write_text(json.dumps({"format": identity.COLIBRI_FORMAT, "gguf": str(gguf), "parts": 1,
                                                  "size": gguf.stat().st_size}))
    colibri = SimpleNamespace(engine="colibri", model_path=str(folder), model_id="Inkling-Q4")
    assert str(gguf) in readiness.expected_files(colibri)
    config = run_config(tmp_path, "q", "quill-q4", ["--model", str(gguf)])
    strata = SimpleNamespace(engine="strata", model_path=config, model_id="quill-q4")
    assert readiness.expected_files(strata) == {config, str(gguf)}
    assert readiness.weights_problem(strata, [{"id": "quill-q4", "path": str(gguf)}])[1] == ""


# --------------------------------------------------------------------------- #
# C: logical name <-> runtime id <-> weights identity
# --------------------------------------------------------------------------- #

BLOB = "sha256-" + "ab" * 32


@pytest.fixture()
def mapped(tmp_path):
    """One GGUF seen by every engine: an Ollama blob, its copy as a llamacpp.local_models GGUF ("inkling-iq2"), the
    colibrì import of the copy (served with its full name) and a Strata run config of the copy; a vLLM folder."""
    from engine.core.settings.models import ColibriSettings, EnginesSettings, StrataSettings, VllmSettings

    blob = tmp_path / "blobs" / BLOB
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF-inkling-iq2" + bytes(range(256)) * 40)
    copy = tmp_path / "models" / "Inkling-2-Mini-UD-IQ2_XXS.gguf"
    copy.parent.mkdir()
    copy.write_bytes(blob.read_bytes())
    folder = tmp_path / "colibri" / "Inkling-2-Mini-UD-IQ2_XXS.colibri"
    folder.mkdir(parents=True)
    (folder / "gguf.json").write_text(json.dumps({"format": identity.COLIBRI_FORMAT, "gguf": str(copy), "parts": 1,
                                                  "size": copy.stat().st_size}))
    install = tmp_path / "strata"
    install.mkdir()
    run_config(install, "inkling", "inkling-strata", ["--model", str(copy)])
    hf = tmp_path / "Qwen3-1.7B"
    hf.mkdir()
    settings = SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"), engines=EnginesSettings(selector=True),
        remote_models=SimpleNamespace(
            colibri=ColibriSettings(enabled=True, url="http://127.0.0.1:8788/v1", model_path=str(folder)),
            vllm=VllmSettings(enabled=True, model_path=str(hf), model_id="qwen3-1.7b"),
            strata=StrataSettings(enabled=True, model_path=str(install))))

    class Ollama:
        async def show_model(self, model):
            return {"modelfile": f"FROM {blob}"} if model == "inkling:iq2" else {}

    infos = [SimpleNamespace(name="inkling:iq2", source="ollama", size_bytes=blob.stat().st_size),
             SimpleNamespace(name="inkling-iq2", source="llamacpp", size_bytes=copy.stat().st_size)]
    services = SimpleNamespace(settings=settings, models=Listed(*infos), ollama=Ollama(), remote_models=None,
                               llamacpp=Llama(local={"inkling-iq2": SimpleNamespace(name="inkling-iq2", gguf=str(copy),
                                                                                     same_as="")}))
    selector = selector_of(services)
    selector.lifecycle.plan = lambda engine, model_id="": (["x"], None, {})

    async def down(url):
        return False
    selector.lifecycle.probe.healthy = down
    return SimpleNamespace(selector=selector, token=identity.token(identity.weights_of_file(copy)))


TARGETS = {"ollama": "inkling:iq2", "llamacpp": "inkling-iq2", "colibri": "Inkling-2-Mini-UD-IQ2_XXS@colibri",
           "strata": "inkling-strata@strata"}


@pytest.mark.parametrize("logical", ["inkling-iq2", "inkling:iq2"])
@pytest.mark.parametrize("engine", ENGINES)
def test_c_one_weights_identity_across_names_and_engines(mapped, engine, logical):
    rows = {row.engine: row for row in asyncio.run(mapped.selector.options(logical, probe=False))}
    row = rows[engine]
    if engine == "vllm":                                     # a GGUF is never vLLM's: no mapping, said why
        assert not row.available and not row.weights
        return
    expected = logical if engine in ("ollama", "llamacpp") and logical == "inkling:iq2" else TARGETS[engine]
    assert row.available and row.target == expected and mapped.token.startswith("gguf:")
    assert row.weights == mapped.token                       # the same bytes: one token, whatever the file's name


def test_c_a_vllm_model_maps_to_its_folder(mapped):
    row = {row.engine: row for row in asyncio.run(mapped.selector.options("qwen3-1.7b@vllm", probe=False))}["vllm"]
    assert row.available and row.target == "qwen3-1.7b@vllm" and row.weights == "hf:Qwen3-1.7B"


def test_c_another_file_has_another_token(tmp_path):
    one, other = tmp_path / "a.gguf", tmp_path / "b.gguf"
    one.write_bytes(b"GGUF" + b"\1" * 300)
    other.write_bytes(b"GGUF" + b"\2" * 300)
    tokens = {identity.token(identity.weights_of_file(path)) for path in (one, other)}
    assert len(tokens) == 2 and identity.token(None) == "" and identity.folder_token(tmp_path / "none") == ""


# --------------------------------------------------------------------------- #
# D: every request says what it asked for and what answered
# --------------------------------------------------------------------------- #

class Client:
    """OllamaClient's metered entry point: served_by says which local backend answered (""= Ollama)."""

    def __init__(self, served_by=None):
        self.served_by = dict(served_by or {})

    @metered_call
    async def chat(self, model, messages=None, tools=None, think=None, options=None):
        return {"message": {"content": "ok"}}


async def _ignore(event):
    pass


def _asked(attribution: turn_route.Attribution, call: str, served_by=None, told: str = "") -> dict:
    async def run():
        turn_route.clear()
        turn_route.attribute(attribution)
        if told:
            turn_route.bind(turn_route.Binding(model=call, engine="llamacpp", on_fallback=_ignore))   # as routing
            turn_route.fell_back(call, told)
        await Client(served_by).chat(call)
    asyncio.run(run())
    return inference_metrics.metrics().records[-1]


SERVED = {"ollama": ("inkling:iq2", {"inkling:iq2": ""}, "ollama"),
          "llamacpp": ("inkling-iq2", {"inkling-iq2": "llamacpp"}, "llama-server"),
          "colibri": ("Inkling-2-Mini-UD-IQ2_XXS@colibri", {}, "colibri"),
          "vllm": ("qwen3-1.7b@vllm", {}, "vllm"),
          "strata": ("inkling-strata@strata", {}, "strata")}


@pytest.mark.parametrize("engine", ENGINES)
def test_d_a_request_served_as_requested_records_the_mapping(engine):
    target, served_by, label = SERVED[engine]
    record = _asked(turn_route.Attribution("inkling-iq2", engine, target, "gguf:0123456789abcdef"), target, served_by)
    assert record["model"] == target and record["engine"] == label                      # the real model and engine
    assert record["requested_model"] == "inkling-iq2" and record["requested_engine"] == engine
    assert record["fallback"] is False and record["fallback_reason"] is None
    assert record["weights"] == "gguf:0123456789abcdef"


@pytest.mark.parametrize("engine", ["colibri", "vllm", "strata", "llamacpp"])
def test_d_a_route_that_could_not_be_honoured_is_a_fallback_with_its_reason(engine):
    why = f"{engine} at http://127.0.0.1:8798/v1 serves another-model"
    record = _asked(turn_route.Attribution("inkling-iq2", engine, reason=why), "inkling-iq2", {"inkling-iq2": ""})
    assert record["engine"] == "ollama" and record["requested_engine"] == engine
    assert record["fallback"] is True and record["fallback_reason"] == why and record["weights"] is None


def test_d_a_llamacpp_request_that_fell_back_to_ollama_says_why():
    record = _asked(turn_route.Attribution("inkling-iq2", "llamacpp", "inkling-iq2"), "inkling-iq2",
                    {"inkling-iq2": ""}, told="llama-server did not start")
    assert record["engine"] == "ollama" and record["fallback"] is True
    assert record["fallback_reason"] == "llama-server did not start" and record["weights"] is None
    record = _asked(turn_route.Attribution("m", "llamacpp", "m"), "m", {"m": ""})          # nothing told: still said
    assert record["fallback"] is True and record["fallback_reason"] == "llamacpp requested, ollama answered"


def test_d_auto_and_unrouted_requests():
    record = _asked(turn_route.Attribution("qwen3.5:9b", "auto"), "qwen3.5:9b", {"qwen3.5:9b": "llamacpp"})
    assert record["requested_engine"] == "auto" and record["fallback"] is False and record["engine"] == "llama-server"
    record = _asked(turn_route.Attribution("qwen3.5:9b", "auto"), "judge:7b", {"judge:7b": ""})   # another model
    assert (record["requested_model"], record["requested_engine"], record["fallback"]) == (None, None, False)


def test_d_a_turn_routed_to_colibri_records_its_logical_model(tmp_path):
    world = services_for(tmp_path, "colibri")
    logical = SimpleNamespace(name="inkling-iq2", source="llamacpp", capabilities=["tools"], has_vision=False)
    world.services.models.infos["inkling-iq2"] = logical
    selector = selector_of(world.services)
    selector.preferences.set(None, "inkling-iq2", "colibri")

    async def option(model, engine, **_):
        return SimpleNamespace(available=True, target=f"{MODELS['colibri']}@colibri", weights="gguf:feed", reason="")
    selector.option = option
    selector.kind = lambda model, info=None: _value("llamacpp")

    async def run():
        chosen = await routing.apply(world.services, logical, SimpleNamespace(user_id=None, restricted=False), _ignore)
        await Client().chat(chosen.name)
        return chosen, turn_route.attributed(chosen.name)

    chosen, asked = asyncio.run(run())
    record = inference_metrics.metrics().records[-1]
    assert chosen.name == "Inkling-Q4@colibri" and record["model"] == chosen.name and record["engine"] == "colibri"
    assert record["requested_model"] == "inkling-iq2" and record["weights"] == "gguf:feed"
    assert asked.text() == "inkling-iq2: colibri requested, served as Inkling-Q4@colibri"


async def _value(value):
    return value
