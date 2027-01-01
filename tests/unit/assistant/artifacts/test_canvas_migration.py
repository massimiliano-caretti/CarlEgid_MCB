"""
The old canvas documents copied into document artifacts (engine/assistant/artifacts/canvas_migration.py,
docs/ARTIFACTS.md §9; the canvas editor itself was removed 2026-12-14), on a fake database with several documents
written as a previous CarlEgid wrote them (OldCanvas below: the canvas tables, which the schema keeps):
  - each document becomes ONE document artifact of the same account and chat, every kept version in order (author and
    label), its text exactly; the canvas rows are never changed;
  - a second run copies nothing (idempotent); a canvas version written later (a previous CarlEgid after a downgrade)
    arrives as a new version; a deleted copy is not made again; a run cut in the middle resumes without a duplicate;
  - odd content: a whole fenced text keeps its fence, an empty text, markup and control characters, a long title;
  - a database without the record table is left alone; the start-up step says what it did;
  - GET /api/artifacts/canvas/{id} names the artifact a document lives in (the interface opens it), null otherwise.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import canvas_migration
from engine.assistant.artifacts.service import artifact_service
from engine.assistant.artifacts.store import ArtifactInvalid, ArtifactStore
from engine.core.ids import new_id, utc_now_iso
from engine.storage.conversation_store.store import ConversationStore
from engine.storage.database import Database


class OldCanvas:
    """The canvas rows a previous CarlEgid wrote (its canvas store: a document, then one numbered version per save)."""

    def __init__(self, database: Database):
        self._db = database

    def create(self, conversation_id: str, user_id: str | None, title: str, content: str,
               author: str = "assistant") -> dict:
        document_id, now = new_id(), utc_now_iso()
        with self._db.transaction() as connection:
            connection.execute("INSERT INTO canvas_documents (id, conversation_id, user_id, title, created_at, "
                               "updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                               (document_id, conversation_id, user_id, (title.strip() or "Document")[:120], now, now))
            connection.execute("INSERT INTO canvas_versions (id, document_id, number, content, author, note, "
                               "created_at) VALUES (?, ?, 1, ?, ?, '', ?)", (new_id(), document_id, content, author, now))
        return {"id": document_id}

    def save(self, document_id: str, content: str, author: str, note: str = "") -> None:
        with self._db.transaction() as connection:
            number = connection.execute("SELECT MAX(number) FROM canvas_versions WHERE document_id = ?",
                                        (document_id,)).fetchone()[0]
            connection.execute("INSERT INTO canvas_versions (id, document_id, number, content, author, note, "
                               "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (new_id(), document_id, number + 1, content, author, note, utc_now_iso()))


@pytest.fixture()
def services(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    built = SimpleNamespace(database=database, settings=settings, canvas=OldCanvas(database),
                            conversations=ConversationStore(database),
                            artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    yield built
    database.close()


def _chat(services, user_id=None) -> str:
    return services.conversations.create_conversation(user_id=user_id)["id"]


def _canvas_rows(services) -> list:
    return [tuple(row) for row in services.database.query(
        "SELECT d.id, d.conversation_id, d.user_id, d.title, d.updated_at, v.number, v.content, v.author, v.note "
        "FROM canvas_documents d JOIN canvas_versions v ON v.document_id = d.id ORDER BY d.id, v.number")]


def _text(services, artifact_id, version=None, user=None) -> str:
    return artifact_service(services).read(artifact_id, user, path="index.md", version=version)["content"]


def _several(services) -> tuple:
    first, second = _chat(services), _chat(services)
    letter = services.canvas.create(first, None, "Letter", "Dear Anna,\nfirst draft.")
    services.canvas.save(letter["id"], "Dear Anna,\nsecond draft.", "user")
    services.canvas.save(letter["id"], "Dear Anna,\nthird draft.", "assistant", "shorter")
    plan = services.canvas.create(first, None, "Plan", "# Plan\n\n- one\n- two", author="user")
    essay = services.canvas.create(second, None, "Essay", "An essay.")
    return (first, second), (letter, plan, essay)


def test_every_document_becomes_one_document_artifact_with_its_versions(services):
    (first, second), (letter, plan, essay) = _several(services)
    before = _canvas_rows(services)
    report = canvas_migration.migrate(services)
    assert (report.created, report.updated, report.versions, report.problems) == (3, 0, 5, [])
    assert _canvas_rows(services) == before                                     # the old rows untouched
    letter_id = canvas_migration.artifact_for(services.database, letter["id"])
    record = artifact_service(services).get(letter_id, None)
    assert record["kind"] == "document" and record["title"] == "Letter" and record["conversation_id"] == first
    assert record["current_version"] == 3
    versions = sorted(services.artifacts.versions(letter_id), key=lambda v: v["version"])
    assert [v["author"] for v in versions] == ["assistant", "user", "assistant"]
    assert [v["label"].split(" · ")[0] for v in versions] == ["Canvas version 1", "Canvas version 2", "Canvas version 3"]
    assert [_text(services, letter_id, n) for n in (1, 2, 3)] == [
        "Dear Anna,\nfirst draft.", "Dear Anna,\nsecond draft.", "Dear Anna,\nthird draft."]
    plan_id = canvas_migration.artifact_for(services.database, plan["id"])
    assert _text(services, plan_id) == "# Plan\n\n- one\n- two" and services.artifacts.versions(plan_id)[0]["author"] == "user"
    essay_id = canvas_migration.artifact_for(services.database, essay["id"])
    assert artifact_service(services).get(essay_id, None)["conversation_id"] == second
    listed = artifact_service(services).list(None, "mine", conversation_id=first)
    assert {item["id"] for item in listed} == {letter_id, plan_id}


def test_a_second_run_copies_nothing_and_a_later_canvas_version_arrives(services):
    _, (letter, _, _) = _several(services)
    canvas_migration.migrate(services)
    count = services.database.query("SELECT COUNT(*) AS n FROM artifacts")[0]["n"]
    again = canvas_migration.migrate(services)
    assert (again.created, again.updated, again.versions) == (0, 0, 0)
    assert services.database.query("SELECT COUNT(*) AS n FROM artifacts")[0]["n"] == count == 3
    services.canvas.save(letter["id"], "Dear Anna,\nwritten by the previous version.", "user")
    later = canvas_migration.migrate(services)
    assert (later.created, later.updated, later.versions) == (0, 1, 1)
    letter_id = canvas_migration.artifact_for(services.database, letter["id"])
    assert _text(services, letter_id) == "Dear Anna,\nwritten by the previous version."
    assert artifact_service(services).get(letter_id, None)["current_version"] == 4
    assert canvas_migration.migrate(services).versions == 0


def test_a_deleted_copy_is_not_made_again(services):
    _, (letter, _, _) = _several(services)
    canvas_migration.migrate(services)
    letter_id = canvas_migration.artifact_for(services.database, letter["id"])
    artifact_service(services).delete(letter_id, None)
    services.canvas.save(letter["id"], "Dear Anna,\nlater.", "user")
    report = canvas_migration.migrate(services)
    assert (report.created, report.versions) == (0, 0) and services.artifacts.get(letter_id) is None


def test_a_run_cut_in_the_middle_resumes_without_a_duplicate(services, monkeypatch):
    _, (letter, _, _) = _several(services)
    from engine.assistant.artifacts.service import ArtifactService
    real, calls = ArtifactService.publish, []

    def failing(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise ArtifactInvalid("the disk is full")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactService, "publish", failing)
    report = canvas_migration.migrate(services)
    assert report.problems and report.problems[0].startswith(letter["id"])
    letter_id = canvas_migration.artifact_for(services.database, letter["id"])
    assert artifact_service(services).get(letter_id, None)["current_version"] == 2      # versions 1 and 2 copied
    monkeypatch.setattr(ArtifactService, "publish", real)
    resumed = canvas_migration.migrate(services)
    assert (resumed.created, resumed.updated, resumed.versions, resumed.problems) == (0, 1, 1, [])
    assert services.database.query("SELECT COUNT(*) AS n FROM artifacts")[0]["n"] == 3
    assert _text(services, letter_id) == "Dear Anna,\nthird draft."


ODD = {
    "fenced": "```python\nprint('kept as code')\n```",
    "fenced inside": "Before\n```\ncode\n```\nafter",
    "empty": "",
    "markup": "<script>alert(1)</script>\n<b>bold</b> & <i>x</i>",
    "control": "tab\there\x00nul ‮ mirrored \U0001F600 emoji\r\nwindows line",
    "backticks": "````\n```\nnested\n```\n````",
}


def test_odd_content_is_kept(services):
    chat = _chat(services)
    made = {name: services.canvas.create(chat, None, name, text) for name, text in ODD.items()}
    long_title = services.canvas.create(chat, None, "T" * 300, "x")
    blank_title = services.canvas.create(chat, None, "   ", "y")
    report = canvas_migration.migrate(services)
    assert report.problems == [] and report.created == len(ODD) + 2
    for name, text in ODD.items():
        artifact_id = canvas_migration.artifact_for(services.database, made[name]["id"])
        assert _text(services, artifact_id).rstrip("\n") == text.rstrip("\n"), name   # the kind keeps the canvas text
        page = artifact_service(services).read(artifact_id, None, path="index.html")["content"]
        assert "<script>alert(1)</script>" not in page.split("<main", 1)[-1]   # the text is escaped in the page
    assert artifact_service(services).get(canvas_migration.artifact_for(services.database, long_title["id"]),
                                          None)["title"].startswith("TTT")
    blank = canvas_migration.artifact_for(services.database, blank_title["id"])
    assert artifact_service(services).get(blank, None)["title"] == "Document"


def test_an_old_database_is_left_alone_and_the_start_up_step_says_what_it_did(services):
    _several(services)
    assert asyncio.run(canvas_migration.at_start(services)) == "3 canvas documents copied, 0 updated, 5 versions"
    assert asyncio.run(canvas_migration.at_start(services)) == ""                    # nothing left: silent
    with services.database.transaction() as connection:
        connection.execute("DROP TABLE canvas_artifacts")                     # an engine without step 38
    assert canvas_migration.migrate(services).created == 0
    assert canvas_migration.artifact_for(services.database, "x") is None


def test_the_route_names_the_artifact_of_an_old_canvas_document(isolated_settings, monkeypatch):
    from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

    async def no_start_up_copy(services):
        return ""                             # the start-up step could copy the document first on a slow machine

    monkeypatch.setattr(canvas_migration, "at_start", no_start_up_copy)
    with _client() as client:
        services = client.app.state.services
        chat = services.conversations.create_conversation()
        document = OldCanvas(services.database).create(chat["id"], None, "Minutes", "# Minutes\n\nWe met.")
        assert _ok(client.get(f"/api/artifacts/canvas/{document['id']}")) == {"artifact_id": None}   # not copied yet
        canvas_migration.migrate(services)
        artifact_id = _ok(client.get(f"/api/artifacts/canvas/{document['id']}"))["artifact_id"]
        artifact = _ok(client.get(f"/api/artifacts/{artifact_id}"))
        assert artifact["kind"] == "document" and artifact["conversation_id"] == chat["id"]
        assert _ok(client.get("/api/artifacts/canvas/missing")) == {"artifact_id": None}
        _ok(client.delete(f"/api/artifacts/{artifact_id}"))
        assert _ok(client.get(f"/api/artifacts/canvas/{document['id']}")) == {"artifact_id": None}   # deleted copy
        assert "canvas_documents" not in _ok(client.get("/api/config"))
