import pytest

from notesapi import handlers
from notesapi.storage import NoteStorage


@pytest.fixture(autouse=True)
def storage(monkeypatch):
    fresh = NoteStorage()
    monkeypatch.setattr(handlers, "storage", fresh)
    for i in range(1, 46):
        fresh.create(f"n{i}", tags=["even"] if i % 2 == 0 else [])
    return fresh


def _titles(body):
    return [n["title"] for n in body["items"]]


def test_defaults():
    status, body = handlers.handle_list({})
    assert status == 200
    assert (body["page"], body["per_page"], body["total"], body["pages"]) == (1, 20, 45, 3)
    assert _titles(body) == [f"n{i}" for i in range(1, 21)]


def test_pages():
    status, body = handlers.handle_list({"page": "3", "per_page": "20"})
    assert status == 200 and _titles(body) == [f"n{i}" for i in range(41, 46)]
    status, body = handlers.handle_list({"page": "4"})
    assert status == 200 and body["items"] == [] and body["pages"] == 3
    status, body = handlers.handle_list({"per_page": "100"})
    assert len(body["items"]) == 45 and body["pages"] == 1


def test_tag_then_paginate():
    status, body = handlers.handle_list({"tag": "even", "page": "2", "per_page": "10"})
    assert status == 200
    assert (body["total"], body["pages"]) == (22, 3)
    assert _titles(body) == [f"n{i}" for i in range(22, 41, 2)]


@pytest.mark.parametrize("query", [{"page": "0"}, {"page": "-1"}, {"page": "abc"}, {"per_page": "0"},
                                   {"per_page": "101"}, {"per_page": "2.5"}])
def test_invalid(query):
    status, body = handlers.handle_list(query)
    assert status == 400 and isinstance(body.get("error"), str) and body["error"]


def test_empty(monkeypatch):
    monkeypatch.setattr(handlers, "storage", NoteStorage())
    status, body = handlers.handle_list({})
    assert status == 200 and body == {"items": [], "page": 1, "per_page": 20, "total": 0, "pages": 0}
