"""
I30: before a document collection is shared, the files with secrets, e-mail addresses, phone numbers, IBANs or
Italian tax codes are listed (computed at share time only) and the owner can leave them out of the collection:
members can then neither find nor open them.
"""

import asyncio

import pytest
from tests.unit.knowledge.test_document_rag import FakeClient, make_index, write

from engine.knowledge.share_check import find_sensitive, iban_valid, scan_files, tax_code_valid

CLEAN = "# Recipes\n\nMix flour and water, rest the dough for an hour, then bake at 220 degrees for twenty minutes.\n"
PERSONAL = ("# Contacts\n\nMario Rossi, mario.rossi@example.com, +39 333 123 4567.\n"
            "IBAN IT60 X054 2811 1010 0000 0123 456, codice fiscale RSSMRA85T10A562S.\n")
KEYS = "# Deploy\n\nThe deploy token is ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8 and it must stay private.\n"


def test_patterns_find_each_kind_and_validate_check_digits():
    found = find_sensitive(PERSONAL + KEYS)
    assert set(found) == {"email", "phone", "iban", "tax_code", "secret"}
    assert all("mario.rossi@example.com" not in sample for sample in found["email"])          # masked samples
    assert iban_valid("IT60X0542811101000000123456") and not iban_valid("IT61X0542811101000000123456")
    assert tax_code_valid("RSSMRA85T10A562S") and not tax_code_valid("RSSMRA85T10A562T")


def test_ordinary_text_has_no_findings():
    assert find_sensitive(CLEAN) == {}
    assert find_sensitive("Version 1.2.3 released on 2026-10-08, build 20261008, order 7731, page 12 of 340.") == {}
    assert find_sensitive("Invalid IBAN IT61 X054 2811 1010 0000 0123 456 and code ABCDEF12G34H567I") == {}


def test_redacted_secrets_still_count():
    """The indexer already redacted the secret in the chunk, but the original file (which members can open) holds it."""
    assert find_sensitive("token: [REDACTED secret]") == {"secret": ["[REDACTED secret]"]}


def test_scan_groups_by_file_and_marks_exclusions():
    result = scan_files([("/a.md", CLEAN), ("/b.md", PERSONAL), ("/b.md", KEYS), ("/c.md", "write to a@b.co")], {"/c.md"})
    assert result["scanned_files"] == 3 and result["files_with_matches"] == 2
    first = result["files"][0]
    assert first["path"] == "/b.md" and first["kinds"]["secret"] == 1 and len(first["samples"]) <= 3
    assert result["files"][1] == {"path": "/c.md", "kinds": {"email": 1}, "samples": [result["files"][1]["samples"][0]],
                                  "excluded": True}


def _shared_index(tmp_path):
    index, _, _ = make_index(tmp_path)
    folder = tmp_path / "docs"
    paths = {name: write(folder, f"{name}.md", text) for name, text in (("clean", CLEAN), ("personal", PERSONAL), ("keys", KEYS))}
    source = index.add_source(str(folder), "anna")
    asyncio.run(index.index_source(source["id"]))
    collection = index.create_collection("Home", "anna")
    index.set_collection_sources(collection["id"], [source["id"]], "anna")
    return index, collection, paths


def test_collection_check_lists_the_files_and_exclusions_hide_them(tmp_path):
    index, collection, paths = _shared_index(tmp_path)
    result = scan_files(index.collection_texts(collection["id"], "anna"))
    assert sorted(f["path"].rsplit("/", 1)[-1] for f in result["files"]) == ["keys.md", "personal.md"]
    assert index.collection_texts(collection["id"], "marco") is None                 # not the owner: nothing
    personal = next(f["path"] for f in result["files"] if f["path"].endswith("personal.md"))
    assert index.set_collection_exclusions(collection["id"], [personal, "/etc/passwd"], "anna") == {personal}
    assert index.set_collection_exclusions(collection["id"], [personal], "marco") is None
    index.add_collection_member(collection["id"], "marco", "anna")
    assert index.document_path_for(personal, "marco") is None                         # left out: not served
    assert index.document_path_for(str(paths["clean"]), "marco") is not None
    hits = asyncio.run(index.search("Mario Rossi contacts IBAN", "anna", collection_id=collection["id"], rerank=False))
    assert all(not hit.path.endswith("personal.md") for hit in hits)
    everything = asyncio.run(index.search("Mario Rossi contacts IBAN", "anna", rerank=False))   # outside the collection
    assert any(hit.path.endswith("personal.md") for hit in everything)


def test_without_exclusions_the_collection_search_is_unchanged(tmp_path):
    index, collection, _ = _shared_index(tmp_path)
    inside = asyncio.run(index.search("Mario Rossi contacts IBAN", "anna", collection_id=collection["id"], rerank=False))
    assert any(hit.path.endswith("personal.md") for hit in inside)


@pytest.fixture()
def api(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        test_client.app.state.services.knowledge._client = FakeClient()
        yield test_client


def test_share_check_route_is_for_the_owner_of_the_collection(api, tmp_path):
    def register(name):
        body = api.post("/api/auth/register", json={"username": name, "password": "secret1234-test-passphrase"}).json()
        return body["user"], {"Authorization": f"Bearer {body['token']}"}

    anna, anna_headers = register("anna")
    _, marco_headers = register("marco")
    knowledge = api.app.state.services.knowledge
    folder = tmp_path / "anna_docs"
    write(folder, "personal.md", PERSONAL)
    write(folder, "clean.md", CLEAN)
    source = knowledge.add_source(str(folder), anna["id"])
    asyncio.run(knowledge.index_source(source["id"]))
    collection = knowledge.create_collection("Home", anna["id"])
    knowledge.set_collection_sources(collection["id"], [source["id"]], anna["id"])

    check = api.get(f"/api/knowledge/collections/{collection['id']}/share-check", headers=anna_headers)
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["files_with_matches"] == 1 and body["files"][0]["path"].endswith("personal.md")
    assert "mario.rossi@example.com" not in check.text and body["excluded_paths"] == []
    assert api.get(f"/api/knowledge/collections/{collection['id']}/share-check", headers=marco_headers).status_code == 404
    path = body["files"][0]["path"]
    assert api.put(f"/api/knowledge/collections/{collection['id']}/exclusions", json={"paths": [path]},
                   headers=marco_headers).status_code == 404
    saved = api.put(f"/api/knowledge/collections/{collection['id']}/exclusions", json={"paths": [path]}, headers=anna_headers)
    assert saved.json() == {"excluded": [path]}
    again = api.get(f"/api/knowledge/collections/{collection['id']}/share-check", headers=anna_headers).json()
    assert again["files"][0]["excluded"] is True and again["excluded_paths"] == [path]
