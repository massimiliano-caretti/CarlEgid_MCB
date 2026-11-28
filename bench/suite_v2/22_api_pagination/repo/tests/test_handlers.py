import pytest

from notesapi import handlers
from notesapi.storage import NoteStorage


@pytest.fixture(autouse=True)
def fresh_storage(monkeypatch):
    monkeypatch.setattr(handlers, "storage", NoteStorage())


def test_create_and_list():
    assert handlers.handle_create({"title": "Spesa", "tags": ["casa"]})[0] == 201
    handlers.handle_create({"title": "Lavoro"})
    status, body = handlers.handle_list({"tag": "casa"})
    assert status == 200 and [n["title"] for n in body["items"]] == ["Spesa"]


def test_create_errors():
    assert handlers.handle_create({"title": " "}) == (400, {"error": "title is required"})
