"""
Record mode (engine/assistant/speech/recording.py, engine/api/routes/devices/record.py): chunks transcribed in the background with the
fast model, the accurate pass only when that model is on disk, the notes pass through the long-document reader into a
document artifact of the chat (waiting while a chat turn runs), action items to reminders / calendar events, consent required,
per-user ownership of every route, deletion only on the user's request. Speech and models are mocked.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactStore
from engine.llm.catalogue.model_queue import ModelQueue
from engine.storage.database import Database
from engine.assistant.speech.recording import (ACCURATE_PASS, DONE, QUEUED, RecordingService, RecordingStore, action_items,
                                     transcript_markdown)
from engine.assistant.speech.speech_to_text import ACCURATE, FAST

NOTES = """## Summary
The team reviewed the budget.

## Decisions
- Keep the current supplier

## Action items
- Send the revised budget to Anna (Marco, by Friday)
- [ ] Book the meeting room

## Open questions
- none
"""


# --------------------------------------------------------------------------- #
# Notes text
# --------------------------------------------------------------------------- #

def test_action_items_from_english_and_translated_headings():
    assert action_items(NOTES) == ["Send the revised budget to Anna (Marco, by Friday)", "Book the meeting room"]
    italian = "## Riepilogo\nx\n## Decisioni\n- nessuna\n## Azioni da fare\n- Chiamare il fornitore\n## Domande aperte\n- nessuna"
    assert action_items(italian) == ["Chiamare il fornitore"]
    # A heading the patterns do not know: the third of four sections
    unknown = "## A\nx\n## B\ny\n## C\n1. First task\n2) Second task\n## D\n- none"
    assert action_items(unknown) == ["First task", "Second task"]
    assert action_items("## Action items\n- none\n") == []
    assert action_items("no headings at all") == []


def test_transcript_markdown_has_one_timed_section_per_chunk():
    chunks = [{"index": 0, "text": "hello"}, {"index": 1, "text": ""}, {"index": 125, "text": "later"}]
    assert transcript_markdown(chunks, 30) == "## 00:00:00\n\nhello\n\n## 01:02:30\n\nlater"


# --------------------------------------------------------------------------- #
# Service (fake speech, fake model)
# --------------------------------------------------------------------------- #

class FakeStt:
    def __init__(self, accurate_on_disk: bool):
        self.accurate_on_disk = accurate_on_disk
        self.calls: list[tuple[bytes, str]] = []

    def model_name(self, quality=FAST):
        return "large-v3" if quality == ACCURATE else "small"

    def model_available(self, quality=FAST):
        return quality != ACCURATE or self.accurate_on_disk

    def transcribe(self, data, language=None, quality=FAST):
        self.calls.append((data, quality))
        return f"{quality}:{data.decode()}"


class FakeOllama:
    def __init__(self):
        self.prompts: list[str] = []

    async def chat(self, model, messages, think=False, options=None):
        self.prompts.append(messages[-1]["content"])
        return {"content": NOTES}


def notes_stores(tmp_path) -> dict:
    """A database and the artifact store the notes are written into (a document artifact of the chat)."""
    database = Database(tmp_path / "main.db")
    return {"database": database, "artifacts": ArtifactStore(database, tmp_path / "artifacts")}


def notes_text(services, artifact_id: str) -> str:
    return artifact_service(services).read(artifact_id, None, path="index.md")["content"]


def fake_services(tmp_path, accurate_on_disk=False, accurate_pass=True):
    settings = SimpleNamespace(
        speech=SimpleNamespace(record_chunk_s=30, record_max_minutes=10, record_accurate_pass=accurate_pass),
        memory=SimpleNamespace(summary_model="summary-model"),
        server=SimpleNamespace(model_queue_max_wait_s=900),
        paths=SimpleNamespace(data_dir=tmp_path))
    return SimpleNamespace(settings=settings, stt=FakeStt(accurate_on_disk), ollama=FakeOllama(), **notes_stores(tmp_path),
                           residency=SimpleNamespace(turn_active=False), scheduler=None,
                           model_queue=ModelQueue(enabled=lambda: False))


async def wait_for_state(service, recording_id, states, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        recording = service.store.get(recording_id)
        if recording["state"] in states:
            return recording
        await asyncio.sleep(0.02)
    raise AssertionError(f"state {service.store.get(recording_id)['state']} not in {states}")


@pytest.mark.asyncio
async def test_the_upload_route_writes_the_chunk_off_the_event_loop(tmp_path, monkeypatch):
    """Review 2026-10-29: add_chunk wrote up to 40 MB synchronously on the event loop (the route is async)."""
    from engine.assistant.speech import recording as recording_module
    from engine.assistant.speech.recording import RecordingError

    services = fake_services(tmp_path)
    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("c" * 32, None, "en")
    written_in = []
    real = recording_module.asyncio.to_thread

    async def to_thread(function, *args):
        written_in.append(getattr(function, "__name__", ""))
        return await real(function, *args)

    monkeypatch.setattr(recording_module.asyncio, "to_thread", to_thread)
    updated = await service.add_chunk_async(recording, 0, b"part one", "audio/webm")
    assert written_in[0] == "write_bytes" and updated["chunks"][0]["file"] == "chunk_00000.webm"
    assert service.store.chunk_path(recording, 0).read_bytes() == b"part one"

    async def stopped_meanwhile(function, *args):            # the recording stops while the chunk is written
        service.store.update(recording["id"], state="stopped")
        return await real(function, *args)

    monkeypatch.setattr(recording_module.asyncio, "to_thread", stopped_meanwhile)
    with pytest.raises(RecordingError):
        await service.add_chunk_async(service.store.get(recording["id"]), 1, b"late", "audio/webm")
    assert not service.store.chunk_path(recording, 1).exists() and len(service.store.get(recording["id"])["chunks"]) == 1


@pytest.mark.asyncio
async def test_chunks_are_transcribed_with_the_fast_model_and_notes_written_to_a_document_artifact(tmp_path):
    services = fake_services(tmp_path)
    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("c" * 32, None, "en")
    service.add_chunk(recording, 0, b"part one", "audio/webm;codecs=opus")
    service.add_chunk(recording, 1, b"part two", "audio/webm")
    await asyncio.sleep(0.1)
    live = service.store.get(recording["id"])
    assert [c["text"] for c in live["chunks"]] == ["fast:part one", "fast:part two"]      # the live transcript
    service.finish(service.store.get(recording["id"]), "English")
    done = await wait_for_state(service, recording["id"], {DONE, "error"})
    assert done["state"] == DONE, done
    assert all(quality == FAST for _, quality in services.stt.calls)       # accurate model not on disk: never used
    assert done["quality"] == FAST
    [document] = artifact_service(services).list(None, "mine")
    assert document["kind"] == "document" and document["conversation_id"] == "c" * 32
    assert notes_text(services, document["id"]) == NOTES.strip() and done["artifact_id"] == document["id"]
    assert done["document_title"] == document["title"] and document["title"].startswith("Notes of the recording of ")
    assert [a["text"] for a in done["actions"]] == action_items(NOTES)
    # The reader was asked for the four sections; the transcript (with its timed sections) is on disk
    assert any("Action items" in prompt for prompt in services.ollama.prompts)
    transcript = service.store.transcript_path(done).read_text(encoding="utf-8")
    assert "## 00:00:30\n\nfast:part two" in transcript


@pytest.mark.asyncio
async def test_accurate_pass_only_when_the_model_is_on_disk(tmp_path):
    services = fake_services(tmp_path, accurate_on_disk=True)
    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("d" * 32, None)
    service.add_chunk(recording, 0, b"words", "audio/ogg")
    await asyncio.sleep(0.05)
    service.finish(service.store.get(recording["id"]), "Italian")
    done = await wait_for_state(service, recording["id"], {DONE, "error"})
    assert [q for _, q in services.stt.calls] == [FAST, ACCURATE]
    assert done["quality"] == ACCURATE and done["chunks"][0]["text"] == "accurate:words"
    # With the setting off, the accurate model is not used even when present
    off = fake_services(tmp_path / "off", accurate_on_disk=True, accurate_pass=False)
    assert RecordingService(off).accurate_available() is False


@pytest.mark.asyncio
async def test_notes_pass_waits_while_a_chat_turn_runs(tmp_path):
    services = fake_services(tmp_path)
    services.residency.turn_active = True
    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("e" * 32, None)
    service.add_chunk(recording, 0, b"talk", "audio/webm")
    await asyncio.sleep(0.05)
    service.finish(service.store.get(recording["id"]), "English")
    queued = await wait_for_state(service, recording["id"], {QUEUED})
    assert queued["detail_key"] == "Waiting for the model: the notes come next"
    await asyncio.sleep(0.1)
    assert services.ollama.prompts == []                     # nothing sent to the model while the turn runs
    services.residency.turn_active = False
    done = await wait_for_state(service, recording["id"], {DONE})
    assert done["artifact_id"]


@pytest.mark.asyncio
async def test_chunk_limits_and_stopped_recording(tmp_path):
    from engine.assistant.speech.recording import RecordingError

    services = fake_services(tmp_path)
    service = RecordingService(services, busy_recheck_s=0.02)
    recording = service.start("f" * 32, None)
    with pytest.raises(RecordingError):
        service.add_chunk(recording, service.max_chunks(30), b"x", "audio/webm")      # beyond record_max_minutes
    with pytest.raises(RecordingError):
        service.add_chunk(recording, 0, b"", "audio/webm")
    service.finish(recording, "English")
    with pytest.raises(RecordingError):
        service.add_chunk(service.store.get(recording["id"]), 0, b"late", "audio/webm")
    done = await wait_for_state(service, recording["id"], {DONE})
    assert done["error_key"] == "Nothing was heard in the recording" and done["artifact_id"] is None


def test_store_rejects_invalid_ids(tmp_path):
    store = RecordingStore(tmp_path)
    assert store.get("../../etc") is None
    assert store.list_for_conversation("../x") == []


# --------------------------------------------------------------------------- #
# Routes: consent, ownership, actions, deletion
# --------------------------------------------------------------------------- #

@pytest.fixture()
def app_clients(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        registered = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()
        services = app.state.services
        services.stt = FakeStt(accurate_on_disk=False)
        fake = FakeOllama()
        services.ollama.chat = fake.chat
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield local, network, {"Authorization": f"Bearer {registered['token']}"}, services


def poll_until(client, path, states, headers=None, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = client.get(path, headers=headers or {}).json()
        if state.get("state") in states:
            return state
        time.sleep(0.05)
    raise AssertionError(state)


def test_record_routes_end_to_end_and_access_rules(app_clients):
    local, network, mario, services = app_clients
    chat = services.conversations.create_conversation(user_id=None)
    # Consent is required
    refused = local.post("/api/record/start", json={"conversation_id": chat["id"]})
    assert refused.status_code == 400
    started = local.post("/api/record/start", json={"conversation_id": chat["id"], "consent": True, "language": "en"})
    assert started.status_code == 200, started.text
    recording = started.json()
    assert recording["chunk_s"] == services.settings.speech.record_chunk_s and "user_id" not in recording
    rid = recording["id"]
    for index, text in enumerate([b"first part", b"second part"]):
        response = local.post(f"/api/record/{rid}/chunk", data={"index": str(index)},
                              files={"audio": (f"chunk-{index}.webm", text, "audio/webm")})
        assert response.status_code == 200, response.text

    # Another user (from the network) sees nothing of it and cannot act on it
    assert network.post("/api/record/start", json={"conversation_id": chat["id"], "consent": True},
                        headers=mario).status_code == 404
    for method, path in (("get", f"/api/record/{rid}"), ("post", f"/api/record/{rid}/stop"),
                         ("get", f"/api/record/{rid}/transcript"), ("delete", f"/api/record/{rid}"),
                         ("get", f"/api/record/conversation/{chat['id']}")):
        assert getattr(network, method)(path, headers=mario).status_code == 404, path
    assert network.post(f"/api/record/{rid}/chunk", data={"index": "2"}, files={"audio": ("c.webm", b"x", "audio/webm")},
                        headers=mario).status_code == 404

    stopped = local.post(f"/api/record/{rid}/stop", json={"language": "en"})
    assert stopped.status_code == 200, stopped.text
    done = poll_until(local, f"/api/record/{rid}", {"done", "error"})
    assert done["state"] == "done", done
    assert [c["text"] for c in done["chunks"]] == ["fast:first part", "fast:second part"]
    document = local.get(f"/api/artifacts/{done['artifact_id']}").json()
    assert document["conversation_id"] == chat["id"] and "## Action items" in notes_text(services, document["id"])
    assert local.get(f"/api/record/{rid}/transcript").text.startswith("## 00:00:00\n\nfast:first part")
    assert [item["id"] for item in local.get(f"/api/record/conversation/{chat['id']}").json()] == [rid]

    # Action items: a reminder and a calendar event, confirmed in the dialog
    assert network.post(f"/api/record/{rid}/actions/0", json={"kind": "reminder", "title": "x", "at": "2099-01-01T09:00"},
                        headers=mario).status_code == 404
    reminder = local.post(f"/api/record/{rid}/actions/0", json={"kind": "reminder", "title": "Send the budget",
                                                                "at": "2099-01-01T09:00"})
    assert reminder.status_code == 200, reminder.text
    tasks = services.scheduler.tasks.list(None)
    assert [(t["title"], t["kind"]) for t in tasks] == [("Send the budget", "reminder")]
    event = local.post(f"/api/record/{rid}/actions/1", json={"kind": "event", "title": "Room", "at": "2099-01-02T10:00"})
    assert event.status_code == 200, event.text
    assert [a["done"] for a in local.get(f"/api/record/{rid}").json()["actions"]] == ["reminder", "event"]
    assert local.post(f"/api/record/{rid}/actions/9", json={"kind": "event", "title": "x", "at": "2099-01-02T10:00"}).status_code == 404
    assert local.post(f"/api/record/{rid}/actions/0", json={"kind": "other", "title": "x", "at": "2099-01-02T10:00"}).status_code == 400
    assert local.post(f"/api/record/{rid}/actions/0", json={"kind": "reminder", "title": "x", "at": "2000-01-02T10:00"}).status_code == 400

    # Deleted only on the owner's request: the audio and the transcript go, the notes document stays
    folder = services.recordings.store._folder(chat["id"], rid)           # in its chat's home (media_places.py)
    assert folder.is_dir() and any(folder.glob("chunk_*.webm"))
    assert local.delete(f"/api/record/{rid}").json() == {"deleted": True}
    assert not folder.exists() and services.artifacts.get(done["artifact_id"]) is not None
    assert local.get(f"/api/record/{rid}").status_code == 404


def test_network_user_records_in_their_own_chat(app_clients):
    local, network, mario, services = app_clients
    mario_id = services.users.find_by_username("mario")["id"]
    chat = services.conversations.create_conversation(user_id=mario_id)
    started = network.post("/api/record/start", json={"conversation_id": chat["id"], "consent": True}, headers=mario)
    assert started.status_code == 200, started.text
    rid = started.json()["id"]
    assert network.get(f"/api/record/{rid}", headers=mario).status_code == 200
    assert local.get(f"/api/record/{rid}").status_code == 404           # not even the owner of CarlEgid
