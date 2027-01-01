"""
Artifacts (docs/ARTIFACTS.md §5): the core renders a kind's page at each publish (engine/assistant/artifacts/rendering.py),
keeps the sources, diffs and reads the source, refuses sources the kind refuses, and exports a version by its kind.
"""

from __future__ import annotations

import base64

import pytest

from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactInvalid, ArtifactStore
from engine.storage.database import Database

USER = "u1"


@pytest.fixture()
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def _page(service, record, version=None):
    store = service.store
    data, mime = store.read_file(record["id"], version or record["current_version"], "index.html")
    return data.decode("utf-8"), mime


def test_a_document_gets_its_rendered_page_and_keeps_its_source(service):
    record = service.create(USER, "Notes", [{"path": "index.md", "content": "# Title\n\nSome *text*."}], kind="document")
    html, mime = _page(service, record)
    assert mime.startswith("text/html") and "<h1" in html and "Title" in html
    listing = service.files(record["id"], USER)
    assert listing["entry"] == "index.html" and listing["source"] == "index.md"
    paths = {item["path"] for item in listing["files"]}
    assert {p for p in paths if not p.startswith("_vendor/")} == {"index.html", "index.md"}
    assert all(p.startswith("_vendor/carlegid-document") for p in paths if p.startswith("_vendor/"))   # its kind code
    assert service.read(record["id"], USER)["path"] == "index.md"          # the model edits the source


def test_a_publish_renders_again_and_the_diff_is_of_the_source(service):
    record = service.create(USER, "Notes", [{"path": "index.md", "content": "# One"}], kind="document")
    updated = service.publish(record["id"], USER, [{"path": "index.md", "content": "# Two"}])
    assert "Two" in _page(service, updated)[0]
    diff = service.diff(record["id"], USER, 2)
    assert diff["path"] == "index.md" and "+# Two" in diff["diff"] and "-# One" in diff["diff"]


def test_a_deck_without_an_outline_is_refused(service):
    with pytest.raises(ArtifactInvalid):
        service.create(USER, "Deck", [{"path": "notes.txt", "content": "nothing"}], kind="slides")


def test_slides_render_and_export(service):
    record = service.create(USER, "Deck", [{"path": "slides.md", "content": "# A\n\nfirst\n\n# B\n\nsecond"}],
                            kind="slides")
    assert "first" in _page(service, record)[0]
    answer = service.export(record["id"], USER, "md")
    assert answer["ok"] and "md" in answer["formats"]
    assert b"first" in base64.b64decode(answer["base64"])
    refused = service.export(record["id"], USER, "exe")
    assert not refused["ok"] and refused["message"]


def test_a_page_is_served_as_given_and_exports_its_html(service):
    record = service.create(USER, "Page", [{"path": "index.html", "content": "<p>as given</p>"}])
    assert _page(service, record)[0] == "<p>as given</p>"
    answer = service.export(record["id"], USER, "html")
    assert answer["ok"] and base64.b64decode(answer["base64"]) == b"<p>as given</p>"
    assert answer["formats"] == ["html", "mp4"]                 # its animation as a video too (page_media.py)


def test_a_restore_copies_the_version_without_rendering(service):
    record = service.create(USER, "Notes", [{"path": "index.md", "content": "# One"}], kind="document")
    service.publish(record["id"], USER, [{"path": "index.md", "content": "# Two"}])
    restored = service.restore(record["id"], USER, 1)
    assert service.store.manifest(record["id"], 3) == service.store.manifest(record["id"], 1)
    assert "One" in _page(service, restored)[0]


def test_another_user_cannot_export(service):
    record = service.create(USER, "Notes", [{"path": "index.md", "content": "# One"}], kind="document")
    with pytest.raises(Exception) as caught:
        service.export(record["id"], "u2", "md")
    assert getattr(caught.value, "status", None) == 404


APP = 'import React, { useState } from "react";\nexport default function App() { return <p>{useState(1)[0]}</p>; }\n'


def test_a_react_republish_adds_no_new_vendor_blob(service, monkeypatch):
    monkeypatch.setenv("CARLEGID_ARTIFACT_NODE", "off")          # compiled in the page: React, ReactDOM and Babel
    record = service.create(USER, "Widget", [{"path": "App.jsx", "content": APP}], kind="react")
    blobs = service.store.root / record["id"] / "blobs"
    first = {path.name: path.stat().st_mtime_ns for path in blobs.iterdir()}
    manifest = service.store.manifest(record["id"], 1)
    vendor = {path: entry["sha256"] for path, entry in manifest.items()
              if path.startswith("_vendor/") and not path.startswith("_vendor/carlegid-")}
    assert set(vendor) == {"_vendor/react.production.min.js", "_vendor/react-dom.production.min.js",
                           "_vendor/babel.min.js"}
    service.publish(record["id"], USER, [{"path": "App.jsx", "content": APP.replace("1", "2")}])
    second = {path.name: path.stat().st_mtime_ns for path in blobs.iterdir()}
    assert len(second) == len(first) + 2                       # the new App.jsx and its index.html, nothing else
    assert all(second[sha] == first[sha] for sha in vendor.values())   # the libraries were not written again
    later = service.store.manifest(record["id"], 2)
    assert {path: later[path]["sha256"] for path in vendor} == vendor
    listing = service.files(record["id"], USER)
    assert listing["source"] == "App.jsx" and service.read(record["id"], USER)["path"] == "App.jsx"


def test_a_react_component_with_an_unknown_import_is_refused(service):
    with pytest.raises(ArtifactInvalid):
        service.create(USER, "W", [{"path": "App.jsx", "content": 'import x from "axios";\nexport default x;'}],
                       kind="react")


def test_a_code_artifact_reads_its_snippet_and_exports_it(service):
    record = service.create(USER, "Snip", [{"path": "snippet.py", "content": "print('hi')\n"}], kind="code")
    assert service.files(record["id"], USER)["source"] == "snippet.py"
    answer = service.export(record["id"], USER, "source")
    assert answer["ok"] and base64.b64decode(answer["base64"]) == b"print('hi')\n"


def test_a_board_exports_its_live_state_for_the_current_version_only(service):
    from engine.assistant.artifacts.kinds import kanban
    from engine.assistant.artifacts.runtime.db import ArtifactDatabase

    record = service.create(USER, "Plan", [{"path": "kanban.md", "content": "## To do\n- a\n## Done\n- b\n"}],
                            kind="board")
    state = {"columns": [{"id": "todo", "title": "To do", "cards": []},
                         {"id": "done", "title": "Shipped", "renamed": True,
                          "cards": [{"id": "u-1", "text": "c", "tags": [], "due": ""}]}]}
    ArtifactDatabase(service.store.database).set(record["id"], kanban.COLLECTION, kanban.DOCUMENT, state, "page")
    text = base64.b64decode(service.export(record["id"], USER, "md")["base64"]).decode()
    assert text == "## To do\n\n## Shipped\n- c\n"                                  # no sig: the state as it is
    service.publish(record["id"], USER, [{"path": "kanban.md", "content": "## To do\n- a\n## Done\n- b\n- d\n"}])
    newer = base64.b64decode(service.export(record["id"], USER, "md")["base64"]).decode()
    assert newer == "## To do\n\n## Shipped\n- c\n"
    first = base64.b64decode(service.export(record["id"], USER, "md", version=1)["base64"]).decode()
    assert first == "## To do\n- a\n\n## Done\n- b\n"                               # an older version: its source
