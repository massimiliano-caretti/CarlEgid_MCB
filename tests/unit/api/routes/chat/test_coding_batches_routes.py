"""
The routes of `carlegid batch` (engine/api/routes/chat/coding_batches.py): owner only (a network user gets 403 on
every one); the capacity answer; the CLI's report and the list `carlegid monitor` reads (also in its snapshot); an
item's commit through the route on a real git repository (a turn still closing is waited for); a pull request never
without confirm=true; nothing acts while the item's turn runs.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.llm.residency import gpu_memory, parallel_slot
from tests.unit.integrations.forge.test_batch_items import BRANCH, make_repo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


@pytest.fixture()
def clients(isolated_settings, monkeypatch):
    from engine.main import create_app
    from engine.llm.residency.gpu_memory import GpuMemory

    async def gpu():
        return GpuMemory(8192, 6333, 1859, True)

    monkeypatch.setattr(gpu_memory, "query_ram_memory", lambda: {"total_mb": 62976, "available_mb": 50865})
    monkeypatch.setattr(gpu_memory, "query_gpu_memory", gpu)
    monkeypatch.setattr(parallel_slot, "server_slots", lambda services, model: 1)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000), headers={"Authorization": f"Bearer {token}"})
        yield local, network, app


def test_every_route_is_the_owner_s(clients):
    local, network, _ = clients
    for method, path, body in (("get", "/api/coding-batches/capacity", None), ("get", "/api/coding-batches", None),
                               ("put", "/api/coding-batches/b1", {"items": []}),
                               ("post", "/api/coding-batches/items/c1/issue", {"number": 1}),
                               ("post", "/api/coding-batches/items/c1/commit", {}),
                               ("post", "/api/coding-batches/items/c1/pull-request", {"confirm": True})):
        call = getattr(network, method)
        response = call(path, json=body) if body is not None else call(path)
        assert response.status_code == 403, (method, path, response.text)


def test_capacity_and_the_reports_the_monitor_reads(clients):
    local, _, app = clients
    found = local.get("/api/coding-batches/capacity?model=qwen3.5:9b").json()
    assert found["jobs"] == 2 and found["model_slots"] == 1 and found["vram"]["free_mb"] == 1859
    assert local.put("/api/coding-batches/Bad_Id", json={}).status_code == 400
    view = local.put("/api/coding-batches/20261210-1-ab", json={
        "title": "2 tasks in app", "jobs": 2, "items": [{"n": 1, "state": "running", "branch": BRANCH},
                                                        {"n": 2, "state": "queued"}]}).json()
    assert view["state"] == "running" and view["counts"] == {"running": 1, "queued": 1}
    assert local.get("/api/coding-batches").json()["batches"][0]["id"] == "20261210-1-ab"
    snapshot = local.get("/api/system/monitor").json()
    assert snapshot["batches"][0]["items"] == [{"n": 1, "state": "running", "branch": BRANCH}]


def test_an_item_commits_through_the_route_and_a_pull_request_needs_confirm(clients, tmp_path, monkeypatch):
    from engine.api.routes.chat import coding_batches

    monkeypatch.setattr(coding_batches, "IDLE_WAIT_S", 0.3)
    local, _, app = clients
    services = app.state.services
    repo = make_repo(tmp_path)
    chat = local.post("/api/conversations", json={}).json()["id"]
    services.conversations.update_conversation(chat, code_folder=str(repo))
    started = local.post(f"/api/conversations/{chat}/worktree", json={"branch": BRANCH, "from_head": True})
    assert started.status_code == 200 and started.json()["branch"] == BRANCH
    (Path(started.json()["path"]) / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    closing = iter([True, True])                                  # the turn is still closing when the CLI asks
    monkeypatch.setattr(app.state.chat_runner, "is_busy", lambda conversation_id: next(closing, False))
    done = local.post(f"/api/coding-batches/items/{chat}/commit", json={"message": "Fix the sum"})
    assert done.status_code == 200, done.text
    stat = done.json()
    assert stat["commits"] == 1 and stat["file_count"] == 1 and stat["tests"]["status"] == "not_run"
    refused = local.post(f"/api/coding-batches/items/{chat}/pull-request", json={"title": "Fix"})
    assert refused.status_code == 400 and "confirmation" in refused.json()["detail"]
    monkeypatch.setattr(app.state.chat_runner, "is_busy", lambda conversation_id: True)     # its turn runs
    assert local.post(f"/api/coding-batches/items/{chat}/commit", json={}).status_code == 409
    plain = local.post("/api/conversations", json={}).json()["id"]
    monkeypatch.setattr(app.state.chat_runner, "is_busy", lambda conversation_id: False)
    assert local.post(f"/api/coding-batches/items/{plain}/commit", json={}).status_code == 409   # not an item
