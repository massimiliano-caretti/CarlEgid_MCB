"""
Browsing memory: the pages asked about through the browser extension WITH their text are kept, with their date, in
the user's "Browsing" document collection, searchable later through the document search. Opt-in twice (the owner's
setting, off by default, and a per-user switch, off by default); per user; never stored when off; entries removable.
Offline: a deterministic embedder stands in for the embedding model, the background indexing job is run inline.
"""

import asyncio
import json
import re
import zlib
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
DIM = 64
BASE = "/api/integrations/browser-extension/browsing"


def fake_vector(text: str) -> list[float]:
    vector = np.zeros(DIM, dtype=np.float32)
    for word in re.findall(r"[a-z]+", text.lower()):
        if len(word) > 2:
            vector[zlib.crc32(word.encode()) % DIM] += 1.0
    vector[0] += 0.05
    return vector.tolist()


class FakeEmbedder:
    def __init__(self):
        self.calls = 0

    async def embed(self, model, texts):
        self.calls += len(texts)
        return [fake_vector(text) for text in texts]


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


@pytest.fixture()
def wired(app):
    """Fake turn, fake embedder, background indexing jobs recorded (run on demand with run_jobs())."""
    services = app.state.services
    turns, jobs = [], []

    async def fake_stream(request, detach_on_disconnect=True):
        turns.append(request)
        yield 'data: {"type": "done"}\n\n'

    app.state.chat_runner.stream_turn = fake_stream
    embedder = FakeEmbedder()
    services.knowledge._client = embedder
    services.scheduler.start_background_job = lambda title, kind, user_id, work: jobs.append(work) or "job"

    def run_jobs():
        while jobs:
            asyncio.run(jobs.pop(0)(_noop))

    return services, turns, jobs, run_jobs, embedder


async def _noop(_text):
    return None


def offer(services, value=True):
    services.settings.integrations["browser_extension"] = {**(services.settings.integrations.get("browser_extension") or {}),
                                                           "browsing_memory": value}


def pair(client, headers=None):
    response = client.post("/api/integrations/browser-extension/token", json={"language": "en"}, headers=headers or {})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def register(client, username):
    response = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def ask(client, headers, url, title, text):
    response = client.post("/api/browser/ask", headers=headers, json={
        "action": "page_question", "question": "What is it about?", "page_title": title, "page_url": url, "page_text": text})
    assert response.status_code == 200, response.text


ARTICLE = "Photosynthesis in desert plants: how cactus species store carbon dioxide at night and close stomata by day."


def test_off_by_default_nothing_is_stored(app, wired):
    services, turns, jobs, run_jobs, embedder = wired
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    status = local.get(BASE).json()
    assert status == {"offered": False, "enabled": False, "entries": []}
    assert local.put(BASE, json={"enabled": True}).status_code == 403          # the owner does not offer it
    ask(local, headers, "https://science.example/cactus", "Cactus", ARTICLE)
    assert not jobs and embedder.calls == 0
    assert not (services.settings.paths.data_dir / "knowledge_browsing").exists()
    assert not services.database.query("SELECT 1 FROM knowledge_sources WHERE kind = 'browsing'")

    offer(services)                                    # offered, but the user's switch is still off
    assert local.get(BASE).json()["enabled"] is False
    ask(local, headers, "https://science.example/cactus", "Cactus", ARTICLE)
    assert not jobs and not services.database.query("SELECT 1 FROM knowledge_sources WHERE kind = 'browsing'")


def test_kept_page_is_searchable_with_its_date_and_removable(app, wired):
    services, turns, jobs, run_jobs, embedder = wired
    offer(services)
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    assert local.put(BASE, json={"enabled": True}).json() == {"enabled": True}
    ask(local, headers, "https://science.example/cactus", "Cactus at night", ARTICLE)
    ask(local, headers, "https://news.example/rates", "Interest rates", "The central bank kept interest rates unchanged.")
    # A question without the page text (title + address only) is never kept
    local.post("/api/browser/ask", headers=headers, json={"action": "page_question", "question": "q", "page_url": "https://x.example"})
    assert len(jobs) == 2
    run_jobs()
    assert embedder.calls > 0

    entries = local.get(BASE).json()["entries"]
    assert {e["title"] for e in entries} == {"Cactus at night", "Interest rates"}
    today = datetime.now().strftime("%Y-%m-%d")
    assert all(e["read_at"].startswith(today) for e in entries)

    # The existing document search finds it, in the user's "Browsing" collection, with the reading date
    collection = services.knowledge.find_collection("Browsing", None)
    assert collection is not None
    hits = asyncio.run(services.knowledge.search("cactus stomata carbon dioxide night", None, rerank=False,
                                                 collection_id=collection["id"]))
    assert hits and "Cactus at night" in (hits[0].title or hits[0].header) and hits[0].date == today
    assert "https://science.example/cactus" in hits[0].text or "cactus" in hits[0].text.lower()

    # Read again: one copy (the newest), not two
    ask(local, headers, "https://science.example/cactus", "Cactus at night", ARTICLE + " Updated.")
    run_jobs()
    assert len(local.get(BASE).json()["entries"]) == 2

    cactus = next(e for e in local.get(BASE).json()["entries"] if e["title"] == "Cactus at night")
    assert local.delete(f"{BASE}/{cactus['id']}").json() == {"removed": True}
    run_jobs()
    assert [e["title"] for e in local.get(BASE).json()["entries"]] == ["Interest rates"]
    hits = asyncio.run(services.knowledge.search("cactus stomata", None, rerank=False, collection_id=collection["id"]))
    assert all("cactus" not in hit.text.lower() for hit in hits)
    assert local.delete(f"{BASE}/{cactus['id']}").status_code == 404
    assert local.delete(f"{BASE}/..%2F..%2Fetc").status_code == 404           # only ids of the user's pages

    # Turned off: no new page; the kept ones stay listed until removed
    local.put(BASE, json={"enabled": False})
    ask(local, headers, "https://other.example/a", "Other", "Something else entirely.")
    assert not jobs and len(local.get(BASE).json()["entries"]) == 1


def test_secrets_are_masked_in_the_kept_page(app, wired):
    services, turns, jobs, run_jobs, embedder = wired
    offer(services)
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    local.put(BASE, json={"enabled": True})
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    ask(local, headers, "https://dev.example/settings", "Settings", f"Your token: {secret}")
    folder = next((services.settings.paths.data_dir / "knowledge_browsing").iterdir())
    saved = next(folder.glob("*.md")).read_text(encoding="utf-8")
    assert secret not in saved and "Address: https://dev.example/settings" in saved


def test_per_user(app, wired):
    """Each user has their own switch, pages and collection; one cannot list or remove another's pages."""
    services, turns, jobs, run_jobs, embedder = wired
    offer(services)
    lan = TestClient(app, client=LAN)
    anna, anna_session = register(lan, "anna")
    luca, luca_session = register(lan, "luca")
    anna_extension = pair(lan, anna_session)
    luca_extension = pair(lan, luca_session)
    assert lan.put(BASE, json={"enabled": True}, headers=anna_session).status_code == 200
    ask(lan, anna_extension, "https://a.example/private", "Anna's page", "Anna private reading about gardening tomatoes.")
    ask(lan, luca_extension, "https://l.example/page", "Luca's page", "Luca reading that must not be kept.")
    run_jobs()

    anna_entries = lan.get(BASE, headers=anna_session).json()["entries"]
    assert [e["title"] for e in anna_entries] == ["Anna's page"]
    assert lan.get(BASE, headers=luca_session).json() == {"offered": True, "enabled": False, "entries": []}
    assert lan.delete(f"{BASE}/{anna_entries[0]['id']}", headers=luca_session).status_code == 404
    assert len(lan.get(BASE, headers=anna_session).json()["entries"]) == 1
    assert lan.get(BASE).status_code == 401                                    # no guest from the network

    sources = services.knowledge.list_sources(anna["id"])
    assert [s["kind"] for s in sources] == ["browsing"]
    assert services.knowledge.list_sources(luca["id"]) == []
    hits = asyncio.run(services.knowledge.search("gardening tomatoes", luca["id"], rerank=False))
    assert hits == []


def test_removing_the_source_removes_the_saved_pages(app, wired):
    services, turns, jobs, run_jobs, embedder = wired
    offer(services)
    local = TestClient(app, client=LOCAL)
    headers = pair(local)
    local.put(BASE, json={"enabled": True})
    ask(local, headers, "https://a.example", "A", "Some page text about rivers.")
    run_jobs()
    source = next(s for s in services.knowledge.list_sources(None) if s["kind"] == "browsing")
    folder = services.settings.paths.data_dir / "knowledge_browsing" / source["id"]
    assert folder.is_dir()
    assert services.knowledge.remove_source(source["id"], None)
    assert not folder.exists() and local.get(BASE).json()["entries"] == []


def test_setting_documented():
    from engine.core.settings import INTEGRATION_DEFAULTS

    assert INTEGRATION_DEFAULTS["browser_extension"]["browsing_memory"] is False
    import yaml
    from pathlib import Path

    config = yaml.safe_load((Path(__file__).resolve().parents[3] / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert config["integrations"]["browser_extension"]["browsing_memory"] is False
    assert json.dumps(config["integrations"]["browser_extension"])
