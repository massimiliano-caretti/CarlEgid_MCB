"""
UNS-11: the Media studio's routes through the real engine (under the response-contract guard), with a stand-in voice
(no Piper, no GPU, nothing downloaded): the catalogue makes the account's studio chat once and reports each action;
an action runs the chat's own tool in the background and its file lands in the studio chat's outputs, served like
any chat file; a file of another chat, an unknown action, a missing file and an empty text are refused before
anything runs; a running job stops; the temporary studio chat keeps its files in its TEMPORARY_CHAT folder and ends
with everything; a network user has his own studio and the network text limit.
"""

from __future__ import annotations

import time
import wave
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

LAN = ("192.168.1.50", 50001)


def _wav(seconds: float = 0.1) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * int(8000 * seconds))
    return buffer.getvalue()


def _finished(client, job_id: str, headers=None, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = next(job for job in _ok(client.get("/api/media-studio/jobs", headers=headers))["jobs"]
                     if job["id"] == job_id)
        if found["state"] not in ("waiting", "running"):
            return found
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} still running")


@pytest.fixture
def studio(isolated_settings, monkeypatch):
    from engine.api.media_studio import jobs, studio_chat

    monkeypatch.setattr(jobs, "_REGISTRY", None)                  # each test its own jobs and temporary chats
    monkeypatch.setattr(studio_chat, "_temporary", {})
    with _client() as client:
        services = client.app.state.services
        monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, **kw: _wav())
        yield client, services, isolated_settings


def test_the_catalogue_makes_one_studio_chat_and_reports_every_action(studio):
    client, services, _ = studio
    first = _ok(client.get("/api/media-studio/catalog"))
    again = _ok(client.get("/api/media-studio/catalog"))
    assert first["chat"] == again["chat"] and first["chat"]["temporary"] is False and first["owner"] is True
    operations = {entry["id"]: entry for entry in first["operations"]}
    assert {"speak", "clone", "music", "transcribe", "edit_trim", "separate_stems", "convert", "translate_text",
            "video_generate", "video_subtitles"} <= set(operations)
    assert operations["speak"]["available"] is True and operations["speak"]["tool"] == "text_to_audio"
    assert all({"available", "missing", "consent"} <= set(entry) for entry in operations.values())
    assert first["files"] == [] and first["limits"]["tts_max_chars"] is None
    listed = services.conversations.list_conversations(user_id=None)
    assert first["chat"]["id"] not in [chat["id"] for chat in listed]           # never in Recents


def test_an_action_runs_the_chats_tool_and_its_file_lands_in_the_studio_chat(studio):
    client, services, settings = studio
    chat = _ok(client.get("/api/media-studio/catalog"))["chat"]["id"]
    started = client.post("/api/media-studio/run", json={"operation": "speak", "chat_id": chat,
                                                          "args": {"text": "Hello there", "format": "wav"}})
    assert started.status_code == 202 and started.json()["job"]["state"] in ("waiting", "running")
    job = _finished(client, started.json()["job"]["id"])
    assert job["state"] == "done", job
    assert [file["kind"] for file in job["files"]] == ["audio"] and job["files"][0]["name"].endswith(".wav")
    assert str(settings.paths.data_dir) not in job["text"]
    info = services.files.get(job["files"][0]["id"])
    assert info["conversation_id"] == chat and "/outputs/" in info["path"] and Path(info["path"]).is_file()
    assert client.get(job["files"][0]["url"]).status_code == 200
    files = _ok(client.get("/api/media-studio/catalog"))["files"]
    assert [file["id"] for file in files] == [job["files"][0]["id"]]


def test_refusals_before_anything_runs(studio):
    client, services, _ = studio
    chat = _ok(client.get("/api/media-studio/catalog"))["chat"]["id"]
    other = services.conversations.create_conversation(title="other", user_id=None)
    foreign = services.files.save_bytes(other["id"], "voice.wav", _wav(), origin="upload")
    run = lambda body: client.post("/api/media-studio/run", json={"chat_id": chat, **body})   # noqa: E731
    assert run({"operation": "transcribe", "files": {"file": foreign["id"]}, "args": {"quality": "fast"}}).status_code == 404
    assert run({"operation": "nothing"}).status_code == 404
    assert run({"operation": "convert", "args": {"format": "mp3"}}).status_code == 400
    assert client.post("/api/media-studio/run", json={"operation": "speak", "chat_id": other["id"],
                                                      "args": {"text": "x"}}).status_code == 404
    empty = run({"operation": "speak", "args": {"text": ""}})
    assert empty.status_code == 202
    assert _finished(client, empty.json()["job"]["id"])["state"] == "failed"
    assert client.post("/api/media-studio/jobs/unknown/stop").status_code == 404


def test_a_running_job_stops(studio, monkeypatch):
    client, services, _ = studio
    monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, **kw: time.sleep(1.5) or _wav())
    chat = _ok(client.get("/api/media-studio/catalog"))["chat"]["id"]
    job = client.post("/api/media-studio/run", json={"operation": "speak", "chat_id": chat,
                                                      "args": {"text": "slow", "format": "wav"}}).json()["job"]
    time.sleep(0.2)
    assert _ok(client.post(f"/api/media-studio/jobs/{job['id']}/stop"))["ok"] is True
    assert _finished(client, job["id"])["state"] == "stopped"


def test_the_temporary_studio_keeps_its_files_in_its_own_folder_and_ends_with_them(studio):
    client, services, settings = studio
    catalog = _ok(client.get("/api/media-studio/catalog?temporary=true"))
    chat = catalog["chat"]["id"]
    assert catalog["chat"]["temporary"] is True
    assert _ok(client.get("/api/media-studio/catalog?temporary=true"))["chat"]["id"] == chat
    assert _ok(client.get("/api/media-studio/catalog"))["chat"]["id"] != chat
    job = client.post("/api/media-studio/run", json={"operation": "speak", "chat_id": chat,
                                                      "args": {"text": "nothing kept", "format": "wav"}}).json()["job"]
    done = _finished(client, job["id"])
    assert done["state"] == "done" and done["temporary"] is True
    path = Path(services.files.get(done["files"][0]["id"])["path"])
    assert "TEMPORARY_CHAT" in path.parts and chat in path.parts
    assert _ok(client.delete(f"/api/media-studio/temporary/{chat}"))["ok"] is True
    assert not path.exists() and services.conversations.get_conversation(chat) is None
    assert services.files.get(done["files"][0]["id"]) is None
    assert client.delete(f"/api/media-studio/temporary/{chat}").status_code == 404


def test_a_network_user_has_his_own_studio_and_the_network_limits(studio):
    client, services, _ = studio
    owner_chat = _ok(client.get("/api/media-studio/catalog"))["chat"]["id"]
    lan = TestClient(client.app, client=LAN)
    lan.portal = client.portal                     # the engine's one event loop: the job outlives the request
    token = lan.post("/api/auth/register", json={"username": "studio_user", "password": "segreta123-test-passphrase"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    catalog = _ok(lan.get("/api/media-studio/catalog", headers=headers))
    assert catalog["owner"] is False and catalog["chat"]["id"] != owner_chat and catalog["limits"]["tts_max_chars"]
    assert lan.post("/api/media-studio/run", headers=headers, json={"operation": "speak", "chat_id": owner_chat,
                                                                     "args": {"text": "x"}}).status_code == 404
    too_long = "a" * (catalog["limits"]["tts_max_chars"] + 1)
    assert lan.post("/api/media-studio/run", headers=headers, json={"operation": "speak", "chat_id": catalog["chat"]["id"],
                                                                     "args": {"text": too_long}}).status_code == 413
    job = lan.post("/api/media-studio/run", headers=headers, json={"operation": "speak", "chat_id": catalog["chat"]["id"],
                                                                    "args": {"text": "mine", "format": "wav"}}).json()["job"]
    assert _finished(lan, job["id"], headers)["state"] == "done"
    assert [j["id"] for j in _ok(client.get("/api/media-studio/jobs"))["jobs"]] == []          # never the owner's list
