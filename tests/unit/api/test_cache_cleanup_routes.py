"""
The cache cleanup's routes through the real engine (UNS-25, engine/api/routes/system/cache_cleanup.py), under the
response-contract guard: the owner's catalog without any disk walk, the sizes streamed item by item (waiting while a
chat turn runs), a plan that names exact moves and a one-time token, the free that moves them into the Trash (a
folder made again empty, a log in use left, the user's files untouched, the entry restorable), the refusals while
busy, with an unknown item or an old token, and a network user kept out.
"""

from __future__ import annotations

import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from tests.unit.api.test_artifact_routes import LAN, _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


@pytest.fixture
def data(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    data_dir = isolated_settings.paths.data_dir
    (data_dir / "cache" / "summaries").mkdir(parents=True)
    (data_dir / "cache" / "summaries" / "a.json").write_text("x" * 5000)
    (data_dir / "logs").mkdir(parents=True)
    old = data_dir / "logs" / "old.log"
    old.write_text("old")
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    (data_dir / "logs" / "carlegid.log").write_text("being written")
    (data_dir / "files").mkdir(parents=True, exist_ok=True)
    (data_dir / "files" / "mine.txt").write_text("the user's own")
    return data_dir


def test_catalog_sizes_plan_and_free_into_the_trash(data, tmp_path):
    with _client() as client:
        client.app.state.services.settings.comfyui.root_dir = tmp_path / "comfy"
        view = _ok(client.get("/api/cache-cleanup"))
        items = {item["id"]: item for item in view["items"]}
        assert items["data:cache"]["chosen"] and items["data:cache"]["last"] is None and view["busy"] == ""
        assert items["hf:hub"]["protected"] and not items["data:logs"]["chosen"]

        response = client.get("/api/cache-cleanup/sizes")
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        sizes = {event["id"]: event for event in events if event["type"] == "size"}
        assert events[-1]["type"] == "done" and set(sizes) == set(items)
        assert sizes["data:cache"]["files"] == 1 and sizes["data:cache"]["bytes"] >= 5000
        assert _ok(client.get("/api/cache-cleanup"))["items"][0]["last"]["files"] == 1      # remembered

        plan = _ok(client.post("/api/cache-cleanup/plan", json={"items": ["data:cache", "data:logs", "hf:hub"]}))
        planned = {item["id"]: item for item in plan["items"]}
        assert planned["data:cache"]["paths"] == [str(data / "cache")]
        assert planned["data:logs"]["paths"] == [str(data / "logs" / "old.log")] and planned["data:logs"]["kept"] == 1
        assert [entry["item"] for entry in plan["refused"]] == ["hf:hub"]
        assert (data / "cache" / "summaries" / "a.json").exists()                  # a plan moves nothing

        freed = _ok(client.post("/api/cache-cleanup/free", json={"token": plan["token"]}))
        assert len(freed["moved"]) == 2 and freed["failed"] == [] and freed["bytes"] >= 5000
        assert (data / "cache").is_dir() and not any((data / "cache").iterdir())   # made again, empty
        assert not (data / "logs" / "old.log").exists() and (data / "logs" / "carlegid.log").exists()
        assert (data / "files" / "mine.txt").read_text() == "the user's own"
        trash = _ok(client.get("/api/trash"))["entries"]
        assert {entry["original"] for entry in trash} == {str(data / "cache"), str(data / "logs" / "old.log")}
        assert client.post("/api/cache-cleanup/free", json={"token": plan["token"]}).status_code == 410   # once
        entry = next(entry for entry in trash if entry["original"].endswith("old.log"))
        _ok(client.post(f"/api/trash/{entry['id']}/restore"))
        assert (data / "logs" / "old.log").read_text() == "old"


def test_nothing_runs_while_a_turn_is_running(data, tmp_path, monkeypatch):
    with _client() as client:
        client.app.state.services.settings.comfyui.root_dir = tmp_path / "comfy"
        runner = client.app.state.chat_runner
        monkeypatch.setattr(runner, "active_conversations", lambda *args, **kwargs: ["c1"])
        assert _ok(client.get("/api/cache-cleanup"))["busy"]
        assert client.post("/api/cache-cleanup/plan", json={"items": ["data:cache"]}).status_code == 409
        assert client.post("/api/cache-cleanup/free", json={"token": "anything"}).status_code == 409
        assert (data / "cache" / "summaries" / "a.json").exists()


def test_the_measurement_waits_for_the_turn(data, isolated_settings, tmp_path):
    import asyncio

    from engine.api.routes.system import cache_cleanup

    class Runner:
        def __init__(self):
            self.asked = 0

        def active_conversations(self, *args, **kwargs):
            self.asked += 1
            return ["c1"] if self.asked <= 2 else []

    isolated_settings.comfyui.root_dir = tmp_path / "comfy"
    services = type("Services", (), {"settings": isolated_settings, "household": None, "personality": None})()

    async def collect():
        return [json.loads(chunk[6:]) async for chunk in cache_cleanup.size_events(services, Runner(), wait_s=0.01)]

    events = asyncio.run(collect())
    assert events[0]["type"] == "waiting" and [e["type"] for e in events].count("waiting") == 1
    assert events[-1]["type"] == "done"


def test_bad_requests_and_network_users(data):
    with _client() as client:
        assert client.post("/api/cache-cleanup/plan", json={"items": ["data:files"]}).status_code == 400
        assert client.post("/api/cache-cleanup/plan", json={"items": ["/etc"]}).status_code == 400
        assert client.post("/api/cache-cleanup/free", json={"token": "never-made"}).status_code == 410
        _register(client, "first")                         # the first account is the owner's (admin)
        headers = _register(client, "visitor")
        lan = TestClient(client.app, client=LAN)
        assert lan.get("/api/cache-cleanup").status_code in (401, 403)
        assert lan.get("/api/cache-cleanup", headers=headers).status_code == 403
        assert lan.post("/api/cache-cleanup/plan", json={"items": ["data:cache"]}, headers=headers).status_code == 403
