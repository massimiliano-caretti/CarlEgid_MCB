"""
The chat_files capability through the real engine (engine/assistant/artifacts/runtime/chat_files.py): an artifact
reads the files uploaded to the chat that made it, read-only. Undeclared 403, a viewer who is not the owner 403
(unless the declaration opens it to viewers), a file of another chat 404, the size cap 413.
"""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from engine.assistant.artifacts.runtime import chat_files
from tests.support.fakes.artifact_core import FakeArtifactCore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "/api/artifacts/{}/runtime"
CSV = b"city,people\nRome,2800000\nMilan,1400000\n"


def _engine():
    from engine.main import create_app
    return create_app()


def _setup(app, local):
    services = app.state.services
    core = FakeArtifactCore()
    services.artifacts = core
    alice = services.users.register("alice", "correct-horse-1", "Alice")
    bob = services.users.register("bob", "correct-horse-2", "Bob")
    chat = services.conversations.create_conversation(title="Data", user_id=alice["id"])
    other = services.conversations.create_conversation(title="Other", user_id=alice["id"])
    services.files.save_bytes(chat["id"], "cities.csv", CSV)
    services.files.save_bytes(other["id"], "secret.csv", b"x,y\n1,2\n")
    return services, core, alice, bob, chat


def test_chat_files_reads_only_its_own_chat(isolated_settings):
    app = _engine()
    with TestClient(app, client=LOCAL) as local:
        services, core, alice, bob, chat = _setup(app, local)
        as_alice = {"Authorization": f"Bearer {services.users.create_session(alice['id'])}"}
        core.add("art1", alice["id"], {"chat_files": True})["conversation_id"] = chat["id"]
        url = BASE.format("art1")
        listed = local.get(f"{url}/chat-files", headers=as_alice)
        assert listed.status_code == 200, listed.text
        assert listed.json()["files"] == [{"name": "cities.csv", "type": "text/csv", "size": len(CSV)}]
        read = local.get(f"{url}/chat-files/read", params={"name": "cities.csv"}, headers=as_alice).json()
        assert base64.b64decode(read["base64"]) == CSV and read["type"] == "text/csv"
        # a file of another chat of the same owner: not found
        assert local.get(f"{url}/chat-files/read", params={"name": "secret.csv"}, headers=as_alice).status_code == 404
        # undeclared: 403
        core.add("art2", alice["id"], {"db": True})["conversation_id"] = chat["id"]
        assert local.get(f"{BASE.format('art2')}/chat-files", headers=as_alice).status_code == 403
        # an artifact made outside a chat: 404
        core.add("art3", alice["id"], {"chat_files": True})
        assert local.get(f"{BASE.format('art3')}/chat-files", headers=as_alice).status_code == 404


def test_chat_files_is_the_owners_unless_opened_and_capped(isolated_settings, monkeypatch):
    app = _engine()
    with TestClient(app, client=LOCAL) as local:
        services, core, alice, bob, chat = _setup(app, local)
        network = TestClient(app, client=LAN)
        network.headers["Authorization"] = f"Bearer {services.users.create_session(bob['id'])}"
        share = {"X-CarlEgid-Share": "tok-1"}
        core.add("art1", alice["id"], {"chat_files": True}, visibility="shared",
                 share_token="tok-1")["conversation_id"] = chat["id"]
        url = BASE.format("art1")
        assert network.get(f"{url}/chat-files", headers=share).status_code == 403
        core.records["art1"]["capabilities"] = {"chat_files": {"viewers": True}}
        assert network.get(f"{url}/chat-files/read", params={"name": "cities.csv"}, headers=share).status_code == 200
        monkeypatch.setattr(chat_files, "MAX_FILE_BYTES", 10)
        assert network.get(f"{url}/chat-files/read", params={"name": "cities.csv"}, headers=share).status_code == 413
        assert network.get(f"{url}/chat-files/read", params={"name": ""}, headers=share).status_code == 400
