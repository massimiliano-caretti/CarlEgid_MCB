"""
The runtime (engine/assistant/artifacts/runtime) on the real artifacts core, through access.CoreAdapter: a private
artifact opens for its owner only, a shared one with its token, declared capabilities count, a page's publish makes
a new version (rendered by its kind), an added file lands in the asset store, and a delete removes the runtime rows.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime import files as filing
from engine.assistant.artifacts.runtime.access import CoreAdapter, RuntimeRefused, core, open_artifact, require
from engine.assistant.artifacts.runtime.db import ArtifactDatabase
from engine.assistant.artifacts.runtime.publish import publish_from_page
from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database

OWNER = {"id": "u1", "username": "owner"}
OTHER = {"id": "u2", "username": "other"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture()
def services(tmp_path):
    database = Database(tmp_path / "main.db")
    built = SimpleNamespace(database=database, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    yield built
    database.close()


def _make(services, kind="page", files=None, capabilities=("db", "files")):
    return artifact_service(services).create("u1", "Poll", files or [{"path": "index.html", "content": "<p>x</p>"}],
                                             kind=kind, capabilities=list(capabilities))


def test_the_adapter_wraps_the_engine_store(services):
    assert isinstance(core(services), CoreAdapter)


def test_private_for_its_owner_shared_with_its_token(services):
    made = _make(services)
    assert open_artifact(services, made["id"], OWNER, False, False).declared == {"db", "files"}
    with pytest.raises(RuntimeRefused) as refused:
        open_artifact(services, made["id"], OTHER, False, False)
    assert refused.value.status == 404
    shared = artifact_service(services).share(made["id"], "u1", "shared")
    token = shared["share_url"].split("@", 1)[1].strip("/")
    opened = open_artifact(services, made["id"], OTHER, False, False, share_token=token)
    assert not opened.viewer.is_owner
    with pytest.raises(RuntimeRefused):
        require(opened, "ask")


def test_a_page_publish_renders_its_kind(services):
    made = _make(services, kind="document", files=[{"path": "index.md", "content": "# One"}])
    opened = open_artifact(services, made["id"], OWNER, False, False)
    assert publish_from_page(services, opened, {"index.md": "# Two"}, "from the page") == {"version": 2}
    data, _ = services.artifacts.read_file(made["id"], 2, "index.html")
    assert b"Two" in data
    assert services.artifacts.versions(made["id"])[0]["author"] == "page"


def test_an_added_file_is_an_asset(services):
    made = _make(services)
    opened = open_artifact(services, made["id"], OWNER, False, False)
    added = filing.add_file(services, opened, "a.png", "image/png", PNG)
    assert added["url"].endswith(f"_assets/{added['id']}")
    assert services.artifacts.asset(made["id"], added["id"])["size"] == len(PNG)


def test_a_delete_removes_the_runtime_rows(services):
    made = _make(services)
    ArtifactDatabase(services.database).set(made["id"], "votes", "a", {"n": 1}, "u1")
    assert artifact_service(services).delete(made["id"], "u1")
    assert services.database.query("SELECT COUNT(*) AS n FROM artifact_db")[0]["n"] == 0


def test_a_page_publish_can_name_the_artifact(services):
    made = _make(services, kind="document", files=[{"path": "index.md", "content": "# One"}])
    opened = open_artifact(services, made["id"], OWNER, False, False)
    answer = publish_from_page(services, opened, {"index.md": "# Two"}, "from the page", title="  Growth \n of a  culture ")
    assert answer == {"version": 2, "title": "Growth of a culture"}
    assert services.artifacts.get(made["id"])["title"] == "Growth of a culture"
    kept = publish_from_page(services, opened, {"index.md": "# Three"}, "from the page", title="   ")
    assert kept == {"version": 3}                                   # a blank name keeps the current one
    assert services.artifacts.get(made["id"])["title"] == "Growth of a culture"
