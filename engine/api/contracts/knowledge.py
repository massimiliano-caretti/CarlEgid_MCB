"""Response contracts of document search (engine/api/routes/knowledge/knowledge.py): folders, collections, the
inspector and what the search can use on this machine. Called by the web interface's Documents panel."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class KnowledgeSourceRow(Contract):
    """A source as stored (engine/storage/schema.py knowledge_sources): POST /api/knowledge/sources answers it."""

    id: str
    user_id: str | None
    path: str
    status: str                  # waiting | indexing | ready | error
    file_count: int
    chunk_count: int
    created_at: str


class KnowledgeSource(KnowledgeSourceRow):
    """A source as the panel shows it (engine/knowledge/index_sources.py _public_source)."""

    kind: str                    # folder | mail | browsing | connector
    folders: list[str]           # the IMAP folders of a mailbox source
    connector: dict[str, str] | None = None   # a connector source: service, location, site, folder, label (PC-4.5)
    notice: Any                  # {text, key, params} of the last indexing, or null
    report: dict[str, int]       # files per import-report status


class KnowledgeSourceListItem(KnowledgeSource):
    collection_ids: list[str]


class ImportReport(Contract):
    source_id: str
    path: str
    summary: dict[str, int]
    files: list[dict[str, Any]]  # path, status, detail, updated_at: problems first


class MailFolders(Contract):
    folders: list[str]


class DocumentServices(Contract):
    """The document connectors a source can mirror, with their connector's state (GET /api/knowledge/connectors)."""

    services: list[dict[str, Any]]   # service, label, connector, connector_label, enabled, problem, credential, ready


class DocumentLocations(Contract):
    locations: list[dict[str, str]]  # id, label: the folders, document libraries or spaces to choose from


class Removed(Contract):
    removed: bool


class Collection(Contract):
    """A collection (knowledge_collections row); the listing adds source_ids and members or shared_by."""

    id: str
    user_id: str | None
    name: str
    created_at: str
    whole_small_documents: int = 0            # FEAT-6: 1 = small documents go whole into the automatic context
    whole_document_limit: int | None = None   # their limit in characters (None = knowledge.whole_small_document_chars)


class CollectionListItem(Collection):
    """Own: members, access "owner", shared_groups; shared with the account: shared_by, access read | write and
    via_groups (the account's groups it is shared with, PC-4.3)."""

    source_ids: list[str]
    access: str | None = None                 # owner | write | read
    shared_by: str | None = None              # the owner's account id (a collection shared with this account)
    via_groups: list[str] | None = None       # names of the account's groups that give it the collection
    shared_groups: int | None = None          # own: how many groups it is shared with


class CollectionGroup(Contract):
    """One group of the accounts as the sharing section shows it (PC-4.3, index_collection_groups.py)."""

    id: str
    name: str
    access: str                               # "" (none) | read | write | owner (the owning group: write)
    members: int                              # people in the group
    reach: int                                # of them, the ones who get the collection
    limited: int                              # the ones their groups' limit on shared collections keeps out


class CollectionGroups(Contract):
    """GET / PUT /api/knowledge/collections/{id}/groups: every group with its access for the collection."""

    collection_id: str
    owner_group: str | None
    groups: list[CollectionGroup]
    people: int                               # distinct people the collection reaches (groups and members)
    member_accounts: int                      # the accounts it is shared with one by one


class CollectionFolder(Contract):
    """An indexed folder of the collection's owner a writer chooses from (GET .../folders)."""

    id: str
    kind: str
    name: str
    status: str
    file_count: int
    in_collection: bool


class CollectionReindex(Contract):
    started: int                              # folders put to update


class CollectionMember(Contract):
    id: str
    username: str
    display_name: str


class ShareCheck(Contract):
    """The sensitive-data check before sharing (engine/knowledge/share_check.py scan_files)."""

    files: list[dict[str, Any]]  # path, kinds {kind: count}, masked samples, excluded
    files_with_matches: int
    scanned_files: int
    excluded_paths: list[str]


class Exclusions(Contract):
    excluded: list[str]


class SearchHit(Contract):
    path: str
    location: str | None
    score: Number
    text: str
    header: str | None


class DocumentInspection(Contract):
    """One indexed file in the inspector (engine/knowledge/inspector.py inspect_file)."""

    source_id: str
    path: str
    indexed: bool
    report: dict[str, Any] | None
    contextual_headers: bool
    chunks: list[dict[str, Any]]
    chunk_count: int
    offset: int
    limit: int
    passage: int | None = None              # GET /api/knowledge/passage: the position of the cited chunk


class QueryTest(Contract):
    """A query's hits with their rank in the dense, BM25 and fused rankings (engine/knowledge/inspector.py)."""

    query: str
    queries: list[Any]
    hits: list[dict[str, Any]]
    rankings: dict[str, list[dict[str, Any]]]


class KnowledgeCapabilities(Contract):
    """GET /api/knowledge/status: OCR, reranker and the formats this machine can read."""

    ocr: dict[str, Any]
    reranker: dict[str, Any]
    contextual_headers: bool
    formats: list[str]
    unavailable_formats: Any
    unavailable_details: Any
