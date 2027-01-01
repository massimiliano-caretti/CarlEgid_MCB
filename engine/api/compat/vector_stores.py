"""
Vector stores and file search (FEAT-22b), OpenAI-shaped, over the existing document collections. Opt-in:
integrations.openai_api.vector_stores (off = every route answers 404 and nothing else changes).

  POST /v1/vector_stores                       {name} -> a new collection of the caller's account
  GET  /v1/vector_stores                       the collections the caller reaches (own, member, group grant)
  GET  /v1/vector_stores/{id}                  one of them, with its file counts
  POST /v1/vector_stores/{id}/files            multipart {file}: saved in the store's own folder (data/vector_stores/
                                               <collection>), at most MAX_FILE_BYTES; the folder is indexed by the
                                               usual background job (owner, or a group that may write it)
  GET  /v1/vector_stores/{id}/files            the files and their indexing status
  GET  /v1/vector_stores/{id}/files/{file_id}  one file: in_progress | completed | failed, from the import report
  POST /v1/vector_stores/{id}/search           {query, max_num_results} -> passages with their citation (file,
                                               location, score), the same hybrid search as the Documents panel

Every call checks the caller's account (the per-user API key's, else this computer's owner) against the collection's
permissions as they are now: a reader removed from the group, or another account, gets 404 at once. Store ids are
"vs_" + the collection id; file ids are "vsfile_" + a random token, valid only inside their store.
"""

from __future__ import annotations

import re
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from engine.api.compat.common import check_api_key, integration_settings
from engine.api.compat.fine_tuning_files import _save
from engine.api.compat.gpu_admission import caller_access
from engine.api.compat.v1_shapes import error
from engine.api.dependencies import get_services
from engine.core.service_views import ChatAgenda, ConversationStorage

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

STORE_PREFIX, FILE_PREFIX = "vs_", "vsfile_"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_RESULTS = 50
_FILE_NAME = re.compile(r"^(vsfile_[0-9a-f]{16})-(.+)$")


class VectorStoreBody(BaseModel):
    name: str = "Vector store"


class VectorStoreSearchBody(BaseModel):
    query: str
    max_num_results: int = 10


def enabled(services: ConversationStorage) -> bool:
    from engine.core.features import active

    return "api" in active(services.settings) and bool(integration_settings(services).get("vector_stores", False))


def caller(request: Request, services: ConversationStorage, form: bool = False) -> str | None:
    """The caller's account id after the /v1 key check; 404 when the switch is off (the routes do not exist)."""
    if not enabled(services):
        raise HTTPException(status_code=404, detail="Not Found")
    check_api_key(request, services, allow_form=form)
    return caller_access(request).user_id


def _missing(store_id: str):
    return error(f"No such vector store: {store_id}", 404, param="vector_store_id", code="vector_store_not_found")


def _collection(services: ChatAgenda, store_id: str, user_id: str | None, write: bool = False) -> dict | None:
    """The collection behind the store id when the account may use it now (write: owner or a writing group)."""
    if not store_id.startswith(STORE_PREFIX):
        return None
    collection_id = store_id[len(STORE_PREFIX):]
    knowledge = services.knowledge
    if write:
        return knowledge.writable_collection(collection_id, user_id)
    return knowledge.collection_for_user(collection_id, user_id)


def _folder(services: ChatAgenda, collection_id: str) -> Path:
    return Path(services.settings.paths.data_dir) / "vector_stores" / collection_id


def _source(services: ChatAgenda, row: dict) -> dict | None:
    """The store's own folder source (in its collection, owned by the collection's owner), None before the first file."""
    folder = str(_folder(services, row["id"]).resolve())
    return next((source for source in services.knowledge.list_sources(row["user_id"]) if source.get("path") == folder),
                None)


def _files(services: ChatAgenda, row: dict) -> list[dict]:
    """The store's files with their status: the import report of the last indexing run, else in progress."""
    folder = _folder(services, row["id"])
    source = _source(services, row)
    report = {}
    if source is not None:
        found = services.knowledge.import_report(source["id"], row["user_id"]) or {"files": []}
        report = {item["path"]: item for item in found["files"]}
    files = []
    for path in sorted(folder.glob(f"{FILE_PREFIX}*")) if folder.is_dir() else []:
        match = _FILE_NAME.match(path.name)
        if not match:
            continue
        item = report.get(str(path.resolve())) or report.get(str(path))
        status = ("in_progress" if item is None else "completed" if item["status"] == "indexed" else "failed")
        files.append({"id": match.group(1), "object": "vector_store.file", "vector_store_id": STORE_PREFIX + row["id"],
                      "created_at": int(path.stat().st_mtime), "usage_bytes": path.stat().st_size, "status": status,
                      "last_error": ({"code": "server_error", "message": f"{item['status']}: {item.get('detail') or ''}"}
                                     if status == "failed" else None),
                      "carlegid": {"filename": match.group(2)}})
    return files


def _store_object(services: ChatAgenda, row: dict) -> dict:
    files = _files(services, row)
    counts = {key: sum(1 for item in files if item["status"] == key) for key in ("in_progress", "completed", "failed")}
    return {"id": STORE_PREFIX + row["id"], "object": "vector_store", "name": row.get("name") or "",
            "created_at": _epoch(row.get("created_at")), "status": "in_progress" if counts["in_progress"] else "completed",
            "file_counts": {**counts, "cancelled": 0, "total": len(files)}, "usage_bytes": sum(f["usage_bytes"] for f in files),
            "metadata": {}}


def _epoch(iso: str | None) -> int:
    from datetime import datetime

    try:
        return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return int(time.time())


@router.post("/vector_stores")
async def create_store(body: VectorStoreBody, request: Request, services: ChatAgenda = Depends(get_services)):
    user_id = caller(request, services)
    try:
        row = services.knowledge.create_collection(body.name.strip() or "Vector store", user_id)
    except ValueError as exc:
        return error(str(exc.args[0]), 400, param="name")
    return _store_object(services, row)


@router.get("/vector_stores")
async def list_stores(request: Request, services: ChatAgenda = Depends(get_services)):
    user_id = caller(request, services)
    data = [_store_object(services, row) for row in services.knowledge.list_collections(user_id)]
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": False}


@router.get("/vector_stores/{store_id}")
async def get_store(store_id: str, request: Request, services: ChatAgenda = Depends(get_services)):
    row = _collection(services, store_id, caller(request, services))
    return _store_object(services, row) if row else _missing(store_id)


@router.post("/vector_stores/{store_id}/files")
async def add_file(store_id: str, request: Request, file: UploadFile = File(...),
                   services: ChatAgenda = Depends(get_services)):
    """A file into the store's folder, then the folder's usual indexing job (in the background)."""
    from engine.api.routes.knowledge.knowledge import _start_indexing

    user_id = caller(request, services, form=True)
    row = _collection(services, store_id, user_id, write=True)
    if row is None:
        return _missing(store_id)
    name = re.sub(r"[^\w.\- ]", "_", Path(file.filename or "file.txt").name).strip() or "file.txt"
    file_id = FILE_PREFIX + secrets.token_hex(8)
    folder = _folder(services, row["id"])
    try:
        _save(file.file, folder / f"{file_id}-{name}", MAX_FILE_BYTES)
    except ValueError as exc:
        return error(str(exc), 413, param="file")
    source = services.knowledge.add_source(str(folder), row["user_id"], collection_id=row["id"])
    _start_indexing(services, source, row["user_id"])
    return next(item for item in _files(services, row) if item["id"] == file_id)


@router.get("/vector_stores/{store_id}/files")
async def list_files(store_id: str, request: Request, services: ChatAgenda = Depends(get_services)):
    row = _collection(services, store_id, caller(request, services))
    if row is None:
        return _missing(store_id)
    data = _files(services, row)
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": False}


@router.get("/vector_stores/{store_id}/files/{file_id}")
async def get_file(store_id: str, file_id: str, request: Request, services: ChatAgenda = Depends(get_services)):
    row = _collection(services, store_id, caller(request, services))
    if row is None:
        return _missing(store_id)
    item = next((item for item in _files(services, row) if item["id"] == file_id), None)
    return item or error(f"No such file: {file_id}", 404, param="file_id", code="file_not_found")


@router.post("/vector_stores/{store_id}/search")
async def search(store_id: str, body: VectorStoreSearchBody, request: Request, services: ChatAgenda = Depends(get_services)):
    """The Documents panel's hybrid search on the collection; a member never sees the files left out of it."""
    user_id = caller(request, services)
    row = _collection(services, store_id, user_id)
    if row is None:
        return _missing(store_id)
    query = body.query.strip()
    if not query:
        return error("The query is empty", 400, param="query")
    owner = row["user_id"]
    hits = await services.knowledge.search(query, owner, top_k=max(1, min(body.max_num_results, MAX_RESULTS)),
                                           collection_id=row["id"], owner_view=owner == user_id)
    data = []
    for hit in hits:
        match = _FILE_NAME.match(Path(hit.path).name)
        data.append({"file_id": match.group(1) if match else None,
                     "filename": match.group(2) if match else Path(hit.path).name, "score": hit.score,
                     "attributes": {"location": hit.location, "path": hit.path if not match else None},
                     "content": [{"type": "text", "text": hit.text}]})
    return {"object": "vector_store.search_results.page", "search_query": [query], "data": data, "has_more": False,
            "next_page": None}
