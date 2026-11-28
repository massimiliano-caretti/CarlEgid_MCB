"""The office kinds through the real engine: an empty artifact of each kind from POST /api/artifacts without files, an
office file made into an artifact by POST /api/artifacts/import (multipart), its refusals, and the new exports."""

from __future__ import annotations

import base64
import json

import pytest

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

KINDS = ("document", "slides", "spreadsheet", "design", "dashboard", "whiteboard", "page")


def test_create_without_files_makes_the_kinds_blank(isolated_settings):
    with _client() as client:
        for kind in KINDS:
            created = _ok(client.post("/api/artifacts", json={"title": "Nuovo", "kind": kind}))
            assert created["kind"] == kind and created["title"] == "Nuovo" and created["current_version"] == 1
            listing = _ok(client.get(f"/api/artifacts/{created['id']}/files"))
            assert "index.html" in [entry["path"] for entry in listing["files"]]
        source = _ok(client.get(f"/api/artifacts/{created['id']}/source"))
        assert source["path"] == "index.html" and "<h1>Nuovo</h1>" in source["content"]
        refused = client.post("/api/artifacts", json={"title": "x", "kind": "poster"})
        assert refused.status_code == 400


def test_import_a_csv_and_export_it(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/artifacts/import", files={"file": ("Spese.csv", b"Voce,Euro\nAffitto,900\n",
                                                                     "text/csv")}, data={"title": ""}))
        assert made["kind"] == "spreadsheet" and made["title"] == "Spese"
        assert made["versions"][0]["author"] == "user" and made["versions"][0]["label"] == "Imported from Spese.csv"
        sheet = _ok(client.get(f"/api/artifacts/{made['id']}/source"))
        assert sheet["path"] == "sheet.json" and json.loads(sheet["content"])["sheets"][0]["cells"]["B2"] == {"v": 900}
        csv = _ok(client.get(f"/api/artifacts/{made['id']}/export", params={"format": "csv"}))
        assert csv["ok"] and base64.b64decode(csv["base64"]).decode() == "Voce,Euro\nAffitto,900\n"
        assert {"xlsx", "ods", "pdf", "csv", "json", "html"} <= set(csv["formats"])
        data = _ok(client.post("/api/artifacts/import", files={"file": ("Spese.csv", b"Voce,Euro\nAffitto,900\n")},
                               data={"kind": "dashboard", "title": "Dati spese"}))
        assert data["kind"] == "dashboard" and data["title"] == "Dati spese"


def test_import_a_word_document(isolated_settings):
    docx = pytest.importorskip("docx")
    import io

    document = docx.Document()
    document.add_heading("Verbale", level=1)
    out = io.BytesIO()
    document.save(out)
    with _client() as client:
        made = _ok(client.post("/api/artifacts/import", files={"file": ("verbale.docx", out.getvalue())}))
        assert made["kind"] == "document"
        assert _ok(client.get(f"/api/artifacts/{made['id']}/source"))["content"].startswith("# Verbale")


def test_import_refusals(isolated_settings):
    with _client() as client:
        refused = client.post("/api/artifacts/import", files={"file": ("tool.exe", b"MZ")})
        assert refused.status_code == 400 and "cannot become an artifact" in json.dumps(refused.json())
        wrong = client.post("/api/artifacts/import", files={"file": ("a.csv", b"a\n")}, data={"kind": "poster"})
        assert wrong.status_code == 400
