"""
UNS-9 / UNS-23: the Model Hub page's routes through the real engine (under the response-contract guard) with a fake
Hugging Face Hub (tests/support/fake_hub.py: no network). Opening the page asks the Hub nothing; search and a
repository answer from the fake; a download needs the page's consent of that file AND the confirmation (428 without,
nothing fetched), then lands in the models folder, checked and scanned, with the jobs on the Server-Sent Events
stream; the red WEB button refuses every Hub request; the scan works on a local folder and a trust_remote_code
approval is stored and revoked; the owner's Hugging Face token (UNS-D1) is refused while off and, on, stored without
ever being sent back, the consent saying it goes with a gated file; a network client is refused everywhere.
"""

from __future__ import annotations

import json
import time

import pytest

from engine.domains.science.mlresearch.model_hub import hf_api, repo_view
from tests.support.fake_hub import REPO, SHA, FakeHub
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.llm.model_arena.fakes import gpu_probe

COMMIT = "c" * 40


@pytest.fixture
def page(isolated_settings, monkeypatch, tmp_path):
    hub = FakeHub()
    monkeypatch.setattr(hf_api, "TRANSPORT", hub.transport())
    monkeypatch.setattr("engine.llm.residency.gpu_memory.query_gpu_memory", gpu_probe([1200]))
    monkeypatch.setattr(isolated_settings.paths, "models_dir", tmp_path / "models")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hf-cache"))      # never this computer's own cache
    repo_view.reset()
    with _client() as client:
        yield client, hub, tmp_path
    repo_view.reset()


def _wait(client, state="done"):
    for _ in range(200):
        jobs = _ok(client.get("/api/model-hub/downloads"))["jobs"]
        if jobs and jobs[0]["state"] not in ("queued", "running", "checking"):
            return jobs[0]
        time.sleep(0.02)
    raise AssertionError("the download did not end")


def test_opening_the_page_asks_the_hub_nothing(page):
    client, hub, tmp_path = page
    overview = _ok(client.get("/api/model-hub/overview"))
    assert overview["token"] is False and overview["network_blocked"] is False
    assert overview["models_dir"] == str(tmp_path / "models") and overview["machine"]["gpu_mb"] == 8192
    assert _ok(client.get("/api/model-hub/downloads")) == {"jobs": [], "running": False, "queued": 0}
    assert _ok(client.get("/api/model-hub/finetuned")) == {"runs": []}
    assert _ok(client.get("/api/model-hub/remote-code")) == {"approvals": []}
    assert hub.requests == []


def test_search_a_repository_and_its_estimate(page):
    client, hub, _ = page
    found = _ok(client.post("/api/model-hub/search", json={"query": "tiny", "gguf_only": True}))
    assert found["results"][0]["id"] == REPO and found["next"] == "NEXT1"
    view = _ok(client.post("/api/model-hub/repo", json={"repo": REPO}))
    assert view["info"]["sha"] == SHA and [c["label"] for c in view["choices"]] == ["Q8_0", "Q4_K_M"]
    assert view["choices"][0]["estimate"]["here"]["verdict"] == "gpu" and view["pickle_files"] == ["pytorch_model.bin"]
    asked = len(hub.requests)
    again = _ok(client.post("/api/model-hub/estimate", json={"repo": REPO}))
    assert again["choices"] == view["choices"] and len(hub.requests) == asked              # no network
    assert client.post("/api/model-hub/estimate", json={"repo": "other/one"}).status_code == 404
    assert client.post("/api/model-hub/repo", json={"repo": "../etc"}).status_code == 400
    assert client.post("/api/model-hub/repo", json={"repo": "nobody/none"}).status_code == 404
    readme = _ok(client.post("/api/model-hub/readme", json={"repo": REPO}))
    assert readme["text"].startswith("# Tiny chat")


def test_no_download_without_the_files_consent_and_the_confirmation(page):
    client, hub, tmp_path = page
    assert client.post("/api/model-hub/downloads/prepare",
                       json={"repo": REPO, "file": "tiny-chat-Q4_K_M.gguf"}).status_code == 404     # page not read
    _ok(client.post("/api/model-hub/repo", json={"repo": REPO}))
    consent = _ok(client.post("/api/model-hub/downloads/prepare", json={"repo": REPO, "file": "tiny-chat-Q4_K_M.gguf"}))
    assert consent["destination"] == str(tmp_path / "models" / "tiny-chat-GGUF" / "tiny-chat-Q4_K_M.gguf")
    assert consent["licence"] == "apache-2.0" and consent["size"] > 0 and consent["sha256"]
    assert client.post("/api/model-hub/downloads/start", json={"token": consent["token"]}).status_code == 428
    assert client.post("/api/model-hub/downloads/start", json={"token": "forged", "confirm": True}).status_code == 428
    pickle_consent = _ok(client.post("/api/model-hub/downloads/prepare", json={"repo": REPO, "file": "pytorch_model.bin"}))
    assert pickle_consent["pickle"] is True
    assert client.post("/api/model-hub/downloads/start",
                       json={"token": pickle_consent["token"], "confirm": True}).status_code == 428
    assert hub.downloads() == [] and _ok(client.get("/api/model-hub/downloads"))["jobs"] == []
    job = _ok(client.post("/api/model-hub/downloads/start", json={"token": consent["token"], "confirm": True}))
    assert job["state"] == "queued" and "user_id" not in job
    done = _wait(client)
    assert done["state"] == "done" and done["checksum"] == "sha256" and done["scan"]["verdict"] == "safe"
    assert (tmp_path / "models" / "tiny-chat-GGUF" / "tiny-chat-Q4_K_M.gguf").read_bytes() == \
        hub.files["tiny-chat-Q4_K_M.gguf"]
    assert len(hub.downloads()) == 1
    assert client.post(f"/api/model-hub/downloads/{done['id']}/stop").status_code == 404


def test_the_stream_sends_the_jobs(page):
    import asyncio

    from engine.api.routes.system import model_hub
    from engine.domains.science.mlresearch.model_hub.downloads import Downloads

    async def first_event():
        updates = model_hub.updates(Downloads(None), throttle_s=0, keepalive_s=0.01)
        event = await updates.__anext__()
        keepalive = await updates.__anext__()
        await updates.aclose()
        return event, keepalive
    event, keepalive = asyncio.run(first_event())
    assert json.loads(event.removeprefix("data: ")) == {"jobs": [], "running": False, "queued": 0}
    assert keepalive == ": keepalive\n\n"


def test_the_web_button_refuses_every_hub_request(page, monkeypatch):
    client, hub, _ = page
    monkeypatch.setattr("engine.core.platform.net_block.blocked_for", lambda user: True)
    assert _ok(client.get("/api/model-hub/overview"))["network_blocked"] is True
    for path, body in (("/api/model-hub/search", {"query": "x"}), ("/api/model-hub/repo", {"repo": REPO}),
                       ("/api/model-hub/header", {"repo": REPO, "file": "a.gguf"}),
                       ("/api/model-hub/readme", {"repo": REPO}),
                       ("/api/model-hub/downloads/start", {"token": "x", "confirm": True})):
        response = client.post(path, json=body)
        assert response.status_code == 409 and "WEB" in response.text, path
    assert hub.requests == []


def test_scan_a_local_folder_and_approve_then_revoke_its_own_code(page):
    client, _, tmp_path = page
    folder = tmp_path / "hub" / "models--acme--coder" / "snapshots" / COMMIT
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"auto_map": {"AutoModel": "modeling.Coder"}}))
    (folder / "modeling.py").write_text("class Coder: pass\n")
    scanned = _ok(client.post("/api/model-hub/scan", json={"path": str(folder)}))
    assert scanned["verdict"] == "review" and scanned["custom_code"]["needed"]
    assert scanned["remote_code"] == {"repo": "acme/coder", "revision": COMMIT, "from": "huggingface cache",
                                      "needed": True, "approved": False}
    body = {"repo": "acme/coder", "revision": COMMIT, "path": str(folder)}
    assert client.post("/api/model-hub/remote-code/approve", json=body).status_code == 428
    assert client.post("/api/model-hub/remote-code/approve", json={**body, "revision": "main", "confirm": True}).status_code == 400
    approved = _ok(client.post("/api/model-hub/remote-code/approve", json={**body, "confirm": True}))
    assert approved["files"] == [{"name": "modeling.py", "size": 18}]
    assert _ok(client.post("/api/model-hub/scan", json={"path": str(folder)}))["remote_code"]["approved"] is True
    assert _ok(client.post("/api/model-hub/remote-code/revoke", json=body))["revoked"] is True
    assert client.post("/api/model-hub/remote-code/revoke", json=body).status_code == 404
    assert _ok(client.get("/api/model-hub/remote-code"))["approvals"][0]["revoked_at"]
    assert client.post("/api/model-hub/scan", json={"path": "relative/path"}).status_code == 404
    (tmp_path / "models" / "tiny").mkdir(parents=True)
    (tmp_path / "models" / "tiny" / "m.gguf").write_bytes(b"GGUF")
    local = _ok(client.get("/api/model-hub/local"))
    assert [(e["name"], e["kinds"]) for e in local["entries"]] == [("tiny", ["gguf"])]


def test_the_hugging_face_token_is_off_and_never_sent_back(page, isolated_settings, monkeypatch):
    client, hub, tmp_path = page
    token = "hf_" + "Zx9" * 10
    assert _ok(client.get("/api/model-hub/token")) == {"enabled": False, "stored": False}
    assert client.put("/api/model-hub/token", json={"token": token}).status_code == 409     # off: nothing stored
    secrets = isolated_settings.paths.data_dir / "secrets" / "huggingface_token"
    assert not secrets.exists() and _ok(client.get("/api/model-hub/overview"))["token"] is False
    monkeypatch.setitem(isolated_settings.integrations, "huggingface", {"token_enabled": True})
    assert client.put("/api/model-hub/token", json={"token": "bad token"}).status_code == 400
    saved = _ok(client.put("/api/model-hub/token", json={"token": token}))
    assert saved == {"enabled": True, "stored": True} and secrets.read_text() == token
    assert token not in json.dumps(_ok(client.get("/api/model-hub/token")))
    assert _ok(client.get("/api/model-hub/overview"))["token"] is True
    hub.gated, hub.token = True, token
    _ok(client.post("/api/model-hub/repo", json={"repo": REPO}))
    consent = _ok(client.post("/api/model-hub/downloads/prepare", json={"repo": REPO, "file": "tiny-chat-Q4_K_M.gguf"}))
    assert consent["gated"] and consent["hub_token"] is True and token not in json.dumps(consent)
    job = _ok(client.post("/api/model-hub/downloads/start", json={"token": consent["token"], "confirm": True}))
    assert token not in json.dumps(job)
    assert _wait(client)["state"] == "done"
    assert [r for r in hub.requests if r.headers.get("authorization")] and all(
        "/resolve/" in r.url.path for r in hub.requests if r.headers.get("authorization"))
    assert _ok(client.delete("/api/model-hub/token")) == {"enabled": True, "stored": False} and not secrets.exists()


def test_a_network_client_is_refused(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as client:
        for method, path in (("get", "/api/model-hub/overview"), ("post", "/api/model-hub/search"),
                             ("post", "/api/model-hub/downloads/start"), ("get", "/api/model-hub/downloads/stream"),
                             ("post", "/api/model-hub/scan"), ("post", "/api/model-hub/remote-code/approve"),
                             ("get", "/api/model-hub/token"), ("put", "/api/model-hub/token"),
                             ("delete", "/api/model-hub/token")):
            assert getattr(client, method)(path).status_code in (401, 403)
