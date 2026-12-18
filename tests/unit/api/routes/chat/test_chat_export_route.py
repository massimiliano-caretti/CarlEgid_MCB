"""
GET /api/conversations/{id}/export (engine/api/chat_export.py, UNS-16) on the whole engine in memory: the HTML and
JSONL downloads, the earlier versions only with versions=true, the page's words in the asked language, a file
embedded only when it is the user's own, a temporary chat given only as a no-store download with its PDF made inside
its own TEMPORARY_CHAT folder, and the PDF's clear 503 when no printer is installed.
"""

from __future__ import annotations

import base64
import json
import tempfile

import pytest
from fastapi.testclient import TestClient

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app
    from engine.storage.temporary_chat import registry

    before = registry._data_dir, set(registry._known)
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client
    registry._data_dir = before[0]                     # the next tests never see this test's data folder
    registry._known.clear()
    registry._known.update(before[1])


def _register(api, username):
    response = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _chat_with_versions(api, headers=None) -> dict:
    """A chat whose answer was regenerated once: the first answer kept as a hidden version."""
    store = api.app.state.services.conversations
    chat = api.post("/api/conversations", json={}, headers=headers).json()
    question = store.add_message(chat["id"], "user", "What is ```code```?")
    store.add_message(chat["id"], "assistant", "first answer")
    store.archive_answer_variant(chat["id"], question)
    store.add_message(chat["id"], "assistant", "Second answer:\n\n```python\nprint('hi')\n```")
    return chat


def _export(api, chat, query="", headers=None):
    return api.get(f"/api/conversations/{chat['id']}/export?{query}", headers=headers)


def test_html_and_jsonl_downloads_without_the_earlier_versions_unless_asked(api):
    chat = _chat_with_versions(api)
    page = _export(api, chat, "format=html")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["content-disposition"].endswith('.html"') and "cache-control" not in page.headers
    assert "Second answer" in page.text and "first answer" not in page.text and 'class="tk-' in page.text
    assert "first answer" in _export(api, chat, "format=html&versions=true").text
    lines = _export(api, chat, "format=jsonl").text.splitlines()
    assert [json.loads(line)["role"] for line in lines] == ["user", "assistant"]
    with_versions = [json.loads(line) for line in _export(api, chat, "format=jsonl&versions=true").text.splitlines()]
    assert [line["meta"].get("hidden", False) for line in with_versions] == [False, False, True]
    whole = _export(api, chat, "format=json&versions=true").json()
    assert [m["content"] for m in whole["hidden_versions"]] == ["first answer"]
    assert "hidden_versions" not in _export(api, chat, "format=json").json()
    assert "first answer" not in _export(api, chat, "format=md").text
    assert _export(api, chat, "format=nonsense").text.startswith("# ")              # an unknown format: Markdown


def test_the_page_speaks_the_asked_language(api):
    chat = _chat_with_versions(api)
    assert "Esportata da CarlEgid il" in _export(api, chat, "format=html&lang=it").text


def test_only_the_users_own_files_are_embedded(api):
    owner, other = _register(api, "owner1"), _register(api, "other1")
    own_chat = api.post("/api/conversations", json={}, headers=owner).json()
    upload = api.post("/api/files/upload", data={"conversation_id": own_chat["id"]}, headers=owner,
                      files={"file": ("dot.png", PNG, "image/png")}).json()
    store = api.app.state.services.conversations
    store.add_message(own_chat["id"], "assistant", "a picture", attachments=[upload])
    assert 'src="data:image/png;base64,' in _export(api, own_chat, "format=html", owner).text
    foreign = api.post("/api/conversations", json={}, headers=other).json()
    store.add_message(foreign["id"], "assistant", "not mine", attachments=[upload])
    page = _export(api, foreign, "format=html", other).text
    assert "data:image/png" not in page and "dot.png: not embedded, the file is not available" in page
    assert _export(api, own_chat, "format=html", other).status_code == 404


def test_a_temporary_chat_is_a_no_store_download_and_its_pdf_is_made_in_its_folder(api, monkeypatch):
    from engine.api import chat_export_pdf
    from engine.core import temporary_scope

    chat = api.post("/api/conversations", json={"temporary": True}).json()
    api.app.state.services.conversations.add_message(chat["id"], "user", "hello")
    page = _export(api, chat, "format=html")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    seen = {}

    async def fake_page_pdf(services, html, markdown, title):
        seen["scope"] = temporary_scope.current()
        seen["tmp"] = tempfile.gettempdir()                    # where the printer's working files would go
        return b"%PDF-1.4 fake"

    monkeypatch.setattr(chat_export_pdf, "page_pdf", fake_page_pdf)
    pdf = _export(api, chat, "format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.headers["cache-control"] == "no-store"
    assert seen["scope"].conversation_id == chat["id"]
    assert seen["tmp"].endswith(f"TEMPORARY_CHAT/{chat['id']}/tmp")
    assert temporary_scope.current() is None and tempfile.gettempdir() != seen["tmp"]   # only during the render


def test_without_any_pdf_tool_the_answer_says_what_is_missing(api, monkeypatch):
    from engine.api import chat_export_pdf
    from engine.assistant.artifacts.kinds import office, pdf

    monkeypatch.setattr(pdf, "pdf_printer", lambda: None)
    monkeypatch.setattr(office, "missing_office", lambda: "LibreOffice is not installed")
    monkeypatch.setattr(chat_export_pdf, "typeset_available", lambda services: False)
    chat = _chat_with_versions(api)
    response = _export(api, chat, "format=pdf")
    assert response.status_code == 503 and "print it to PDF from the browser" in response.json()["detail"]
    assert _export(api, chat, "format=pdf_latex").status_code == 503


@pytest.mark.skipif(__import__("engine.assistant.artifacts.kinds.pdf", fromlist=["x"]).pdf_printer() is None,
                    reason="needs Google Chrome, Chromium or wkhtmltopdf")
def test_the_pdf_is_the_page_printed_offline(api):
    chat = _chat_with_versions(api)
    response = _export(api, chat, "format=pdf")
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response.headers["content-disposition"].endswith('.pdf"')
