"""Review r8: a member of a shared collection opens the owner's indexed documents, never the files the indexer skipped."""

import asyncio

from tests.unit.knowledge.test_document_rag import make_index, write


def test_shared_collection_member_cannot_open_unindexed_files(tmp_path):
    index, _, _ = make_index(tmp_path)
    lease = write(tmp_path / "docs", "lease.md", "# Lease\n\nThe monthly rent of the flat is 950 euros, due on the 5th.\n")
    secret = write(tmp_path / "docs", ".env", "API_KEY=sk-live-123\n")
    key = write(tmp_path / "docs" / ".ssh", "id_rsa", "-----BEGIN OPENSSH PRIVATE KEY-----\n")
    source = index.add_source(str(tmp_path / "docs"), "anna")
    asyncio.run(index.index_source(source["id"]))
    collection = index.create_collection("Home", "anna")
    index.set_collection_sources(collection["id"], [source["id"]], "anna")
    index.add_collection_member(collection["id"], "marco", "anna")
    assert index.document_path_for(str(lease), "marco") == lease.resolve()       # indexed: served to the member
    assert index.document_path_for(str(secret), "marco") is None
    assert index.document_path_for(str(key), "marco") is None
    assert index.document_path_for(str(secret), "anna") == secret.resolve()      # the owner's own folder: unchanged
    assert index.document_path_for(str(lease), "luca") is None                   # not a member
