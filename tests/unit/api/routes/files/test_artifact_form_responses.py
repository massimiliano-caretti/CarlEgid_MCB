"""
A form's responses through the real engine routes (engine/api/routes/files/artifact_responses.py, runtime/
form_responses.py), the artifacts core replaced by tests/support/fakes/artifact_core.py:
  - anyone who may open a collecting form submits; the answer names only the response (id, time);
  - the answers are checked by the engine as by the page (required, e-mail, bounds, options, file type and size);
  - the responses are read and deleted by the owner and the editors only, never by a reader: not through the form
    routes, nor through the generic db routes (list, get, query, batch, the collections' overview);
  - the form's limit and the rate per account per minute answer 409 / 429; a calculator or another kind refuses;
  - deleting a response removes its uploaded file.
"""

from __future__ import annotations

import json
from contextlib import contextmanager

from fastapi.testclient import TestClient

from engine.assistant.artifacts.runtime import form_responses
from tests.support.fakes.artifact_core import FakeArtifactCore

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "/api/artifacts/{}/runtime"
PDF = b"%PDF-1.4\n" + b"0" * 64
SOURCE = """# Open day
mode: collect
field: who | Your name | text*(2, 40)
field: mail | E-mail | email*
field: lunch | Lunch | radio(Any, Vegetarian)*
field: days | Workshops | multi(Morning, Afternoon)
field: guests | Guests | number(0, 5)
field: score | How excited? | rating
field: cv | Portfolio | file(pdf, 1)
field: ok | I agree | check*
"""
GOOD = {"who": "  Sam  Doe ", "mail": "sam@example.org", "lunch": "Vegetarian", "days": ["Afternoon"], "guests": "2",
        "score": 4, "ok": True}


def _ok(response):
    assert response.status_code == 200, (response.request.url, response.status_code, response.text[:300])
    return response.json()


@contextmanager
def _engine(source: str = SOURCE, capabilities=("db",), kind: str = "form"):
    """(the owner's local client, a reader's client (the shared link), an editor's client, the fake core, ids)."""
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        services = app.state.services
        core = FakeArtifactCore()
        services.artifacts = core
        reader = services.users.register("reader-account", "correct-horse-2", "Reader")
        editor = services.users.register("editor-account", "correct-horse-3", "Editor")
        core.add("form1", None, list(capabilities), visibility="shared", share_token="tok", title="Open day", kind=kind,
                 files={"form.md": source}, members={editor["id"]: "editor"})
        as_reader = TestClient(app, client=LAN)
        as_reader.headers.update({"Authorization": f"Bearer {services.users.create_session(reader['id'])}",
                                  "X-CarlEgid-Share": "tok"})
        as_editor = TestClient(app, client=LAN)
        as_editor.headers["Authorization"] = f"Bearer {services.users.create_session(editor['id'])}"
        yield local, as_reader, as_editor, core, reader


def _send(client, answers, files=None):
    sent = [("answers", (None, json.dumps(answers), "text/plain"))]
    sent += [(f"file.{name}", value) for name, value in (files or {}).items()]
    return client.post(f"{BASE.format('form1')}/form/responses", files=sent)


def test_a_reader_submits_and_learns_only_the_receipt(isolated_settings):
    with _engine() as (local, reader_client, editor_client, core, reader):
        answer = _ok(_send(reader_client, GOOD, {"cv": ("cv.pdf", PDF, "application/pdf")}))
        assert set(answer) == {"id", "submitted_at"}
        listed = _ok(local.get(f"{BASE.format('form1')}/form/responses"))
        assert listed["count"] == 1 and listed["limit"] == form_responses.MAX_RESPONSES
        response = listed["responses"][0]
        assert response["account"] == reader["id"] and response["name"] == "Reader"
        answers = response["answers"]
        assert answers["who"] == "Sam Doe" and answers["lunch"] == "Vegetarian" and answers["days"] == ["Afternoon"]
        assert answers["guests"] == 2 and answers["score"] == 4 and answers["ok"] is True
        assert answers["cv"] == {"asset": "asset1", "name": "cv.pdf", "size": len(PDF), "type": "application/pdf"}
        assert core.assets[0]["data"] == PDF and core.assets[0]["content_type"] == "application/pdf"
        assert _ok(editor_client.get(f"{BASE.format('form1')}/form/responses"))["count"] == 1


def test_a_reader_never_reads_the_responses_through_any_route(isolated_settings):
    with _engine() as (local, reader_client, editor_client, core, reader):
        _ok(_send(reader_client, GOOD))
        url = BASE.format("form1")
        assert reader_client.get(f"{url}/form/responses").status_code == 403
        doc_id = _ok(local.get(f"{url}/form/responses"))["responses"][0]["id"]
        assert reader_client.delete(f"{url}/form/responses/{doc_id}").status_code == 403
        for refused in (reader_client.get(f"{url}/db/{form_responses.RESPONSES}"),
                        reader_client.get(f"{url}/db/{form_responses.RESPONSES}/{doc_id}"),
                        reader_client.post(f"{url}/db/{form_responses.RESPONSES}/query", json={"filters": []}),
                        reader_client.put(f"{url}/db/{form_responses.RESPONSES}/x", json={"data": {"a": 1}}),
                        reader_client.delete(f"{url}/db/{form_responses.RESPONSES}/{doc_id}"),
                        reader_client.post(f"{url}/db/batch", json={"operations": [
                            {"op": "delete", "collection": form_responses.RESPONSES, "id": doc_id}]})):
            assert refused.status_code == 403, refused.text
        overview = _ok(reader_client.get(f"{url}/db"))
        assert form_responses.RESPONSES not in [row["name"] for row in overview["collections"]]
        _ok(reader_client.put(f"{url}/db/notes/n1", json={"data": {"a": 1}}))     # the shared db stays usable
        assert form_responses.RESPONSES in [row["name"] for row in _ok(local.get(f"{url}/db"))["collections"]]
        assert _ok(editor_client.get(f"{url}/db/{form_responses.RESPONSES}"))["documents"]


def test_the_engine_checks_every_answer(isolated_settings):
    with _engine() as (local, reader_client, editor_client, core, reader):
        for changed, status in (({"who": ""}, 422), ({"who": "S"}, 422), ({"mail": "not-an-address"}, 422),
                                ({"lunch": "Fish"}, 422), ({"guests": 9}, 422), ({"guests": "many"}, 422),
                                ({"score": 6}, 422), ({"ok": False}, 422), ({"days": ["Night"]}, 422)):
            assert _send(reader_client, {**GOOD, **changed}).status_code == status, changed
        assert _send(reader_client, GOOD, {"cv": ("cv.exe", b"MZ" * 10, "application/octet-stream")}).status_code == 415
        assert _send(reader_client, GOOD, {"cv": ("cv.pdf", b"not a pdf", "application/pdf")}).status_code == 415
        assert _send(reader_client, GOOD, {"cv": ("cv.pdf", PDF + b"0" * (1024 * 1024), "application/pdf")}).status_code == 413
        assert _ok(local.get(f"{BASE.format('form1')}/form/responses"))["count"] == 0 and not core.assets


def test_limits_rate_and_deleting(isolated_settings, monkeypatch):
    with _engine(SOURCE.replace("mode: collect", "mode: collect\nlimit: 3")) as (local, reader_client, editor_client,
                                                                                 core, reader):
        monkeypatch.setattr(form_responses, "RATE_PER_MINUTE", 2)
        _ok(_send(reader_client, GOOD, {"cv": ("cv.pdf", PDF, "application/pdf")}))
        _ok(_send(reader_client, GOOD))
        too_fast = _send(reader_client, GOOD)
        assert too_fast.status_code == 429 and "minute" in too_fast.json()["detail"]
        _ok(_send(editor_client, GOOD))                                 # another account: its own rate
        full = _send(editor_client, GOOD)
        assert full.status_code == 409 and "no more responses" in full.json()["detail"]
        listed = _ok(editor_client.get(f"{BASE.format('form1')}/form/responses"))
        assert listed["count"] == 3 and listed["limit"] == 3
        first = listed["responses"][0]
        assert first["answers"]["cv"]["asset"] == "asset1"
        assert _ok(editor_client.delete(f"{BASE.format('form1')}/form/responses/{first['id']}"))["deleted"] is True
        assert core.assets[0].get("removed") is True
        assert _ok(local.get(f"{BASE.format('form1')}/form/responses"))["count"] == 2


def test_a_calculator_takes_no_response(isolated_settings):
    calculator = "# Tip\nfield: bill | Bill | number | 10\nout: Total | bill * 1.1 | euro\n"
    with _engine(calculator) as (local, reader_client, editor_client, core, reader):
        assert _send(reader_client, {"bill": 3}).status_code == 409
        assert local.get(f"{BASE.format('form1')}/form/responses").status_code == 409


def test_another_kind_takes_no_response(isolated_settings):
    with _engine(kind="page") as (local, reader_client, editor_client, core, reader):
        assert _send(reader_client, GOOD).status_code == 404
