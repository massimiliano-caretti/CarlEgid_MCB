import pytest

from notesapi import handlers
from notesapi.storage import NoteStorage


@pytest.fixture(autouse=True)
def fresh_storage(monkeypatch):
    monkeypatch.setattr(handlers, "storage", NoteStorage())


def test_create():
    status, body = handlers.handle_create({"title": " Spesa ", "body": "latte", "tags": ["casa"]})
    assert (status, body) == (201, {"id": 1, "title": "Spesa", "body": "latte", "tags": ["casa"]})
    assert handlers.handle_create({"title": "x", "tags": "casa"}) == (400, {"error": "tags must be a list of strings"})


def test_list_items_shape():
    handlers.handle_create({"title": "A", "tags": ["t"]})
    status, body = handlers.handle_list({"tag": "t"})
    assert status == 200 and body["items"] == [{"id": 1, "title": "A", "body": "", "tags": ["t"]}]
