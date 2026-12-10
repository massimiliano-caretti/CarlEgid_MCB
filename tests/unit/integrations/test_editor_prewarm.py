"""
PC-2.4: pre-warm when an editor panel opens (engine/integrations/editor_prewarm.py, POST /api/editor/prewarm).

Off by default; when on, it loads the next turn's model with the start-up's loader (evict=False) in the background,
and only when nothing is busy: never while a turn, a generation, a GPU job, a model request or another program uses
the GPU or Ollama, never a model that would evict a loaded one, never an unload. Fakes only: no Ollama, no GPU.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.app.warm_up import load_model as real_load_model
from engine.integrations import editor_prewarm as pw

MODEL = "qwen3.5:9b"


class FakeResidency:
    def __init__(self, idle=True, resident=(), fits=True, enabled=True):
        self.enabled, self.idle, self.resident, self.fits = enabled, idle, set(resident), fits
        self.unloaded: list[str] = []

    def invalidate(self):
        pass

    def is_idle(self):
        return self.idle

    async def is_resident(self, name):
        return name in self.resident

    async def loaded(self):
        return []

    async def fits_alongside(self, name):
        return self.fits


class FakeModels:
    def __init__(self, sources=None):
        self.sources = sources or {MODEL: "ollama", "qwen3.5:4b": "ollama", "gpt-x@remote": "remote"}

    async def get(self, name):
        source = self.sources.get(name)
        return SimpleNamespace(name=name, source=source) if source else None


def services(on=True, residency=None, selector=False, gpu=None, models=None):
    settings = SimpleNamespace(residency=SimpleNamespace(prewarm_on_open=on),
                               engines=SimpleNamespace(selector=selector),
                               router=SimpleNamespace(conversation_model="", fast_model="qwen3.5:4b"),
                               ollama=SimpleNamespace(default_model="qwen3.5:4b"))
    gpu = gpu or SimpleNamespace(generation_busy=False, background_holders=[], requests_in_progress=0)
    ollama = SimpleNamespace(gpu=gpu, warm=None, _keep_alive="30m", _base_url="http://127.0.0.1:11434")
    return SimpleNamespace(settings=settings, residency=residency or FakeResidency(), ollama=ollama,
                           models=models or FakeModels())


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """Nobody else on Ollama; load_model recorded instead of loading."""
    from engine.app import warm_up
    from engine.llm.residency import ollama_clients

    loads: list[tuple[str, bool]] = []

    async def load_model(services, name, evict=False, still_idle=None):
        assert still_idle is not None and still_idle() is True          # a turn that starts stops a second load
        loads.append((name, evict))
        return True

    monkeypatch.setattr(warm_up, "load_model", load_model)
    monkeypatch.setattr(ollama_clients, "foreign_requests", lambda url: [])
    pw._loading.clear()
    yield loads
    pw._loading.clear()


async def settle():
    for task in list(pw._loading.values()):
        await task


@pytest.mark.asyncio
async def test_off_by_default_nothing_is_loaded(fakes):
    from engine.core.settings import ResidencySettings

    assert ResidencySettings().prewarm_on_open is False
    answer = await pw.prewarm(services(on=False), MODEL)
    assert answer["state"] == "off" and fakes == []


@pytest.mark.asyncio
async def test_idle_and_fitting_loads_in_the_background_without_evicting(fakes):
    answer = await pw.prewarm(services(), MODEL)
    assert answer == {"state": "loading", "model": MODEL, "reason": ""}
    again = await pw.prewarm(services(), MODEL)                     # a second panel while it loads: one load
    assert again["state"] == "loading"
    await settle()
    assert fakes == [(MODEL, False)]                                  # evict=False: never another model out


@pytest.mark.asyncio
async def test_a_loaded_model_is_left_as_it_is(fakes):
    answer = await pw.prewarm(services(residency=FakeResidency(resident=[MODEL])), MODEL)
    assert answer["state"] == "loaded" and fakes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("busy, words", [
    (dict(residency=FakeResidency(idle=False)), "chat turn"),
    (dict(gpu=SimpleNamespace(generation_busy=True, background_holders=[], requests_in_progress=0)), "generation"),
    (dict(gpu=SimpleNamespace(generation_busy=False, background_holders=["finetune"], requests_in_progress=0)),
     "background GPU job"),
    (dict(gpu=SimpleNamespace(generation_busy=False, background_holders=[], requests_in_progress=1)), "request"),
    (dict(residency=FakeResidency(fits=False)), "evict"),
    (dict(residency=FakeResidency(enabled=False)), "residency.enabled"),
    (dict(selector=True), "engine selector"),
])
async def test_never_while_something_is_busy_or_would_be_evicted(fakes, busy, words):
    answer = await pw.prewarm(services(**busy), MODEL)
    assert answer["state"] == "skipped" and words in answer["reason"]
    await settle()
    assert fakes == []


@pytest.mark.asyncio
async def test_never_while_another_program_uses_ollama(fakes, monkeypatch):
    from engine.llm.residency import ollama_clients

    monkeypatch.setattr(ollama_clients, "foreign_requests", lambda url: [SimpleNamespace(pid=7, name="judge.py")])
    answer = await pw.prewarm(services(), MODEL)
    assert answer["state"] == "skipped" and "judge.py" in answer["reason"] and fakes == []


@pytest.mark.asyncio
async def test_only_installed_ollama_models(fakes):
    assert (await pw.prewarm(services(), "gpt-x@remote"))["state"] == "skipped"
    assert (await pw.prewarm(services(), "not-installed:1b"))["state"] == "skipped"
    assert fakes == []


def test_the_next_turns_model():
    s = services()
    assert pw.next_model(s, MODEL, {"model": "other"}, []) == MODEL                  # the panel's choice first
    assert pw.next_model(s, "auto", {"model": "chat:1b"}, []) == "chat:1b"           # then the chat's own
    answered = [{"role": "assistant", "model": "a:1b"}, {"role": "assistant", "model": "b:2b"}]
    assert pw.next_model(s, None, {"model": "auto"}, answered) == "b:2b"             # then its last answer's
    assert pw.next_model(s, None, None, []) == "qwen3.5:4b"                          # then the start-up's


@pytest.mark.asyncio
async def test_a_failed_load_is_only_logged(fakes, monkeypatch):
    from engine.app import warm_up

    async def broken(services, name, evict=False, still_idle=None):
        raise RuntimeError("Ollama down")

    monkeypatch.setattr(warm_up, "load_model", broken)
    assert (await pw.prewarm(services(), MODEL))["state"] == "loading"
    await settle()
    assert pw._loading == {}


@pytest.mark.asyncio
async def test_two_panels_at_once_load_once(monkeypatch):
    """Two requests decided together (both past the first check while the other awaited): one load at a time."""
    import asyncio

    from engine.app import warm_up

    release, loads = asyncio.Event(), []

    async def slow_load(services, name, evict=False, still_idle=None):
        loads.append(name)
        await release.wait()
        return True

    monkeypatch.setattr(warm_up, "load_model", slow_load)
    answers = await asyncio.gather(pw.prewarm(services(), MODEL), pw.prewarm(services(), "qwen3.5:4b"))
    assert [a["state"] for a in answers] == ["loading", "loading"]
    assert answers[1]["model"] == MODEL and answers[1]["reason"] == "already loading"
    await asyncio.sleep(0)
    release.set()
    await settle()
    assert loads == [MODEL]


@pytest.mark.asyncio
async def test_ollama_down_is_a_skip_not_an_error(fakes):
    class Down(FakeResidency):
        async def is_resident(self, name):
            raise ConnectionError("Ollama is not running")

    answer = await pw.prewarm(services(residency=Down()), MODEL)
    assert answer["state"] == "skipped" and "could not be read" in answer["reason"] and fakes == []


@pytest.mark.asyncio
async def test_a_turn_started_during_the_load_stops_the_second_load(monkeypatch):
    """load_model: with still_idle False after the first load, no reload with a corrected context."""
    from engine.app import warm_up

    calls: list[int] = []

    async def chat(name, messages, options):
        calls.append(options["num_ctx"])

    async def options_for(model, window, min_ctx):
        return {"num_ctx": 8192}

    async def after_load(model, window, min_ctx):
        return {"num_ctx": 4096}

    async def measure(model):
        pass

    async def get(name):
        return SimpleNamespace(name=name, source="ollama", has_tools=False)

    s = SimpleNamespace(models=SimpleNamespace(get=get), residency=None, ollama=SimpleNamespace(chat=chat),
                        memory_planner=SimpleNamespace(options_for=options_for, after_load=after_load, measure=measure,
                                                       typical_need=lambda name: None),
                        context_builder=SimpleNamespace(context_window=lambda model: 32768))
    monkeypatch.setattr(warm_up, "required_context", lambda tokens: 4096)
    assert await real_load_model(s, MODEL, still_idle=lambda: False) is True
    assert calls == [8192]                                            # loaded once, not again at 4096
    calls.clear()
    assert await real_load_model(s, MODEL) is True                 # the start-up's warm-up: corrected as before
    assert calls == [8192, 4096]


def test_route_is_owner_only_listed_and_off_by_default(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        assert "prewarm" in client.get("/api/editor/capabilities").json()["features"]
        answer = client.post("/api/editor/prewarm", json={"model": MODEL})
        assert answer.status_code == 200 and answer.json()["state"] == "off"
        assert client.post("/api/editor/prewarm", json={"model": "x" * 300}).status_code == 422
        remote = TestClient(application, client=("192.168.1.50", 40000))
        assert remote.post("/api/editor/prewarm", json={}).status_code in (401, 403)
