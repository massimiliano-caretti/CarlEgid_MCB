"""
Live artifacts, engine side (docs/ARTIFACTS.md §7): the feed of new versions (live_versions.py) told by the store from
any thread, the page a viewer changes in place and when it may (live_pages.py), the rendered comparison of two
versions with its marks in the pages' own HTML (visual_diff.py).
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from engine.assistant.artifacts import live_pages, live_versions, visual_diff
from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactNotFound, ArtifactStore, file_changes
from engine.storage.database import Database

PAGE = [{"path": "index.html", "content": "<!doctype html><html><head><style>h1{color:red}</style></head><body>"
                                          "<h1>Hello</h1><ul><li>one</li><li>two</li></ul></body></html>"}]


@pytest.fixture()
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def test_the_store_tells_the_open_viewers_from_any_thread(service):
    record = service.store.create("u1", "Demo", file_changes(PAGE))

    async def run():
        listener = live_versions.FEED.listen(record["id"])
        other = live_versions.FEED.listen("someone-else")
        assert await listener.next(0.01) is None                     # nothing yet: a keep-alive is due
        worker = threading.Thread(target=lambda: service.store.publish(record["id"], file_changes(
            [{"path": "index.html", "content": "<h1>Bye</h1>"}]), author="user"))
        worker.start()
        notice = await listener.next(2.0)
        worker.join()
        service.store.restore(record["id"], 1)
        restored = await listener.next(2.0)
        service.store.delete(record["id"])
        gone = await listener.next(2.0)
        quiet = await other.next(0.01)
        live_versions.FEED.leave(listener)
        live_versions.FEED.leave(other)
        return notice, restored, gone, quiet
    notice, restored, gone, quiet = asyncio.run(run())
    assert (notice.kind, notice.version, notice.author) == ("version", 2, "user")
    assert (restored.version, restored.author) == (3, "user")
    assert gone.kind == "deleted" and quiet is None
    assert live_versions.FEED.count(record["id"]) == 0


def test_a_slow_listener_keeps_the_newest_notices_and_a_closed_loop_is_skipped():
    feed = live_versions.VersionFeed()

    async def run():
        listener = feed.listen("a1")
        for version in range(1, 30):
            feed.announce("a1", version)
        await asyncio.sleep(0)
        return [notice.version for notice in listener.queue]
    kept = asyncio.run(run())
    assert kept == list(range(30 - live_versions.MAX_QUEUED, 30))
    assert feed.announce("a1", 31) == 0                                # its loop is closed: nobody told, no error
    live_versions.announce("a1", 32)                                   # the module helper never raises


def test_the_page_says_when_a_viewer_may_change_it_in_place(service):
    record = service.store.create("u1", "Demo", file_changes(PAGE))
    service.store.publish(record["id"], file_changes([{"path": "index.html", "content": PAGE[0]["content"].replace(
        "Hello", "Hi")}]))
    page = live_pages.page_of(service, record["id"], "u1", 2, 1)
    assert page["morph"] is True and page["scope"] == "" and "<h1>Hi</h1>" in page["html"]
    assert "data-carlegid-bridge" not in page["html"]                  # as stored: no runtime bridge
    service.store.publish(record["id"], file_changes([{"path": "style.css", "content": "p{}"}]))
    assert live_pages.page_of(service, record["id"], "u1", 3, 2)["reason"] == "files"
    service.store.publish(record["id"], file_changes([{"path": "index.html", "content": "<h1>x</h1><script>go()</script>"}]))
    assert live_pages.page_of(service, record["id"], "u1", 4, 3)["reason"] == "scripts"
    assert live_pages.page_of(service, record["id"], "u1", 2)["reason"] == "kind"      # nothing to compare with
    with pytest.raises(ArtifactNotFound):
        live_pages.page_of(service, record["id"], "u2", 2, 1)                       # another account: 404
    assert not live_pages.has_script('<script type="application/json">{}</script>')
    assert live_pages.has_script("<SCRIPT src=a.js></SCRIPT>")


def test_a_document_changes_only_its_content_element(service):
    record = service.store.create("u1", "Doc", file_changes([{"path": "index.md", "content": "# Title\n\nOne"}]),
                                  kind="document")
    service.store.publish(record["id"], file_changes([{"path": "index.md", "content": "# Title\n\nTwo"}]))
    page = live_pages.page_of(service, record["id"], "u1", 2, 1)
    assert page["kind"] == "document" and page["scope"] == "main.document"
    assert page["morph"] is True, page["reason"]                        # the editor's own scripts are the same


def test_the_visual_diff_marks_the_blocks_in_both_pages():
    before = ("<html><head><style>p{color:red}</style></head><body><h1>Title</h1><p>Intro <a href='#'>link</a></p>"
              "<ul><li>one</li><li>two</li><li>three</li></ul><svg><rect width='4'/><circle r='2'/></svg></body></html>")
    after = ("<html><head><style>p{color:blue}</style></head><body><h1>Title v2</h1><p>Intro <a href='#'>link</a></p>"
             "<ul><li>one</li><li>three</li><li>four</li></ul><svg><rect width='8'/><circle r='2'/></svg></body></html>")
    result = visual_diff.diff_pages(before, after)
    assert result["supported"] and result["counts"] == {"added": 1, "removed": 1, "changed": 2}
    assert result["styles_changed"] is True and result["scripted"] is False
    assert '<h1 data-carlegid-diff="change">Title v2' in result["after"]
    assert '<li data-carlegid-diff="del">two' in result["before"] and '<li data-carlegid-diff="add">four' in result["after"]
    assert "<rect width='8' data-carlegid-diff=\"change\"/>" in result["after"]          # a self-closing SVG shape
    assert '<li data-carlegid-diff="del" aria-hidden="true">two</li><li>three</li>' in result["overlay"]
    assert "<a href='#'>link</a>" in result["after"]                     # a link inside a paragraph is not a block
    same = visual_diff.diff_pages(after, after)
    assert same["counts"] == {"added": 0, "removed": 0, "changed": 0} and same["after"] == after


def test_the_visual_diff_is_offered_for_static_pages_only(service):
    record = service.store.create("u1", "Demo", file_changes(PAGE))
    service.store.publish(record["id"], file_changes([{"path": "index.html", "content": PAGE[0]["content"].replace(
        "<li>two</li>", "")}]))
    answer = visual_diff.compare(service, record["id"], "u1", 2)
    assert answer["supported"] and answer["against"] == 1 and answer["counts"]["removed"] == 1
    assert visual_diff.compare(service, record["id"], "u1", 1)["reason"] == "version"
    react = service.store.create("u1", "App", file_changes([{"path": "App.jsx",
                                                             "content": "export default () => <p>a</p>"}]), kind="react")
    assert visual_diff.compare(service, react["id"], "u1", 1, 1)["reason"] == "kind"
    with pytest.raises(ArtifactNotFound):
        visual_diff.compare(service, record["id"], "u2", 2)
    many = "".join(f"<p>{index}</p>" for index in range(visual_diff.MAX_BLOCKS + 1))
    assert visual_diff.diff_pages(many, many)["reason"] == "size"


def test_the_bridge_carries_the_live_part_only_where_it_is_used():
    from engine.assistant.artifacts.runtime import bridge, bridge_live

    assert bridge_live.source("code") == "" and bridge_live.source("spreadsheet") == ""
    page, react = bridge_live.source("page"), bridge_live.source("react")
    assert "CarlEgidMorph" in page and "LIVE_MORPH = true, LIVE_PICK = true" in page
    assert "LIVE_MORPH = false, LIVE_PICK = true" in react and "function morphNode" not in react
    tag = bridge.script_tag(kind="page")
    assert bridge_live.MARK not in tag and "LIVE_MORPH = true" in tag and "data.nonce !== nonce" in tag
    assert bridge_live.MARK not in bridge.script_tag(kind="code") and "LIVE_MORPH" not in bridge.script_tag(kind="code")
