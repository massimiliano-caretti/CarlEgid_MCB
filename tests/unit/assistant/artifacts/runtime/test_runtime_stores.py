"""
The artifacts' runtime stores (engine/assistant/artifacts/runtime): per-viewer storage kept apart, the shared
database (filters, pages, conditional writes, a batch all or none, the limits held under concurrent writers),
comment threads with anchors and resolve, the viewer never carrying an e-mail, purge.
"""

from __future__ import annotations

import threading

import pytest

from engine.assistant.artifacts.runtime import purge
from engine.assistant.artifacts.runtime import db as db_module
from engine.assistant.artifacts.runtime import storage as storage_module
from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.assistant.artifacts.runtime.comments import ArtifactComments, Author, clean_anchor, may_resolve
from engine.assistant.artifacts.runtime.db import ArtifactDatabase, filter_sql
from engine.assistant.artifacts.runtime.storage import ViewerStorage
from engine.assistant.artifacts.runtime.viewer import LOCAL_KEY, safe_name, viewer_for
from engine.storage.database import Database


@pytest.fixture()
def database(tmp_path):
    built = Database(tmp_path / "carlegid.sqlite3")
    yield built
    built.close()


def _refused(status, call, *args, **kwargs):
    with pytest.raises(RuntimeRefused) as caught:
        call(*args, **kwargs)
    assert caught.value.status == status, caught.value.message
    return caught.value


# ------------------------------------------------------------------ #
# Storage
# ------------------------------------------------------------------ #

def test_storage_is_per_viewer_and_per_artifact(database):
    store = ViewerStorage(database)
    store.set("art1", "alice", "tab", {"open": "results"})
    store.set("art1", "bob", "tab", "votes")
    store.set("art2", "alice", "tab", 3)
    assert store.get("art1", "alice", "tab")["value"] == {"open": "results"}
    assert store.get("art1", "bob", "tab")["value"] == "votes"
    assert store.get("art2", "alice", "tab")["value"] == 3
    assert store.get("art1", "carol", "tab") == {"key": "tab", "found": False, "value": None}
    assert store.keys("art1", "alice") == ["tab"]
    assert store.delete("art1", "alice", "tab") is True and store.delete("art1", "alice", "tab") is False
    assert store.get("art1", "bob", "tab")["found"] is True


def test_storage_limits(database, monkeypatch):
    store = ViewerStorage(database)
    _refused(413, store.set, "art", "alice", "big", "x" * storage_module.MAX_VALUE_BYTES)
    _refused(400, store.set, "art", "alice", "", 1)
    _refused(400, store.set, "art", "alice", "bad\nkey", 1)
    _refused(400, store.set, "art", "alice", "set", {1, 2})
    monkeypatch.setattr(storage_module, "MAX_KEYS_PER_VIEWER", 2)
    store.set("art", "alice", "a", 1)
    store.set("art", "alice", "b", 2)
    store.set("art", "alice", "a", 3)                          # replacing a key is not a new key
    _refused(413, store.set, "art", "alice", "c", 4)
    store.set("art", "bob", "c", 4)                            # another viewer has his own room
    assert store.keys("art", "alice") == ["a", "b"]


# ------------------------------------------------------------------ #
# The shared database
# ------------------------------------------------------------------ #

def test_set_get_update_delete_with_versions(database):
    store = ArtifactDatabase(database)
    first = store.set("art", "votes", "v1", {"name": "Ada", "choice": "tea"}, "alice")
    assert (first["version"], first["updated_by"], first["data"]) == (1, "alice", {"name": "Ada", "choice": "tea"})
    merged = store.update("art", "votes", "v1", {"choice": "coffee", "note": None}, "bob")
    assert merged["data"] == {"name": "Ada", "choice": "coffee", "note": None} and merged["version"] == 2
    assert store.get("art", "votes", "v1")["updated_by"] == "bob"
    assert store.get("other", "votes", "v1") is None             # another artifact's database
    _refused(409, store.set, "art", "votes", "v1", {"x": 1}, "alice", if_version=1)
    _refused(409, store.set, "art", "votes", "v2", {"x": 1}, "alice", if_version=1)
    assert store.set("art", "votes", "v2", {"x": 1}, "alice", if_version=0)["version"] == 1
    _refused(409, store.set, "art", "votes", "v2", {"x": 2}, "alice", if_version=0)
    assert store.delete("art", "votes", "v2", "alice", if_version=1) is True
    assert store.delete("art", "votes", "v2", "alice") is False
    _refused(400, store.set, "art", "votes", "v3", ["not", "an", "object"], "alice")
    _refused(400, store.set, "art", "bad name", "v3", {}, "alice")
    _refused(400, store.set, "art", "votes", "../v3", {}, "alice")


def test_list_pages_and_query_filters(database):
    store = ArtifactDatabase(database)
    rows = [("a", {"name": "Ada", "age": 36, "tags": ["math"], "team": {"city": "London"}, "ok": True}),
            ("b", {"name": "Bob", "age": 25, "tags": ["art", "math"], "team": {"city": "Rome"}, "ok": False}),
            ("c", {"name": "Cy", "age": 41, "tags": [], "team": {"city": "Rome"}, "ok": True}),
            ("d", {"name": "Dee", "age": None, "tags": ["art"], "team": {"city": "Oslo"}, "ok": True})]
    store.batch("art", [{"op": "set", "collection": "people", "id": doc_id, "data": data} for doc_id, data in rows],
                "alice")
    page = store.list("art", "people", limit=3)
    assert [d["id"] for d in page["documents"]] == ["a", "b", "c"] and page["next"] == "c"
    assert [d["id"] for d in store.list("art", "people", after="c")["documents"]] == ["d"]
    assert store.list("art", "people", after="c")["next"] is None

    def ids(filters, **options):
        return [d["id"] for d in store.query("art", "people", filters, **options)["documents"]]

    assert ids([{"field": "age", "op": "gt", "value": 30}]) == ["a", "c"]
    assert ids([{"field": "team.city", "value": "Rome"}]) == ["b", "c"]
    assert ids([{"field": "ok", "value": True}, {"field": "age", "op": "lte", "value": 40}]) == ["a"]
    assert ids([{"field": "age", "value": None}]) == ["d"]
    assert ids([{"field": "age", "op": "ne", "value": None}]) == ["a", "b", "c"]
    assert ids([{"field": "name", "op": "in", "value": ["Bob", "Dee", "Zed"]}]) == ["b", "d"]
    assert ids([{"field": "tags", "op": "contains", "value": "art"}]) == ["b", "d"]
    assert ids([{"field": "name", "op": "contains", "value": "e"}]) == ["d"]
    assert ids([], order_by="age", descending=True) == ["c", "a", "b", "d"]
    paged = store.query("art", "people", [], limit=2, offset=2)
    assert [d["id"] for d in paged["documents"]] == ["c", "d"] and paged["next_offset"] is None
    assert store.query("art", "people", [], limit=2)["next_offset"] == 2
    assert store.collections("art") == [{"name": "people", "count": 4}]


def test_filters_are_bound_parameters_never_sql(database):
    store = ArtifactDatabase(database)
    store.set("art", "c", "x", {"name": "x"}, "alice")
    for field in ("name') OR 1=1 --", "a..b", "1abc", "$.name", "a b"):
        _refused(400, store.query, "art", "c", [{"field": field, "value": "x"}])
    _refused(400, store.query, "art", "c", [{"field": "name", "op": "like", "value": "%"}])
    _refused(400, store.query, "art", "c", [{"field": "name", "value": {"$gt": ""}}])
    _refused(400, store.query, "art", "c", [{"field": "name", "op": "in", "value": []}])
    _refused(400, store.query, "art", "c", [{"field": "name"}] * (db_module.MAX_FILTERS + 1))
    where, params = filter_sql([{"field": "name", "value": "x' OR '1'='1"}])
    assert "x'" not in where and params == ["$.name", "x' OR '1'='1"]
    assert store.query("art", "c", [{"field": "name", "value": "x' OR '1'='1"}])["documents"] == []


def test_a_batch_is_all_or_nothing(database):
    store = ArtifactDatabase(database)
    store.set("art", "c", "keep", {"v": 1}, "alice")
    _refused(409, store.batch, "art", [{"op": "set", "collection": "c", "id": "new", "data": {"v": 2}},
                                       {"op": "delete", "collection": "c", "id": "keep"},
                                       {"op": "update", "collection": "c", "id": "keep", "data": {}, "if_version": 7}],
             "alice")
    assert store.get("art", "c", "new") is None and store.get("art", "c", "keep")["data"] == {"v": 1}
    _refused(400, store.batch, "art", [], "alice")
    _refused(400, store.batch, "art", [{"op": "drop", "collection": "c", "id": "keep"}], "alice")
    _refused(400, store.batch, "art", [{"op": "set", "collection": "c", "id": "x", "data": {}}] *
             (db_module.MAX_BATCH + 1), "alice")


def test_database_limits_hold(database, monkeypatch):
    store = ArtifactDatabase(database)
    _refused(413, store.set, "art", "c", "big", {"text": "x" * db_module.MAX_DOC_BYTES}, "alice")
    monkeypatch.setattr(db_module, "MAX_DOCS", 3)
    for doc_id in ("a", "b", "c"):
        store.set("art", "c", doc_id, {"v": doc_id}, "alice")
    _refused(413, store.set, "art", "c", "d", {}, "alice")
    store.set("art", "c", "a", {"v": "replaced"}, "alice")       # a replacement is not a new document
    store.set("other", "c", "d", {}, "alice")                    # the limit is per artifact
    monkeypatch.setattr(db_module, "MAX_DOCS", 100)
    monkeypatch.setattr(db_module, "MAX_BYTES", 200)
    store.set("art", "c", "a", {"v": "x" * 100}, "alice")
    _refused(413, store.set, "art", "c", "b", {"v": "x" * 120}, "alice")
    monkeypatch.setattr(db_module, "MAX_BYTES", 10_000)
    monkeypatch.setattr(db_module, "MAX_COLLECTIONS", 2)
    store.set("art", "second", "a", {}, "alice")
    _refused(413, store.set, "art", "third", "a", {}, "alice")
    assert store.usage("art")["documents"] == 4


def test_concurrent_writers_never_pass_the_limit_together(database, monkeypatch):
    store = ArtifactDatabase(database)
    monkeypatch.setattr(db_module, "MAX_DOCS", 25)
    refused = []

    def writer(name):
        for index in range(10):
            try:
                store.set("art", "c", f"{name}-{index}", {"n": index}, name)
            except RuntimeRefused:
                refused.append(name)

    threads = [threading.Thread(target=writer, args=(f"w{n}",)) for n in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert store.usage("art")["documents"] == 25 and len(refused) == 25

    counter = store.set("tally", "counter", "n", {"value": 0}, "alice")
    lost = []

    def increment():
        for _ in range(20):
            while True:
                current = store.get("tally", "counter", "n")
                try:
                    store.set("tally", "counter", "n", {"value": current["data"]["value"] + 1}, "w",
                              if_version=current["version"])
                    break
                except RuntimeRefused:
                    lost.append(1)                               # someone wrote first: read again

    threads = [threading.Thread(target=increment) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    final = store.get("tally", "counter", "n")
    assert final["data"]["value"] == 80 and final["version"] == counter["version"] + 80


# ------------------------------------------------------------------ #
# Comments
# ------------------------------------------------------------------ #

def test_threads_replies_anchor_and_resolve(database):
    store = ArtifactComments(database)
    alice = Author("alice", "Alice")
    thread = store.create("art", alice, "  The total is wrong  ", {"selector": "#total", "text": "42", "x": 3},
                          to_assistant=True)
    assert thread["anchor"] == {"selector": "#total", "text": "42"} and thread["to_assistant"] is True
    assert thread["comments"][0]["body"] == "The total is wrong"
    store.create("art", Author("bob", "Bob"), "Nice page")
    replied = store.reply("art", thread["id"], Author.assistant(), "Fixed: it now sums the votes.")
    assert [c["author_kind"] for c in replied["comments"]] == ["user", "assistant"]
    assert store.resolve("art", thread["id"], True, "alice")["resolved"] is True
    assert [t["comments"][0]["body"] for t in store.threads("art", include_resolved=False)] == ["Nice page"]
    assert store.resolve("art", thread["id"], False, "alice")["resolved_by"] is None
    _refused(404, store.reply, "other-artifact", thread["id"], alice, "x")
    _refused(404, store.reply, "art", replied["comments"][1]["id"], alice, "a reply is not a thread")
    _refused(400, store.create, "art", alice, "   ")
    assert clean_anchor("#chart") == {"selector": "#chart"} and clean_anchor({}) is None
    assert clean_anchor({"label": "x" * 999})["label"] == "x" * 300


def test_who_may_resolve(database):
    store = ArtifactComments(database)
    thread = store.create("art", Author("bob", "Bob"), "Question")
    owner = viewer_for({"id": "alice", "username": "alice"}, {"user_id": "alice"}, admin=True)
    author = viewer_for({"id": "bob", "username": "bob"}, {"user_id": "alice"}, admin=False)
    other = viewer_for({"id": "carol", "username": "carol"}, {"user_id": "alice"}, admin=False)
    assert may_resolve(thread, owner) and may_resolve(thread, author) and not may_resolve(thread, other)


# ------------------------------------------------------------------ #
# Viewer and purge
# ------------------------------------------------------------------ #

def test_the_viewer_never_carries_an_email():
    assert safe_name("max@example.com") == "max"
    assert safe_name("Max <max@example.com>") == "Max"
    assert safe_name("Alex Example") == "Alex Example"
    viewer = viewer_for({"id": "u1", "username": "max@example.com", "display_name": ""}, {"user_id": "u2"}, False)
    assert viewer.public() == {"user_id": "u1", "display_name": "max", "is_owner": False}
    assert "@" not in str(viewer.public())
    local = viewer_for(None, {"user_id": None}, admin=True)
    assert local.public() == {"user_id": None, "display_name": "", "is_owner": True} and local.key == LOCAL_KEY


def test_purge_removes_every_runtime_row(database):
    ViewerStorage(database).set("art", "alice", "k", 1)
    ArtifactDatabase(database).set("art", "c", "d", {}, "alice")
    ArtifactComments(database).create("art", Author("alice", "A"), "hi")
    ArtifactDatabase(database).set("keep", "c", "d", {}, "alice")
    purge(database, "art")
    for table in ("artifact_kv", "artifact_db", "artifact_comments", "artifact_permissions"):
        assert database.query(f"SELECT COUNT(*) FROM {table} WHERE artifact_id = 'art'")[0][0] == 0
    assert ArtifactDatabase(database).get("keep", "c", "d") is not None
