"""
The document sync of the connectors (PC-4.5) against local fake servers (tests/support/fake_document_services.py):
OneDrive through Graph delta (the cursor kept, an expired one listed again, the download address followed without
the credential), a SharePoint library folder walked, Google Drive with its OAuth refresh and the exports of the Google
types, Confluence pages as HTML with either credential, an off connector that contacts nothing, a refused credential
that names the problem, and nothing written outside the mirror folder.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.integrations.connectors.doc_sync import ConnectorSyncer
from engine.integrations.connectors.doc_sync_providers import graph_site, page_html
from engine.integrations.connectors.spec import ConnectorError
from engine.knowledge.connector_source import MB, STATE_FILE, SyncLimits, read_state
from tests.support import fake_document_services as fake

LIMITS = SyncLimits(max_file_bytes=1 * MB, max_sync_bytes=10 * MB, max_items=500)


def run(coro):
    return asyncio.run(coro)


def files_under(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def mirrored(target):
    """name before the id hash -> content, of the mirror's documents (the state file aside)."""
    return {path.name.split("--")[0] + path.suffix: path.read_bytes() for path in target.iterdir()
            if path.name != STATE_FILE}


@pytest.fixture()
def graph(monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_MICROSOFT365", "graph-token")
    monkeypatch.setenv("CARLEGID_CONNECTOR_SHAREPOINT", "graph-token")
    server = fake.FakeGraph()
    server.put("F1", "Projects", folder=True)
    server.put("A1", "notes.txt", b"The roof offer is 1200 euro.")
    server.put("B2", "plan.md", b"# Plan\nKick-off on Monday.", parent="F1")
    server.put("C3", "video.mp4", b"x")
    server.sizes["C3"] = 5 * MB                       # too large: listed, never downloaded
    return server


def onedrive_syncer(tmp_path, transport, **extra):
    settings = fake.settings(tmp_path / "data", microsoft365={"enabled": True, **extra},
                             sharepoint={"enabled": True})
    return ConnectorSyncer(settings, transport=transport)


def test_onedrive_delta_first_sync_change_and_deletion(tmp_path, graph):
    syncer = onedrive_syncer(tmp_path, fake.services(graph=graph))
    target = tmp_path / "data" / "knowledge_connectors" / "s1"
    outside_before = files_under(tmp_path)
    stats = run(syncer.sync({"service": "onedrive", "location": ""}, target, LIMITS))
    assert stats["added"] == 2 and stats["too_large"] == 1 and stats["skipped"] == [("video.mp4", "5 MB")]
    assert mirrored(target) == {"notes.txt": b"The roof offer is 1200 euro.", "plan.md": b"# Plan\nKick-off on Monday."}
    assert not any(r.url.path.endswith("/C3/content") for r in graph.requests)        # never downloaded
    downloads = [r for r in graph.requests if r.url.host == fake.DOWNLOAD_HOST]
    assert downloads and all("authorization" not in r.headers for r in downloads)   # credential never sent there
    assert read_state(target)["cursor"].endswith(f"token={graph.generation}")

    graph.put("A1", "notes.txt", b"The roof offer is now 1100 euro.")                 # a change
    graph.delete("B2")                                                                # a deletion
    stats = run(syncer.sync({"service": "onedrive", "location": ""}, target, LIMITS))
    assert (stats["updated"], stats["removed"], stats["added"]) == (1, 1, 0)
    assert mirrored(target) == {"notes.txt": b"The roof offer is now 1100 euro."}
    assert "token=" in str(graph.requests[-2].url) or "token=" in str(graph.requests[-3].url)   # a delta, not a list
    again = run(syncer.sync({"service": "onedrive", "location": ""}, target, LIMITS))
    assert again["listed"] == 0 and again["added"] == again["updated"] == 0
    after = files_under(tmp_path)
    assert {name for name in after if not name.startswith("data/knowledge_connectors/s1/")} == set(outside_before)


def test_an_expired_delta_cursor_lists_the_drive_again(tmp_path, graph):
    syncer = onedrive_syncer(tmp_path, fake.services(graph=graph))
    target = tmp_path / "mirror"
    run(syncer.sync({"service": "onedrive"}, target, LIMITS))
    graph.delete("A1")
    graph.expired_below = graph.generation + 1                       # every cursor given so far is too old
    stats = run(syncer.sync({"service": "onedrive"}, target, LIMITS))
    assert stats["removed"] == 1 and set(mirrored(target)) == {"plan.md"}


def test_sharepoint_library_folder_and_its_locations(tmp_path, graph):
    graph.put("S1", "Specs", folder=True)
    graph.put("D1", "spec.txt", b"Specification v2", parent="S1")
    graph.put("D2", "deep.txt", b"Deep file", parent="S1")
    syncer = onedrive_syncer(tmp_path, fake.services(graph=graph))
    libraries = run(syncer.locations("sharepoint", "https://contoso.sharepoint.com/sites/Team"))
    assert libraries == [{"id": "b!lib1", "label": "Documents"}, {"id": "b!lib2", "label": "Archive"}]
    remote = {"service": "sharepoint", "location": "b!lib1", "site": "contoso.sharepoint.com:/sites/Team",
              "folder": "Specs"}
    stats = run(syncer.sync(remote, tmp_path / "m", LIMITS))
    assert stats["added"] == 2 and set(mirrored(tmp_path / "m")) == {"spec.txt", "deep.txt"}
    assert read_state(tmp_path / "m")["cursor"] == ""                   # a walked folder keeps no delta cursor
    assert graph_site("contoso.sharepoint.com,1,2") == "contoso.sharepoint.com,1,2"
    with pytest.raises(ConnectorError):
        graph_site("evil.example/x:/../../me")
    assert [entry["label"] for entry in run(syncer.locations("onedrive"))] == ["Projects", "Specs"]


def test_google_drive_refreshes_its_token_and_exports_google_types(tmp_path, monkeypatch):
    record = {"client_id": "id-1", "client_secret": "s-1", "refresh_token": "refresh-1"}
    monkeypatch.setenv("CARLEGID_CONNECTOR_GOOGLE", json.dumps(record))
    drive = fake.FakeDrive()
    drive.put("fold1", "Reports", "application/vnd.google-apps.folder")
    drive.put("doc1", "Minutes", "application/vnd.google-apps.document", b"minutes", parent="fold1")
    drive.put("sheet1", "Budget", "application/vnd.google-apps.spreadsheet", b"budget")
    drive.put("form1", "Survey", "application/vnd.google-apps.form")
    drive.put("pdf1", "paper.pdf", "application/pdf", b"%PDF-1.4 paper")
    drive.put("txt1", "todo.txt", "text/plain", b"buy milk")
    drive.put("key1", "id_rsa", "application/octet-stream", b"-----BEGIN OPENSSH PRIVATE KEY-----")
    syncer = ConnectorSyncer(fake.settings(tmp_path, google={"enabled": True}), transport=fake.services(drive=drive))
    target = tmp_path / "knowledge_connectors" / "g"
    stats = run(syncer.sync({"service": "gdrive", "location": "root"}, target, LIMITS))
    assert stats["added"] == 4 and stats["failed"] == 0
    assert stats["sensitive"] == 1 and ("id_rsa", "name of a file that may hold secrets") in stats["skipped"]
    assert not any(r.url.path.endswith("/key1") for r in drive.requests)        # never even downloaded
    copies = mirrored(target)
    assert set(copies) == {"Minutes.docx", "Budget.xlsx", "paper.pdf", "todo.txt"}     # the form is no document
    assert copies["Minutes.docx"].startswith(b"EXPORT application/vnd.openxmlformats-officedocument.wordprocessing")
    assert sum(r.url.host == "oauth2.googleapis.com" for r in drive.requests) == 1     # one refresh, kept in memory
    assert not any("refresh-1" in str(r.url) or "s-1" in str(r.url) for r in drive.requests)

    drive.put("txt1", "todo.txt", "text/plain", b"buy bread", version=2)
    del drive.files["pdf1"]
    stats = run(syncer.sync({"service": "gdrive", "location": "root"}, target, LIMITS))
    assert (stats["updated"], stats["removed"], stats["unchanged"]) == (1, 1, 2)
    assert mirrored(target)["todo.txt"] == b"buy bread"
    assert [entry["label"] for entry in run(syncer.locations("gdrive"))] == ["Reports"]
    with pytest.raises(ConnectorError, match="folder id"):
        run(syncer.sync({"service": "gdrive", "location": "x' or '1'='1"}, target, LIMITS))


@pytest.mark.parametrize("account", ["", "me@example.org"])
def test_confluence_pages_become_html_with_either_credential(tmp_path, monkeypatch, account):
    monkeypatch.setenv("CARLEGID_CONNECTOR_CONFLUENCE", "api-token" if account else "conf-pat")
    wiki = fake.FakeConfluence(email=account, api_token="api-token") if account else fake.FakeConfluence()
    for number in range(1, 104):                                   # more than one page of results (100)
        wiki.put(str(number), f"Page {number}", f"<p>Body {number}</p>")
    wiki.put("200", "Release <plan>", "<p>Ship on <b>Friday</b>.</p><ac:structured-macro ac:name='toc'/>")
    settings = fake.settings(tmp_path, confluence={"enabled": True, "url": "https://wiki.example.org",
                                                   "account": account})
    syncer = ConnectorSyncer(settings, transport=fake.services(confluence=wiki))
    target = tmp_path / "c"
    stats = run(syncer.sync({"service": "confluence", "location": "ENG"}, target, LIMITS))
    assert stats["added"] == 104 and stats["listed"] == 104
    page = mirrored(target)["Release _plan.html"].decode()
    assert "<title>Release &lt;plan&gt;</title>" in page and "Ship on <b>Friday</b>" in page
    assert '<meta name="author" content="Ada">' in page and '<meta name="date" content="2026-12-01">' in page
    assert run(syncer.locations("confluence")) == [{"id": "ENG", "label": "Engineering (ENG)"}]
    wiki.put("200", "Release <plan>", "<p>Ship on Monday.</p>", version=2)
    stats = run(syncer.sync({"service": "confluence", "location": "ENG"}, target, LIMITS))
    assert stats["updated"] == 1 and stats["unchanged"] == 103


def test_an_off_connector_contacts_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_GOOGLE", "token")

    def refuse(request):
        raise AssertionError(f"contacted {request.url}")

    for settings in (fake.settings(tmp_path), fake.settings(tmp_path, google={"enabled": False})):
        syncer = ConnectorSyncer(settings, transport=httpx.MockTransport(refuse))
        with pytest.raises(ConnectorError, match="off"):
            run(syncer.sync({"service": "gdrive", "location": "root"}, tmp_path / "m", LIMITS))
        assert not (tmp_path / "m").exists()
        row = next(item for item in syncer.services() if item["service"] == "gdrive")
        assert row["enabled"] is False and row["ready"] is False and row["credential"] is True
    confluence = ConnectorSyncer(fake.settings(tmp_path, confluence={"enabled": True}),
                                 transport=httpx.MockTransport(refuse))
    with pytest.raises(ConnectorError, match="no address"):
        run(confluence.locations("confluence"))
    with pytest.raises(ConnectorError, match="unknown document service"):
        run(confluence.sync({"service": "ftp"}, tmp_path / "m", LIMITS))


def test_a_refused_credential_is_an_error_naming_it_and_keeps_the_mirror(tmp_path, graph, monkeypatch):
    syncer = onedrive_syncer(tmp_path, fake.services(graph=graph))
    target = tmp_path / "m"
    run(syncer.sync({"service": "onedrive"}, target, LIMITS))
    before = files_under(target)
    graph.token = "rotated"
    with pytest.raises(ConnectorError, match="HTTP 401") as refused:
        run(syncer.sync({"service": "onedrive"}, target, LIMITS))
    assert refused.value.kind == "refused" and "graph-token" not in str(refused.value)
    assert files_under(target) == before


def test_the_internet_block_of_the_user_stops_an_online_sync(tmp_path, graph, monkeypatch):
    from engine.core.platform import net_block

    syncer = onedrive_syncer(tmp_path, fake.services(graph=graph))
    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: user_id == "u1")
    with pytest.raises(ConnectorError, match="blocked"):
        run(syncer.sync({"service": "onedrive"}, tmp_path / "m", LIMITS, user_id="u1"))
    assert graph.requests == []


def test_page_html_escapes_the_title_and_survives_a_bare_page():
    assert "<title>x</title>" in page_html({}, "x") and "<h1>&amp;</h1>" in page_html({"title": "&"}, "x")
