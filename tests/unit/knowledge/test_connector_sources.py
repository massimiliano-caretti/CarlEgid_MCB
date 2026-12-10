"""
Document connectors as sources of the knowledge index (PC-4.5): the mirror (engine/knowledge/connector_source.py:
flat safe names, the limits per file / per sync / per source, the cursor that moves only when every change was
applied, the leftovers of a crash removed) and the whole path through the API against local fake servers
(tests/support/fake_document_services.py): add a OneDrive folder and a Confluence space, index and search them, a
change and a deletion followed, a too-large file named in the notice, a refused credential reported without stopping
the hourly refresh, nothing written outside the mirror, the mirror removed with the source.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.knowledge.connector_source import (
    MB, STATE_FILE, ItemFailed, Listing, RemoteItem, SyncLimits, _inside, local_name, read_state, sync_mirror,
)
from tests.support import fake_document_services as fake

LOCAL = ("127.0.0.1", 50000)


def run(coro):
    return asyncio.run(coro)


class Provider:
    """A provider over a dict: id -> (name, version, content, size the listing claims or None)."""

    label = "Fake"

    def __init__(self, items: dict, cursor: str = "c1"):
        self.items, self.cursor, self.downloads, self.failing = items, cursor, [], set()

    async def listing(self, cursor):
        return Listing([RemoteItem(i, name, version, size) for i, (name, version, _, size) in self.items.items()],
                       complete=True, cursor=self.cursor)

    async def download(self, item, write):
        self.downloads.append(item.id)
        if item.id in self.failing:
            raise ItemFailed("HTTP 404, not found")
        content = self.items[item.id][2]
        for start in range(0, len(content), 1000):
            write(content[start:start + 1000])


def names(target: Path) -> set[str]:
    return {path.name for path in target.iterdir()}


def test_local_names_are_flat_and_never_leave_the_mirror(tmp_path):
    for hostile in ("../../etc/passwd", "/abs/olute.txt", ".hidden", "a\\b.txt", "..", "", "x" * 300 + ".pdf"):
        name = local_name(RemoteItem("id-" + hostile, hostile, "1"))
        assert "/" not in name and "\\" not in name and not name.startswith(".") and len(name) < 120
        assert _inside(tmp_path, name).parent == tmp_path
    assert local_name(RemoteItem("A", "Report.DOCX", "1")) != local_name(RemoteItem("B", "Report.DOCX", "1"))
    assert local_name(RemoteItem("A", "Report.DOCX", "1")).endswith(".docx")
    for refused in ("../x", ".state", "a/b", ""):
        with pytest.raises(ValueError):
            _inside(tmp_path, refused)


def test_limits_per_file_per_sync_and_per_source(tmp_path):
    items = {"small": ("a.txt", "1", b"a" * 500, 500), "claimed": ("big.iso", "1", b"", 3 * MB),
             "unknown": ("export.docx", "1", b"x" * (2 * MB), None), "b1": ("b.txt", "1", b"b" * 1500, 1500),
             "b2": ("c.txt", "1", b"c" * 1500, None)}
    provider = Provider(items)
    limits = SyncLimits(max_file_bytes=2000, max_sync_bytes=2600, max_items=10)
    stats = run(sync_mirror(provider, tmp_path, limits))
    assert (stats["added"], stats["too_large"], stats["deferred"]) == (2, 2, 1)
    assert "claimed" not in provider.downloads                     # its claimed size was enough to skip it
    assert {name for name, _ in stats["skipped"]} == {"big.iso", "export.docx"}
    assert read_state(tmp_path)["cursor"] == ""                    # something was deferred: the cursor stays
    assert not any(name.startswith(".part-") for name in names(tmp_path))
    stats = run(sync_mirror(provider, tmp_path, limits))             # the rest at the next sync
    assert stats["added"] == 1 and stats["deferred"] == 0 and read_state(tmp_path)["cursor"] == "c1"
    few = run(sync_mirror(Provider(items), tmp_path / "few", SyncLimits(max_items=2)))
    assert few["over_limit"] == 3 and few["added"] == 2


def test_failed_items_are_counted_and_leftovers_removed(tmp_path):
    provider = Provider({"a": ("a.txt", "1", b"aaa", 3), "b": ("b.txt", "1", b"bbb", 3)})
    provider.failing = {"b"}
    (tmp_path / ".part-crashed").write_bytes(b"half")                # a download cut by a crash
    (tmp_path / "stray.txt").write_bytes(b"not in the state")
    stats = run(sync_mirror(provider, tmp_path, SyncLimits()))
    assert stats["failed"] == 1 and stats["skipped"] == [("b.txt", "HTTP 404, not found")]
    assert names(tmp_path) == {STATE_FILE, local_name(RemoteItem("a", "a.txt", "1"))}
    provider.items["a"] = ("renamed.txt", "2", b"new", 3)            # renamed and changed on the service
    run(sync_mirror(provider, tmp_path, SyncLimits()))
    assert names(tmp_path) == {STATE_FILE, local_name(RemoteItem("a", "renamed.txt", "2"))}


# --------------------------------------------------------------------------- #
# The whole path: API, index, search, hourly refresh
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        yield client


def test_connector_sources_are_mirrored_indexed_and_kept_in_sync(api, monkeypatch, tmp_path):
    from engine.integrations.connectors.doc_sync import ConnectorSyncer

    services, knowledge = api.services, api.services.knowledge
    monkeypatch.setenv("CARLEGID_CONNECTOR_MICROSOFT365", "graph-token")
    monkeypatch.setenv("CARLEGID_CONNECTOR_CONFLUENCE", "conf-pat")
    graph, wiki = fake.FakeGraph(), fake.FakeConfluence()
    graph.put("F1", "Offers", folder=True)
    graph.put("A1", "roof.txt", b"The offer for the roof repair is 1200 euro, valid until March.", parent="F1")
    graph.put("B2", "garden.txt", b"The garden fence costs 300 euro.", parent="F1")
    graph.put("C3", "scan.pdf", b"x", parent="F1")
    graph.sizes["C3"] = 40 * MB
    wiki.put("7", "Kick-off", "<p>The project kick-off meeting is on Monday at nine in room B.</p>")
    off = ConnectorSyncer(fake.settings(services.settings.paths.data_dir), transport=fake.services())
    knowledge.connector_syncer = off
    listed = api.get("/api/knowledge/connectors").json()["services"]
    assert [row["service"] for row in listed] == ["onedrive", "sharepoint", "gdrive", "confluence"]
    assert not any(row["ready"] for row in listed)
    refused = api.post("/api/knowledge/connector", json={"service": "onedrive", "location": "Offers"})
    assert refused.status_code == 409 and "Microsoft 365" in refused.json()["detail"]

    settings = fake.settings(services.settings.paths.data_dir, microsoft365={"enabled": True},
                             confluence={"enabled": True, "url": "https://wiki.example.org"})
    knowledge.connector_syncer = ConnectorSyncer(settings, transport=fake.services(graph=graph, confluence=wiki))

    async def embed(model, texts):
        return [[float(len(t) % 7) + 1.0, 1.0, 0.5] for t in texts]
    monkeypatch.setattr(services.ollama, "embed", embed)
    monkeypatch.setattr(services.scheduler, "start_background_job", lambda *args, **kwargs: None)
    assert api.get("/api/knowledge/connectors/confluence/locations").json()["locations"][0]["id"] == "ENG"
    assert api.post("/api/knowledge/connector", json={"service": "confluence"}).status_code == 400
    data_dir = services.settings.paths.data_dir
    outside = {p for p in data_dir.rglob("*") if p.is_file() and "knowledge_connectors" not in p.parts}
    drive = api.post("/api/knowledge/connector", json={"service": "onedrive", "location": "Offers",
                                                       "label": "Offers", "refresh_hours": 1}).json()
    space = api.post("/api/knowledge/connector", json={"service": "confluence", "location": "ENG"}).json()
    assert drive["kind"] == "connector" and drive["connector"]["location"] == "Offers"
    assert Path(drive["path"]).parent == knowledge.connector_dir.resolve() and drive["refresh_hours"] == 1
    same = knowledge.add_connector_source("onedrive", "Offers", None, label="My offers")
    assert same["id"] == drive["id"] and same["connector"]["label"] == "My offers"

    stats = api.portal.call(knowledge.index_source, drive["id"])
    assert stats["files"] == 2 and stats["chunks"] >= 1
    api.portal.call(knowledge.index_source, space["id"])
    hits = api.portal.call(knowledge.search, "roof repair offer", None)
    assert any("1200 euro" in hit.text for hit in hits)
    hits = api.portal.call(knowledge.search, "kick-off meeting room", None)
    assert any("room B" in hit.text for hit in hits)
    rows = {row["id"]: row for row in api.get("/api/knowledge/sources").json()}
    assert "scan.pdf" in rows[drive["id"]]["notice"]["text"] and "40 MB" not in rows[drive["id"]]["notice"]["text"]
    assert rows[drive["id"]]["notice"]["key"].startswith("{count} files of {service} were not copied")
    assert rows[space["id"]]["notice"] is None and rows[space["id"]]["connector"]["service"] == "confluence"
    cited = next(Path(drive["path"]).glob("roof--*.txt"))
    assert knowledge.document_path_for(str(cited), None) == cited

    graph.put("A1", "roof.txt", b"The offer for the roof repair is now 1100 euro.", parent="F1")
    graph.delete("B2")
    graph.sizes.pop("C3")
    del graph.items["C3"]
    api.portal.call(knowledge.index_source, drive["id"])
    assert knowledge.get_source(drive["id"])["file_count"] == 1
    assert any("1100 euro" in hit.text for hit in api.portal.call(knowledge.search, "roof repair offer", None))

    # A refused credential: the hourly refresh goes on, the index keeps what it has, the panel says why
    graph.token = "rotated"
    assert {source["id"] for source in knowledge.due_sources(now=10 ** 11)} >= {drive["id"], space["id"]}

    async def hourly():
        for source in knowledge.due_sources(now=10 ** 11):
            await knowledge.index_source(source["id"])
    api.portal.call(hourly)
    row = next(r for r in api.get("/api/knowledge/sources").json() if r["id"] == drive["id"])
    assert row["file_count"] == 1 and "could not be read" in row["notice"]["text"] and "401" in row["notice"]["text"]
    assert "graph-token" not in row["notice"]["text"]
    now_outside = {p for p in data_dir.rglob("*") if p.is_file() and "knowledge_connectors" not in p.parts}
    assert {p for p in now_outside - outside if "knowledge" in p.name or p.suffix == ".txt"} == set()

    assert api.delete(f"/api/knowledge/sources/{drive['id']}").json() == {"deleted": True}
    assert not Path(drive["path"]).exists() and Path(space["path"]).is_dir()


def test_only_the_owner_adds_cloud_documents(api, monkeypatch):
    from engine.api.dependencies import get_access
    from engine.security.auth.access_policy import Access

    api.app.dependency_overrides[get_access] = lambda: Access(user=None, local=False)
    try:
        assert api.get("/api/knowledge/connectors").status_code == 403
        assert api.post("/api/knowledge/connector", json={"service": "gdrive"}).status_code == 403
    finally:
        api.app.dependency_overrides.pop(get_access, None)
