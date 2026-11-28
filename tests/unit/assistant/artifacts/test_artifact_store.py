"""
Artifacts (docs/ARTIFACTS.md §1-2): the store and the service. Versions are immutable and content-addressed, a path
never leaves the artifact, symbolic links are never followed, the limits hold, a private artifact is its owner's only,
a share token can be rotated, the owner's signed key expires.
"""

from __future__ import annotations

import base64
import os

import pytest

from engine.assistant.artifacts import serving, store as store_module
from engine.assistant.artifacts.service import ArtifactService, Viewer
from engine.assistant.artifacts.store import (ArtifactConflict, ArtifactInvalid, ArtifactNotFound, ArtifactStore,
                                              ArtifactTooLarge, clean_path, file_changes)
from engine.storage.database import Database

PAGE = [{"path": "index.html", "content": "<h1>Hello</h1>"}, {"path": "style.css", "content": "h1{color:red}"}]


@pytest.fixture()
def store(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactStore(database, tmp_path / "artifacts")
    database.close()


@pytest.fixture()
def service(store):
    return ArtifactService(store)


def _blobs(store, artifact_id):
    return sorted(path.name for path in (store.root / artifact_id / "blobs").iterdir())


# --------------------------------------------------------------------------- #
# versions
# --------------------------------------------------------------------------- #

def test_versions_are_immutable_and_unchanged_files_cost_nothing(store):
    record = store.create("u1", "Demo", file_changes(PAGE))
    assert record["current_version"] == 1 and record["visibility"] == "private" and record["share_token"] is None
    assert len(_blobs(store, record["id"])) == 2
    second = store.publish(record["id"], file_changes([{"path": "index.html", "content": "<h1>Bye</h1>"}]), label="v2")
    assert second["current_version"] == 2
    assert len(_blobs(store, record["id"])) == 3                       # style.css reused, not written again
    assert store.read_file(record["id"], 1, "index.html")[0] == b"<h1>Hello</h1>"
    assert store.read_file(record["id"], 2, "style.css") == (b"h1{color:red}", "text/css")
    removed = store.publish(record["id"], file_changes([{"path": "style.css"}]))
    assert "style.css" not in store.manifest(record["id"], removed["current_version"])
    assert [v["version"] for v in store.versions(record["id"])] == [3, 2, 1]


def test_conflict_carries_the_current_version_and_force_overrides(store):
    record = store.create("u1", "Demo", file_changes(PAGE))
    store.publish(record["id"], file_changes([{"path": "a.txt", "content": "x"}]), base_version=1)
    with pytest.raises(ArtifactConflict) as raised:
        store.publish(record["id"], file_changes([{"path": "b.txt", "content": "y"}]), base_version=1)
    assert raised.value.extra == {"current_version": 2} and raised.value.status == 409
    assert store.publish(record["id"], [], base_version=1, force=True)["current_version"] == 3


def test_restore_is_a_new_version_with_the_old_files(store):
    record = store.create("u1", "Demo", file_changes(PAGE))
    store.publish(record["id"], file_changes([{"path": "index.html", "content": "<p>new</p>"}]))
    restored = store.restore(record["id"], 1)
    assert restored["current_version"] == 3
    assert store.read_file(record["id"], 3, "index.html")[0] == b"<h1>Hello</h1>"
    assert store.versions(record["id"])[0]["label"].startswith("Restored from version 1")


def test_the_entry_file_is_required(store):
    with pytest.raises(ArtifactInvalid):
        store.create("u1", "No entry", file_changes([{"path": "style.css", "content": "x"}]))
    with pytest.raises(ArtifactInvalid):
        store.create("u1", "Doc", file_changes([{"path": "notes.md", "content": "x"}]), kind="document")
    document = store.create("u1", "Doc", file_changes([{"path": "index.md", "content": "# T"}]), kind="document")
    record = store.create("u1", "Page", file_changes(PAGE))
    with pytest.raises(ArtifactInvalid):
        store.publish(record["id"], file_changes([{"path": "index.html"}]))      # removing the entry
    assert document["kind"] == "document"


# --------------------------------------------------------------------------- #
# paths, types and limits
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("path", ["../secret.html", "a/../../b.html", "/etc/passwd", "a\\b.html", "a//b.html",
                                  ".env", "dir/.hidden.js", "v/1/index.html", "_assets/x.png", "@key/index.html",
                                  "a/./b.html", "", "x" * 600 + ".html", "nul\x00.html", "trailing.", "end /x.js"])
def test_paths_that_could_leave_the_artifact_are_refused(path):
    with pytest.raises(ArtifactInvalid):
        clean_path(path)


def test_ordinary_paths_are_kept():
    for path in ("index.html", "assets/logo.png", "css/site.min.css", "data/2026 sales (q1).json", "v2/index.html"):
        assert clean_path(path) == path


def test_unservable_types_are_refused():
    with pytest.raises(ArtifactInvalid):
        file_changes([{"path": "run.exe", "base64": base64.b64encode(b"MZ").decode()}])
    with pytest.raises(ArtifactInvalid):
        file_changes([{"path": "logo.png", "base64": "not base64!"}])
    assert file_changes([{"path": "data", "content": "{}", "type": "application/json"}])[0].type == "application/json"


def test_size_limits(store, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_TEXT_FILE_BYTES", 10)
    monkeypatch.setattr(store_module, "MAX_BINARY_FILE_BYTES", 4)
    with pytest.raises(ArtifactTooLarge):
        file_changes([{"path": "index.html", "content": "x" * 11}])
    with pytest.raises(ArtifactTooLarge):
        file_changes([{"path": "a.png", "base64": base64.b64encode(b"12345").decode()}])
    monkeypatch.setattr(store_module, "MAX_FILES_PER_PUBLISH", 2)
    with pytest.raises(ArtifactTooLarge):
        file_changes([{"path": f"{n}.txt", "content": "x"} for n in range(3)])
    monkeypatch.setattr(store_module, "MAX_FILES_PER_VERSION", 3)
    record = store.create("u1", "Demo", file_changes([{"path": "index.html", "content": "x"}]))
    store.publish(record["id"], file_changes([{"path": "a.txt", "content": "a"}, {"path": "b.txt", "content": "b"}]))
    with pytest.raises(ArtifactTooLarge):
        store.publish(record["id"], file_changes([{"path": "c.txt", "content": "c"}]))
    monkeypatch.setattr(store_module, "MAX_VERSION_BYTES", 5)
    with pytest.raises(ArtifactTooLarge):
        store.create("u1", "Big", file_changes([{"path": "index.html", "content": "123456"}]))


def test_a_symbolic_link_in_place_of_a_blob_is_never_followed(store, tmp_path):
    record = store.create("u1", "Demo", file_changes(PAGE))
    entry = store.manifest(record["id"], 1)["index.html"]
    blob = store.root / record["id"] / "blobs" / entry["sha256"]
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"<h1>Hello</h1>")                  # same size: only the link itself gives it away
    blob.unlink()
    os.symlink(outside, blob)
    with pytest.raises(ArtifactNotFound):
        store.read_file(record["id"], 1, "index.html")
    folder = store.root / record["id"]
    os.rename(folder, tmp_path / "moved")
    os.symlink(tmp_path / "moved", folder)                  # the artifact's own folder as a link
    with pytest.raises(ArtifactNotFound):
        store.read_file(record["id"], 1, "style.css")


def test_page_addresses_never_reach_outside_the_manifest():
    manifest = {"index.html": {}, "docs/index.html": {}, "app.js": {}}
    assert serving.resolve("page", manifest, "") == ("index.html", False)
    assert serving.resolve("page", manifest, "docs") == (None, True)
    assert serving.resolve("page", manifest, "docs/") == ("docs/index.html", False)
    for path in ("../index.html", "/etc/passwd", "app.js/../index.html", "missing.js"):
        assert serving.resolve("page", manifest, path) == (None, False)
    assert serving.parse_address("@k/v/2/app.js") == serving.PageAddress("k", 2, "app.js")
    assert serving.parse_address("_assets/abc") == serving.PageAddress(None, None, "", "abc")
    assert serving.parse_address("v/x/app.js") is None and serving.parse_address("_assets/a/b") is None


# --------------------------------------------------------------------------- #
# access
# --------------------------------------------------------------------------- #

def test_private_by_default_another_user_gets_not_found(service):
    record = service.create("u1", "Mine", PAGE)
    assert service.get(record["id"], "u1")["id"] == record["id"]
    for other in ("u2", None, Viewer("u2"), Viewer(None, local=False)):
        with pytest.raises(ArtifactNotFound):
            service.get(record["id"], other)
    with pytest.raises(ArtifactNotFound):
        service.publish(record["id"], "u2", [{"path": "index.html", "content": "taken"}])
    with pytest.raises(ArtifactNotFound):
        service.delete(record["id"], "u2")
    assert service.list("u2") == [] and [item["id"] for item in service.list("u1")] == [record["id"]]


def test_a_guest_from_the_network_is_not_the_local_guest(service):
    record = service.create(None, "Local guest", PAGE)
    assert service.get(record["id"], Viewer(None, local=True))["id"] == record["id"]
    with pytest.raises(ArtifactNotFound):
        service.get(record["id"], Viewer(None, local=False))
    assert service.list(Viewer(None, local=False)) == []


def test_share_token_rotation_revokes_the_old_link(service, store):
    record = service.create("u1", "Shared", PAGE)
    raw = store.get(record["id"])
    assert not service.can_view(raw, Viewer("u2", key="anything")) and record["share_url"] == ""
    shared = service.share(record["id"], "u1", "shared")
    token = store.get(record["id"])["share_token"]
    assert shared["share_url"] == f"/a/{record['id']}/@{token}/" and "share_token" not in shared
    assert service.can_view(store.get(record["id"]), Viewer(None, key=token, local=False))
    service.share(record["id"], "u1", "shared", rotate=True)
    rotated = store.get(record["id"])
    assert rotated["share_token"] != token
    assert not service.can_view(rotated, Viewer(None, key=token)) and service.can_view(rotated, Viewer(None, key=rotated["share_token"]))
    service.share(record["id"], "u1", "private")
    private = store.get(record["id"])
    assert private["share_token"] is None and not service.can_view(private, Viewer(None, key=rotated["share_token"]))


def test_the_owner_key_is_signed_and_expires(store):
    record = store.get(store.create("u1", "Demo", file_changes(PAGE))["id"])
    key = store.view_key(record, now=1000)
    assert store.key_matches(record, key, now=1000) and not store.key_matches(record, key, now=1000 + 13 * 3600)
    expires, _, signature = key.partition(".")
    assert not store.key_matches(record, f"{int(expires) + 1}.{signature}", now=1000)       # forged expiry
    other = store.get(store.create("u1", "Other", file_changes(PAGE))["id"])
    assert not store.key_matches(other, key, now=1000)                                       # another artifact
    assert oct((store.root / ".view_key").stat().st_mode & 0o777) == "0o600"


def test_pins_list_filters_and_deletion(service, store):
    board = [{"path": "dashboard.json", "content": '{"title": "Sales", "charts": [{"type": "bar", "collection": "sales", "x": "m", "y": "v"}]}'}]
    first = service.create("u1", "Sales dashboard", board, kind="dashboard")
    second = service.create("u1", "Notes", [{"path": "index.md", "content": "# Notes"}], kind="document")
    service.pin(first["id"], "u1")
    assert [item["id"] for item in service.list("u1")] == [first["id"], second["id"]]
    assert [item["id"] for item in service.list("u1", pinned=True)] == [first["id"]]
    assert [item["id"] for item in service.list("u1", kind="document")] == [second["id"]]
    assert [item["id"] for item in service.list("u1", query="sales")] == [first["id"]]
    assert [item["id"] for item in service.list("u1", query="%")] == []
    assert service.delete(first["id"], "u1") is True
    assert not (store.root / first["id"]).exists() and store.get(first["id"]) is None
    assert store.delete_user("u1") == 1 and store.list("u1") == []


def test_diff_files_and_read(service):
    record = service.create("u1", "Demo", [{"path": "index.html", "content": "a\nb\n"}])
    service.publish(record["id"], "u1", [{"path": "index.html", "content": "a\nc\n"}])
    diff = service.diff(record["id"], "u1", 2)
    assert diff["against"] == 1 and diff["added"] == 1 and diff["removed"] == 1 and "+c" in diff["diff"]
    assert service.files(record["id"], "u1", 1)["files"][0]["path"] == "index.html"
    assert service.read(record["id"], "u1")["content"] == "a\nc\n"


def test_assets_accept_media_only(service, store):
    record = service.create("u1", "Demo", PAGE)
    asset = service.add_asset(record["id"], "u1", "logo.png", b"\x89PNG", "image/png")
    assert asset["url"] == f"/a/{record['id']}/_assets/{asset['id']}" and "user_id" not in asset
    for mime in ("text/html", "image/svg+xml", "application/javascript"):
        with pytest.raises(ArtifactInvalid):
            service.add_asset(record["id"], "u1", "x", b"x", mime)
    with pytest.raises(ArtifactNotFound):
        service.add_asset(record["id"], "u2", "logo.png", b"x", "image/png")


def test_capabilities_only_the_declared_names(service):
    record = service.create("u1", "Demo", PAGE, capabilities=["db", "viewer"])
    assert service.capabilities(record) == {"db": True, "viewer": True}
    with pytest.raises(ArtifactInvalid):
        service.create("u1", "Demo", PAGE, capabilities={"network": True})
