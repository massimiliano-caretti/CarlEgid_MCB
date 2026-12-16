"""A form's responses through the real artifacts core (service.py, runtime/access.CoreAdapter): the Download menu
offers responses.csv to the owner and the editors only, and only for a form that collects them; a viewer is refused
the file; the core reads the current form.md for the checks and removes a deleted response's upload."""

from __future__ import annotations

import base64
import csv
import io

import pytest

from engine.assistant.artifacts.members import ArtifactForbidden, ArtifactMembers
from engine.assistant.artifacts.runtime.access import CoreAdapter
from engine.assistant.artifacts.runtime.db import ArtifactDatabase
from engine.assistant.artifacts.runtime.form_responses import RESPONSES
from engine.assistant.artifacts.service import ArtifactService
from engine.assistant.artifacts.store import ArtifactNotFound, ArtifactStore
from engine.core.ids import new_id
from engine.storage.database import Database

OWNER, EDITOR, VIEWER = new_id(), new_id(), new_id()
FORM = "# Open day\nfield: who | Your name | text*\nfield: lunch | Lunch | radio(Any, Vegan)\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.fixture()
def service(tmp_path):
    database = Database(tmp_path / "main.db")
    with database.transaction() as conn:
        for user_id, name in ((OWNER, "owner"), (EDITOR, "editor"), (VIEWER, "viewer")):
            conn.execute("INSERT INTO users (id, username, display_name, password_hash, created_at) VALUES "
                         "(?, ?, ?, 'x', '2026-12-16')", (user_id, name, name.title()))
    yield ArtifactService(ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def _form(service, text=FORM):
    record = service.create(OWNER, "Open day", [{"path": "form.md", "content": text}], kind="form")
    members = ArtifactMembers(service.store)
    members.set(record["id"], EDITOR, "editor", OWNER)
    members.set(record["id"], VIEWER, "viewer", OWNER)
    ArtifactDatabase(service.store.database).set(record["id"], RESPONSES, "r20261216100000000000-abcd", {
        "answers": {"who": "=SUM(A1)", "lunch": "Vegan"}, "submitted_at": "2026-12-16T10:00:00+00:00",
        "account": VIEWER, "name": "Viewer", "by": VIEWER}, VIEWER)
    return record


def test_the_csv_is_offered_to_the_owner_and_editors_only(service):
    record = _form(service)
    for user in (OWNER, EDITOR):
        found = service.export(record["id"], user, "csv")
        assert found["ok"] and "csv" in found["formats"] and found["filename"].endswith("-responses.csv")
        rows = list(csv.reader(io.StringIO(base64.b64decode(found["base64"]).decode("utf-8-sig"))))
        assert rows[0] == ["Submitted", "Account", "Your name", "Lunch"]
        assert rows[1][1:] == ["Viewer", "'=SUM(A1)", "Vegan"]
    viewer = service.export(record["id"], VIEWER, "")
    assert "csv" not in viewer["formats"] and "html" in viewer["formats"]
    with pytest.raises(ArtifactForbidden):
        service.export(record["id"], VIEWER, "csv")


def test_a_calculator_offers_no_csv(service):
    record = service.create(OWNER, "Tip", [{"path": "form.md", "content": "field: a | A | number | 2\nout: B | a*2"}],
                            kind="form")
    found = service.export(record["id"], OWNER, "")
    assert "csv" not in found["formats"] and not service.export(record["id"], OWNER, "csv")["ok"]


def test_the_core_reads_the_current_form_and_removes_an_upload(service):
    record = _form(service)
    core = CoreAdapter(service)
    assert core.read_source(record, "form.md").decode("utf-8") == FORM and core.read_source(record, "x.md") is None
    first = core.add_asset(record, "a.png", PNG, "image/png")
    second = core.add_asset(record, "b.png", PNG, "image/png")                 # the same bytes: one blob
    blob = service.store._blob_folder(record["id"]) / service.store.asset(record["id"], first["id"])["sha256"]
    assert core.remove_asset(record, first["id"]) and blob.exists()            # still named by the second
    assert core.remove_asset(record, second["id"]) and not blob.exists()
    assert not core.remove_asset(record, second["id"])
    with pytest.raises(ArtifactNotFound):
        service.store.read_blob(record["id"], blob.name, len(PNG))
