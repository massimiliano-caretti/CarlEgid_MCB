"""
AR-35: liveness vs readiness (engine/app/readiness.py, /api/health, /api/ready).

/api/health never waits for a probe (under 50 ms with Ollama hanging) and keeps its "ollama" / "comfyui" keys as the
cached results; /api/ready reports each component: backends absent, a start-up step raising, a slow Ollama, an
optional backend missing never failing the whole.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.app import readiness as readiness_module
from engine.app.readiness import (DEGRADED, FAILED, MISSING, READY, STARTING, Readiness, overall_state)
from engine.app.warm_up import _guarded

STEPS = ("sandbox isolation", "MCP connectors", "model list", "tool embeddings")


def _fake_services(ollama=True, comfyui=False, models=("qwen",), connections=(), scheduler=True):
    async def answer(value):
        if isinstance(value, Exception):
            raise value
        if callable(value):
            return await value()
        return value

    return SimpleNamespace(
        readiness=Readiness(),
        ollama=SimpleNamespace(is_available=lambda: answer(ollama)),
        comfy_server=SimpleNamespace(is_running=lambda: answer(comfyui)),
        models=SimpleNamespace(known_names=lambda: set(models) or None),
        mcp=SimpleNamespace(connections=list(connections)),
        scheduler=SimpleNamespace(is_running=lambda: scheduler) if scheduler is not None else None,
        settings=SimpleNamespace(comfyui=SimpleNamespace(autostart=True)))


def _finish_steps(state: Readiness) -> None:
    for label in STEPS:
        state.step_started(label)
        state.step_finished(label)


def _report(services) -> dict:
    return asyncio.run(services.readiness.report(services))


def test_everything_ready_and_optional_backends_missing_are_not_a_failure():
    services = _fake_services()
    _finish_steps(services.readiness)
    report = _report(services)
    assert report["status"] == READY
    components = report["components"]
    assert components["ollama"] == {"state": READY, "required": True}
    assert components["comfyui"]["state"] == MISSING and "started when" in components["comfyui"]["reason"]
    assert components["mcp"] == {"state": MISSING, "reason": "no connector configured", "required": False}
    assert {name: c["state"] for name, c in components.items()} == {
        "ollama": READY, "models": READY, "embeddings": READY, "sandbox": READY, "mcp": MISSING,
        "comfyui": MISSING, "scheduler": READY}


def test_backends_absent():
    services = _fake_services(ollama=False, models=())
    _finish_steps(services.readiness)
    services.readiness.step_finished("tool embeddings", "tool embeddings not available: tools chosen without them")
    report = _report(services)
    components = report["components"]
    assert report["status"] == FAILED
    assert components["ollama"]["state"] == FAILED and components["ollama"]["reason"] == "not reachable"
    assert components["models"] == {"state": FAILED, "reason": "no model installed", "required": True}
    assert components["embeddings"]["state"] == DEGRADED
    assert components["comfyui"]["state"] == MISSING


def test_a_probe_that_raises_is_not_reachable():
    services = _fake_services(ollama=OSError("refused"))
    _finish_steps(services.readiness)
    assert _report(services)["components"]["ollama"]["state"] == FAILED


def test_a_start_up_step_raising_is_recorded_with_its_reason():
    async def broken():
        raise RuntimeError("Ollama returned 500")

    async def isolation():
        return "bubblewrap not installed"

    services = _fake_services(models=())

    async def start():
        state = services.readiness
        await asyncio.gather(_guarded("model list", broken(), state), _guarded("sandbox isolation", isolation(), state),
                             _guarded("MCP connectors", asyncio.sleep(0), state),
                             _guarded("tool embeddings", asyncio.sleep(0), state))
        return await state.report(services)

    report = asyncio.run(start())
    components = report["components"]
    assert components["models"] == {"state": FAILED, "reason": "RuntimeError: Ollama returned 500", "required": True}
    assert components["sandbox"] == {"state": DEGRADED, "reason": "bubblewrap not installed", "required": False}
    assert report["status"] == FAILED


def test_models_ready_once_listed_even_after_a_failed_step():
    services = _fake_services()
    _finish_steps(services.readiness)
    services.readiness.step_failed("model list", "ConnectError: refused")
    assert _report(services)["components"]["models"]["state"] == READY      # listed later (a turn refreshed it)


def test_starting_until_the_steps_finish():
    services = _fake_services(scheduler=None)
    report = _report(services)
    assert report["status"] == STARTING
    assert report["components"]["scheduler"]["state"] == STARTING
    assert report["components"]["mcp"]["state"] == STARTING          # no step recorded yet
    services.readiness.step_started("MCP connectors")
    assert _report(services)["components"]["mcp"]["state"] == STARTING


def test_mcp_connector_errors_degrade_and_a_dead_scheduler_fails():
    from engine.integrations.mcp_bridge import STATUS_CONNECTED, STATUS_ERROR

    services = _fake_services(connections=[SimpleNamespace(name="git", status=STATUS_CONNECTED),
                                           SimpleNamespace(name="github", status=STATUS_ERROR)], scheduler=False)
    _finish_steps(services.readiness)
    report = _report(services)
    assert report["components"]["mcp"]["state"] == DEGRADED and "github" in report["components"]["mcp"]["reason"]
    assert report["components"]["scheduler"]["state"] == FAILED
    assert report["status"] == FAILED


def test_slow_ollama_is_reported_within_the_probe_timeout(monkeypatch):
    monkeypatch.setattr(readiness_module, "PROBE_TIMEOUT_S", 0.2)

    async def hang():
        await asyncio.sleep(30)
        return True

    services = _fake_services(ollama=hang)
    _finish_steps(services.readiness)

    async def check():
        started = time.monotonic()
        report = await services.readiness.report(services)
        elapsed = time.monotonic() - started
        again = time.monotonic()
        await services.readiness.report(services)              # the same probe is awaited, never a second one
        return report, elapsed, time.monotonic() - again, len(services.readiness._inflight)

    report, elapsed, second, inflight = asyncio.run(check())
    assert report["components"]["ollama"]["state"] == DEGRADED
    assert "no answer within" in report["components"]["ollama"]["reason"]
    assert report["status"] == DEGRADED
    assert elapsed < 2 and second < 2 and inflight == 2


def test_probe_results_are_cached():
    calls = []

    async def counted():
        calls.append(1)
        return True

    services = _fake_services(ollama=counted)

    async def twice():
        await services.readiness.probe(services)
        await services.readiness.probe(services)

    asyncio.run(twice())
    assert len(calls) == 1 and services.readiness.cached("ollama") is True


def test_overall_state_rules():
    ok = {name: (READY, "") for name in readiness_module.COMPONENTS}
    assert overall_state(ok, steps_running=False) == READY
    assert overall_state(ok, steps_running=True) == STARTING
    assert overall_state({**ok, "comfyui": (MISSING, "")}, False) == READY
    assert overall_state({**ok, "mcp": (FAILED, "x")}, False) == DEGRADED       # optional: never an overall failure
    assert overall_state({**ok, "ollama": (FAILED, "x")}, True) == FAILED


# ---------------------------------------------------------------------------- through the app


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_health_is_instant_with_ollama_hanging_and_ready_reports_it(client, monkeypatch):
    services = client.app.state.services
    monkeypatch.setattr(readiness_module, "PROBE_TIMEOUT_S", 0.2)

    probes = {"started": 0, "finished": 0}

    async def hang():
        probes["started"] += 1
        await asyncio.sleep(30)
        probes["finished"] += 1
        return True

    monkeypatch.setattr(services.ollama, "is_available", hang)
    services.readiness = Readiness()                 # no cached result: the start-up's probe went to the old one
    for _ in range(5):
        body = client.get("/api/health").json()
    assert body == {"engine": "ok", "ollama": None, "comfyui": body["comfyui"]}
    assert probes == {"started": 1, "finished": 0}   # it answered five times with the probe still hanging
    response = client.get("/api/ready")
    assert response.status_code in (200, 503)
    assert response.json()["components"]["ollama"]["state"] == DEGRADED


def test_ready_with_backends_absent_answers_503(client):
    response = client.get("/api/ready")             # the suite's Ollama / ComfyUI address: nothing listens there
    assert response.status_code == 503
    body = response.json()
    assert body["status"] in (FAILED, STARTING)
    assert body["components"]["comfyui"]["state"] == MISSING
    assert body["components"]["comfyui"]["required"] is False
    health = client.get("/api/health").json()
    assert health["engine"] == "ok" and health["ollama"] is False      # the cached probe, never True


def test_ready_is_owner_only(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50001)) as lan:
        assert lan.get("/api/ready").status_code in (401, 403)
        assert lan.get("/api/health").status_code == 200
