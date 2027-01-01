"""
Knowledge routes: indexed folders, document collections and search in the documents.
"""

import asyncio
import mimetypes

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.chat import Ok
from engine.api.contracts.knowledge import (
    Collection, CollectionListItem, CollectionMember, DocumentInspection, DocumentLocations, DocumentServices,
    Exclusions, ImportReport, KnowledgeCapabilities, KnowledgeSource, KnowledgeSourceListItem, KnowledgeSourceRow,
    MailFolders, QueryTest, Removed, SearchHit, ShareCheck
)
from engine.api.contracts.records import Deleted
from engine.api.dependencies import current_user_id, get_access, get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.core.service_views import ChatAgenda, ChatMemory, MemoryKnowledge

router = APIRouter(prefix="/api/knowledge", tags=["documents"])


class SourceBody(BaseModel):
    path: str
    collection_id: str | None = None          # also put the folder in this collection


class MailSourceBody(BaseModel):
    folders: list[str] = Field(default_factory=list)   # IMAP folders to index (e.g. ["INBOX", "Work"])
    collection_id: str | None = None


class ConnectorSourceBody(BaseModel):
    service: str                              # onedrive | sharepoint | gdrive | confluence
    location: str = ""                        # a folder path / library id / folder id / space key
    site: str = ""                            # SharePoint: the site
    folder: str = ""                          # OneDrive / SharePoint: a folder inside the library
    label: str = ""                           # what the panel shows
    refresh_hours: float | None = None        # None / 0 = the global interval
    collection_id: str | None = None


class CollectionBody(BaseModel):
    name: str


class CollectionUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None         # standing instructions for the chats that search this collection
    model: str | None = None                # preferred model of those chats ("" = none)
    whole_small_documents: bool | None = None   # FEAT-6: small documents go whole into the automatic document context
    whole_document_limit: int | None = None     # their limit in characters (0 = knowledge.whole_small_document_chars)


class CollectionSourcesBody(BaseModel):
    source_ids: list[str] = Field(default_factory=list)


class MemberBody(BaseModel):
    username: str


class SourceUpdate(BaseModel):
    sync_enabled: bool | None = None
    refresh_hours: float | None = None      # 0 = the global interval


def _start_indexing(services: ChatAgenda, source: dict, user_id: str | None) -> None:
    remote = source.get("connector") or {}          # a connector source: its service and root, not the mirror path
    where = f"{remote.get('service')}: {remote.get('label') or remote.get('location') or '/'}" if remote else ""
    services.scheduler.start_background_job(
        f"Indexing {where or source['path']}", "documents", user_id,
        lambda progress: services.knowledge.index_source(source["id"], progress),
    )


@router.get("/sources", **typed(list[KnowledgeSourceListItem]))
async def list_sources(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    return services.knowledge.list_sources(user_id)


@router.post("/sources", **typed(KnowledgeSourceRow))
async def add_source(body: SourceBody, user_id: str | None = Depends(current_user_id), services: ChatAgenda = Depends(get_services),
                     access: Access = Depends(get_access)):
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can index folders of this computer"))
    try:
        source = services.knowledge.add_source(body.path, user_id, collection_id=body.collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    _start_indexing(services, source, user_id)
    return source


@router.get("/mail/folders", **typed(MailFolders))
async def mail_folders(services: MemoryKnowledge = Depends(get_services), access: Access = Depends(get_access)):
    """The folders of the mailbox of the `email` settings (for the "Add mailbox" dialog)."""
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can index the mailbox"))
    syncer = services.knowledge.mail_syncer
    if syncer is None:
        raise HTTPException(status_code=404, detail=msg("Mailbox sources are not available"))
    from engine.knowledge.mail_source import MailSourceError

    try:
        return {"folders": await asyncio.to_thread(syncer.folders)}
    except MailSourceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=502, detail=f"IMAP: {exc}") from exc


@router.post("/mail", **typed(KnowledgeSource))
async def add_mail_source(body: MailSourceBody, user_id: str | None = Depends(current_user_id),
                          services: ChatAgenda = Depends(get_services), access: Access = Depends(get_access)):
    """The mailbox (chosen folders) as a document source: mirrored locally and indexed; one per user."""
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("Only the owner can index the mailbox"))
    try:
        source = services.knowledge.add_mail_source(body.folders, user_id, collection_id=body.collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    _start_indexing(services, source, user_id)
    return source


def _connector_syncer(services: MemoryKnowledge):
    syncer = services.knowledge.connector_syncer
    if syncer is None:
        raise HTTPException(status_code=404, detail=msg("Document connectors are not available"))
    return syncer


@router.get("/connectors", **typed(DocumentServices))
async def document_services(services: MemoryKnowledge = Depends(get_services), _: Access = Depends(require_owner)):
    """OneDrive, SharePoint, Google Drive, Confluence with their connector's state (no request to any service)."""
    syncer = _connector_syncer(services)
    return {"services": await asyncio.to_thread(syncer.services)}


@router.get("/connectors/{service}/locations", **typed(DocumentLocations))
async def document_locations(service: str, site: str = "", user_id: str | None = Depends(current_user_id),
                             services: MemoryKnowledge = Depends(get_services), _: Access = Depends(require_owner)):
    """What can be mirrored: the folders, a site's document libraries or the spaces (asks the service)."""
    syncer = _connector_syncer(services)
    from engine.integrations.connectors.spec import ConnectorError

    try:
        return {"locations": await syncer.locations(service, site, user_id=user_id)}
    except ConnectorError as exc:
        status = 409 if exc.kind in ("refused", "invalid_input") else 502
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/connector", **typed(KnowledgeSource))
async def add_connector_source(body: ConnectorSourceBody, user_id: str | None = Depends(current_user_id),
                               services: ChatAgenda = Depends(get_services), _: Access = Depends(require_owner)):
    """A folder, library or space of a document connector as a source: mirrored locally, indexed, kept in sync."""
    syncer = _connector_syncer(services)
    row = next((item for item in await asyncio.to_thread(syncer.services) if item["service"] == body.service), None)
    if row is not None and not row["ready"]:
        raise HTTPException(status_code=409, detail=msg("Turn on the {connector} connector first (Settings > "
                                                        "Connectors)", connector=row["connector_label"]))
    try:
        source = services.knowledge.add_connector_source(
            body.service, body.location, user_id, site=body.site, folder=body.folder, label=body.label,
            refresh_hours=body.refresh_hours, collection_id=body.collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    _start_indexing(services, source, user_id)
    return source


@router.post("/sources/{source_id}/reindex", **typed(Ok))
async def reindex(source_id: str, user_id: str | None = Depends(current_user_id), services: ChatAgenda = Depends(get_services)):
    source = services.knowledge.get_source(source_id)
    if not source or source["user_id"] != user_id:
        raise HTTPException(status_code=404, detail=msg("Folder not found"))
    _start_indexing(services, source, user_id)
    return {"ok": True}


@router.delete("/sources/{source_id}", **typed(Deleted))
async def remove_source(source_id: str, user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    return {"deleted": services.knowledge.remove_source(source_id, user_id)}


# --------------------------------------------------------------------------- #
# Collections ("Home", "Work", "Papers"...): groups of folders a chat can select
# --------------------------------------------------------------------------- #

@router.patch("/sources/{source_id}", **typed(KnowledgeSource))
async def update_source(source_id: str, body: SourceUpdate, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    """Per-folder sync: on/off and the refresh interval in hours (0 = the global one)."""
    source = services.knowledge.update_source(source_id, user_id, body.sync_enabled, body.refresh_hours)
    if source is None:
        raise HTTPException(status_code=404, detail=msg("Folder not found"))
    return source


@router.get("/open")
async def open_document(path: str, user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    """Serves an indexed document to its owner (or to a member of a collection that holds it): the citations open here."""
    from engine.api.routes.files.files import file_response

    file = services.knowledge.document_path_for(path, user_id)
    if file is None:
        raise HTTPException(status_code=404, detail=msg("Document not found"))
    mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    return file_response({"path": str(file), "mime": mime, "name": file.name}, "inline")


@router.get("/sources/{source_id}/report", **typed(ImportReport))
async def import_report(source_id: str, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    """Per-file import report of a folder: what was indexed, partially read, skipped or failed, and why."""
    report = services.knowledge.import_report(source_id, user_id)
    if report is None:
        raise HTTPException(status_code=404, detail=msg("Folder not found"))
    return report


@router.get("/collections", **typed(list[CollectionListItem]))
async def list_collections(user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    return services.knowledge.list_collections(user_id)


@router.post("/collections", **typed(CollectionListItem))
async def create_collection(body: CollectionBody, user_id: str | None = Depends(current_user_id),
                            services: MemoryKnowledge = Depends(get_services)):
    try:
        return services.knowledge.create_collection(body.name, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


@router.patch("/collections/{collection_id}", **typed(Collection))
async def update_collection(collection_id: str, body: CollectionUpdate, user_id: str | None = Depends(current_user_id),
                            services: MemoryKnowledge = Depends(get_services)):
    """Rename, and/or set the description, the standing instructions, the preferred model and the whole small
    documents switch with its limit (FEAT-6)."""
    knowledge = services.knowledge
    collection = None
    try:
        if body.name is not None:
            collection = knowledge.rename_collection(collection_id, body.name, user_id)
            if collection is None:
                raise HTTPException(status_code=404, detail=msg("Collection not found"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    fields = {key: value for key, value in (("description", body.description), ("instructions", body.instructions),
                                            ("model", body.model), ("whole_small_documents", body.whole_small_documents),
                                            ("whole_document_limit", body.whole_document_limit)) if value is not None}
    if fields or collection is None:
        collection = knowledge.update_collection(collection_id, user_id, **fields)
    if collection is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return collection


def _member_rows(services: ChatMemory, collection_id: str) -> list[dict]:
    rows = []
    for member_id in services.knowledge.collection_members(collection_id):
        user = services.users.get(member_id)
        rows.append({"id": member_id, "username": user["username"] if user else member_id,
                     "display_name": user["display_name"] if user else member_id})
    return rows


@router.get("/collections/{collection_id}/members", **typed(list[CollectionMember]))
async def list_members(collection_id: str, user_id: str | None = Depends(current_user_id),
                       services: ChatMemory = Depends(get_services)):
    if not services.knowledge.get_collection(collection_id, user_id):
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return _member_rows(services, collection_id)


@router.post("/collections/{collection_id}/members", **typed(list[CollectionMember]))
async def add_member(collection_id: str, body: MemberBody, user_id: str | None = Depends(current_user_id),
                     services: ChatMemory = Depends(get_services)):
    """Shares the collection (read-only) with another user of this computer, by user name (groups: PC-4.3,
    collection_groups.py)."""
    user = services.users.find_by_username(body.username.strip())
    if user is None:
        raise HTTPException(status_code=404, detail=msg("User not found"))
    if not services.knowledge.add_collection_member(collection_id, user["id"], user_id):
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return _member_rows(services, collection_id)


@router.delete("/collections/{collection_id}/members/{member_id}", **typed(Removed))
async def remove_member(collection_id: str, member_id: str, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    return {"removed": services.knowledge.remove_collection_member(collection_id, member_id, user_id)}


class ExclusionsBody(BaseModel):
    paths: list[str] = Field(default_factory=list)


@router.get("/collections/{collection_id}/share-check", **typed(ShareCheck))
async def share_check(collection_id: str, user_id: str | None = Depends(current_user_id),
                      services: MemoryKnowledge = Depends(get_services)):
    """
    Before sharing (owner of the collection only): the files whose indexed text contains secrets, e-mail addresses,
    phone numbers, IBANs or tax codes, with masked samples, so they can be left out. Computed now, never stored.
    """
    from engine.knowledge.share_check import scan_files

    rows = services.knowledge.collection_texts(collection_id, user_id)
    if rows is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    excluded = services.knowledge.collection_exclusions(collection_id)
    result = await asyncio.to_thread(scan_files, rows, excluded)
    return {**result, "excluded_paths": sorted(excluded)}


@router.put("/collections/{collection_id}/exclusions", **typed(Exclusions))
async def set_exclusions(collection_id: str, body: ExclusionsBody, user_id: str | None = Depends(current_user_id),
                         services: MemoryKnowledge = Depends(get_services)):
    """Files left out of the collection: no longer searched nor opened through it (by the owner's chats too)."""
    excluded = services.knowledge.set_collection_exclusions(collection_id, body.paths, user_id)
    if excluded is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return {"excluded": sorted(excluded)}


@router.put("/collections/{collection_id}/sources", **typed(CollectionListItem))
async def set_collection_sources(collection_id: str, body: CollectionSourcesBody, user_id: str | None = Depends(current_user_id),
                                 services: MemoryKnowledge = Depends(get_services)):
    collection = services.knowledge.set_collection_sources(collection_id, body.source_ids, user_id)
    if collection is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return collection


@router.delete("/collections/{collection_id}", **typed(Deleted))
async def delete_collection(collection_id: str, services: MemoryKnowledge = Depends(get_services),
                            access: Access = Depends(get_access)):
    """Its owner, or the administrator (PC-4.3: a group that may write it never deletes it)."""
    knowledge = services.knowledge
    row = knowledge.collection_row(collection_id)
    owner = row["user_id"] if row is not None and access.owner else access.user_id
    return {"deleted": knowledge.delete_collection(collection_id, owner)}


# --------------------------------------------------------------------------- #
# Search and capabilities
# --------------------------------------------------------------------------- #

@router.get("/search", **typed(list[SearchHit]))
async def search(q: str, collection_id: str | None = None, user_id: str | None = Depends(current_user_id),
                 services: MemoryKnowledge = Depends(get_services)):
    # The user's own documents (owner_view: a collection's exclusions hide files from its members only), or the ones
    # of a collection shared with them, as a member or through a group (PC-4.3): its left-out files stay hidden
    shared = services.knowledge.collection_for_user(collection_id, user_id) if collection_id else None
    owner = shared["user_id"] if shared else user_id
    hits = await services.knowledge.search(q, owner, top_k=10, collection_id=collection_id or None,
                                           owner_view=owner == user_id)
    return [{"path": h.path, "location": h.location, "score": h.score, "text": h.text, "header": h.header} for h in hits]


# --------------------------------------------------------------------------- #
# Document inspector (engine/knowledge/inspector.py): per-user, like search and the citations
# --------------------------------------------------------------------------- #

class QueryTestBody(BaseModel):
    query: str
    collection_id: str | None = None        # a collection the user owns or is a member of ("" / None = all their documents)
    source_id: str | None = None            # or one folder (own, or in a collection shared with them)
    top_k: int = 10
    rerank: bool = True


@router.get("/inspect", **typed(DocumentInspection))
async def inspect_document(source_id: str, path: str, offset: int = 0, limit: int = 200,
                           user_id: str | None = Depends(current_user_id), services: MemoryKnowledge = Depends(get_services)):
    """Extractor, quality, OCR status and the chunks (headers, locations, boundaries) of one indexed file."""
    from engine.knowledge.inspector import inspect_file

    result = await asyncio.to_thread(inspect_file, services.knowledge, source_id, path, user_id, offset, limit)
    if result is None:
        raise HTTPException(status_code=404, detail=msg("Document not found"))
    return result


@router.get("/passage", **typed(DocumentInspection))
async def cited_passage(chunk_id: str, user_id: str | None = Depends(current_user_id),
                        services: MemoryKnowledge = Depends(get_services)):
    """The passage a citation points to, with its neighbours (a document that opens at no page: text, slides, sheets)."""
    from engine.knowledge.inspector import inspect_passage

    result = await asyncio.to_thread(inspect_passage, services.knowledge, chunk_id, user_id)
    if result is None:
        raise HTTPException(status_code=404, detail=msg("Document not found"))
    return result


@router.post("/query-test", **typed(QueryTest))
async def query_test(body: QueryTestBody, user_id: str | None = Depends(current_user_id),
                     services: MemoryKnowledge = Depends(get_services)):
    """A query through the hybrid search with the rank of every hit in the dense, BM25 and fused rankings."""
    from engine.knowledge.inspector import query_test as run_query_test

    if not body.query.strip():
        raise HTTPException(status_code=400, detail=msg("Empty message"))
    result = await run_query_test(services.knowledge, body.query.strip(), user_id, body.collection_id, body.source_id,
                                  body.top_k, body.rerank)
    if result is None:
        raise HTTPException(status_code=404, detail=msg("Collection not found"))
    return result


async def _granite_used(settings) -> bool:
    """Granite-Docling reads the scans first (knowledge.ocr granite_docling, or auto with the switch) and can run."""
    from engine.knowledge import granite_docling

    wanted = settings.ocr == "granite_docling" or (settings.ocr == "auto" and bool(settings.granite_docling))
    return wanted and await asyncio.to_thread(granite_docling.worker_for) is not None


@router.get("/status", **typed(KnowledgeCapabilities))
async def capabilities(services: MemoryKnowledge = Depends(get_services)):
    """What document search can use on this machine: OCR engine, reranker (with how to enable what is missing)."""
    from engine.core.platform.program_paths import which
    from engine.knowledge.ocr import install_hint, tesseract_program

    from engine.knowledge.loaders.documents import supported_extensions, unavailable_details, unavailable_formats
    from engine.knowledge.reranker import install_guide
    from engine.tools.personal.knowledge import memory_free_mb

    knowledge = services.knowledge
    reranker = await knowledge.reranker.status()
    settings = services.settings.knowledge
    ram_mb, vram_mb = memory_free_mb()
    llama_server = None if reranker.available else await knowledge.reranker.llama_server()
    models_dir = str(getattr(getattr(services.settings, "paths", None), "models_dir", "") or "") or None
    guide = install_guide(ram_mb, vram_mb, models_dir=models_dir, llama_server=llama_server)
    return {
        "ocr": {"mode": settings.ocr, "tesseract": bool(tesseract_program()), "pdftoppm": bool(which("pdftoppm")),
                "granite_docling": await _granite_used(settings),
                "install": {"tesseract": install_hint("tesseract"), "pdftoppm": install_hint("pdftoppm")}},
        "reranker": {"mode": settings.reranker, **reranker.to_dict(),
                     "install": " && ".join(guide["steps"]) + "  # a reranker GGUF for llama.cpp's llama-server; "
                                "CarlEgid never downloads it",
                     "guide": guide},
        "contextual_headers": settings.contextual_headers,
        "formats": sorted(supported_extensions()),
        "unavailable_formats": unavailable_formats(),
        # kind (package | program), what to install and the full message, per format nothing here reads
        "unavailable_details": unavailable_details(),
    }
