"""
GET /api/system/monitor (engine/api/routes/system/health.py), polled by `carlegid monitor`: the owner on this
computer reads it; from the network a request without an account is refused by the network gate, a signed-in user by
require_owner, an admin account passes; ?requests=N gives the newest N /v1 requests (0 to 100, else 422); the answer
matches its contract (LiveMonitor) and one machine sampler is kept per application; GET /api/ready is owner-only too.
GET /api/system/metrics-live (the live metrics page's one request per refresh) follows the same rules: its answer
matches LiveMetrics, ?requests=N is 0 to 200, and one probe cache is kept per application.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.api.compat import monitor
from engine.api.contracts.owner_tools import LiveMonitor
from engine.api.errors import install_error_handlers
from engine.api.network_gate import NetworkGateMiddleware
from engine.api.routes.system import health
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from tests.support.ollama_owner_fakes import LoadedModels

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
TOKENS = {"admin-token": {"id": "u1", "role": "admin"}, "user-token": {"id": "u2", "role": "user"}}


class FakeSampler:
    async def gpus(self):
        return [{"index": "0", "name": "RTX", "memory_used_mb": 615, "memory_total_mb": 8192}]

    async def system(self):
        return {"machine": {"cpu_pct": 8.0}, "processes": {"count": 2}, "uptime_s": 42.0}


def make_app(sampler=True) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(health.router)
    app.add_middleware(NetworkGateMiddleware, interface_port=8781, lan_access=True)
    ollama = LoadedModels()
    ollama.load("qwen3:4b")
    ollama.gpu = GpuCoordinator()
    app.state.services = SimpleNamespace(
        users=SimpleNamespace(user_for_token=lambda token: TOKENS.get(token or "")), ollama=ollama,
        settings=SimpleNamespace(server=SimpleNamespace(max_parallel_turns=2)))
    app.state.chat_runner = SimpleNamespace(live_turns=lambda: [{"conversation": "abcd1234", "model": "qwen3:4b"}],
                                            recent_turns=[])
    log = app.state.v1_monitor = monitor.RequestLog(10)
    for index in range(6):
        log.add(monitor.V1Record(started=time.time(), endpoint="POST /v1/chat/completions", model=f"m{index}",
                                 status=200, total_ms=12.0))
    if sampler:
        app.state.machine_sampler = FakeSampler()
    return app


def test_the_owner_reads_the_snapshot_with_the_newest_requests():
    response = TestClient(make_app(), client=LOCAL).get("/api/system/monitor?requests=3")
    assert response.status_code == 200
    data = response.json()
    LiveMonitor.model_validate(data)
    assert data["uptime_s"] == 42.0 and data["gpu"]["devices"][0]["name"] == "RTX"
    assert data["gpu"]["resident"][0]["model"] == "qwen3:4b" and data["gpu"]["resident"][0]["owner"] == "carlegid"
    assert data["turns"]["running"] == [{"conversation": "abcd1234", "model": "qwen3:4b", "engine": "ollama"}]
    assert data["requests"]["total"] == 6 and [r["model"] for r in data["requests"]["records"]] == ["m5", "m4", "m3"]


def test_the_requests_count_is_bounded():
    client = TestClient(make_app(), client=LOCAL)
    assert len(client.get("/api/system/monitor").json()["requests"]["records"]) == 6          # default 10
    assert client.get("/api/system/monitor?requests=0").json()["requests"]["records"] == []
    assert client.get("/api/system/monitor?requests=101").status_code == 422
    assert client.get("/api/system/monitor?requests=-1").status_code == 422


def test_the_network_is_refused_unless_an_admin_account_asks():
    lan = TestClient(make_app(), client=LAN)
    assert lan.get("/api/system/monitor").status_code == 401                                   # no account: the gate
    user = lan.get("/api/system/monitor", headers={"Authorization": "Bearer user-token"})
    assert user.status_code == 403                                                             # require_owner
    admin = lan.get("/api/system/monitor", headers={"Authorization": "Bearer admin-token"})
    assert admin.status_code == 200 and admin.json()["uptime_s"] == 42.0


def test_one_sampler_is_kept_per_application(monkeypatch):
    from engine.maintenance import machine_sample

    async def no_gpu():
        return None

    monkeypatch.setattr("engine.core.platform.sensors.nvidia_readings", no_gpu)
    monkeypatch.setattr(machine_sample.MachineSampler, "read_system",
                        lambda self: {"machine": None, "processes": None, "uptime_s": 1.0})
    monkeypatch.setattr(machine_sample.MachineSampler, "_read_other_cards", lambda self: [])   # no AMD/Intel/Apple card
    app = make_app(sampler=False)
    client = TestClient(app, client=LOCAL)
    assert client.get("/api/system/monitor").json()["gpu"]["devices"] is None
    sampler = app.state.machine_sampler
    client.get("/api/system/monitor")
    assert app.state.machine_sampler is sampler


def test_the_metrics_page_reads_every_call_in_one_answer():
    from engine.api.contracts.owner_tools import LiveMetrics
    from engine.llm.speeds import inference_metrics

    store = inference_metrics.reset()
    try:
        for _ in range(3):
            call = store.begin("qwen3:4b", "chat", True, 8192)
            call.piece()
            call.end("ollama")
        app = make_app()
        client = TestClient(app, client=LOCAL)
        data = client.get("/api/system/metrics-live?requests=2").json()
        LiveMetrics.model_validate(data)
        assert data["inference"]["totals"]["requests"] == 3 and len(data["inference"]["records"]) == 2
        assert data["monitor"]["gpu"]["devices"][0]["name"] == "RTX" and data["servers"]["llama_server"] is None
        assert data["api_monitor"] == {"enabled": True, "total": 6, "keeps_bodies": False}
        assert data["inference"]["waiting"]["gpu_admission"] == 0 and data["cost_ms"] >= 0
        probes = app.state.engine_probes
        assert len(client.get("/api/system/metrics-live").json()["inference"]["records"]) == 3     # default 50
        assert app.state.engine_probes is probes
        assert client.get("/api/system/metrics-live?requests=201").status_code == 422
        assert client.get("/api/system/metrics-live?requests=-1").status_code == 422
    finally:
        inference_metrics.reset()


def test_the_metrics_page_is_refused_from_the_network_unless_an_admin_account_asks():
    lan = TestClient(make_app(), client=LAN)
    assert lan.get("/api/system/metrics-live").status_code == 401
    assert lan.get("/api/system/metrics-live", headers={"Authorization": "Bearer user-token"}).status_code == 403
    assert lan.get("/api/system/metrics-live", headers={"Authorization": "Bearer admin-token"}).status_code == 200


def test_the_readiness_report_is_owner_only():
    from engine.api.dependencies import require_owner
    from engine.api.routes.system import system

    route = next(r for r in system.router.routes if getattr(r, "path", "").endswith("/ready"))
    assert any(getattr(d, "dependency", None) is require_owner for d in route.dependencies)


def test_the_token_meter_answers_the_owner_only(monkeypatch):
    from engine.llm.speeds import inference_metrics

    store = inference_metrics.reset()
    call = store.begin("qwen3:4b", "chat")
    local = TestClient(make_app(), client=LOCAL).get("/api/system/token-speed")
    assert local.status_code == 200 and local.json()["phase"] == "reading" and local.json()["running"] == 1
    call.end("ollama")
    lan = TestClient(make_app(), client=LAN)
    assert lan.get("/api/system/token-speed").status_code == 401
    user = lan.get("/api/system/token-speed", headers={"Authorization": "Bearer user-token"})
    assert user.status_code == 403
    inference_metrics.reset()
