"""
/v1/files for fine-tuning (proposal item 07), OpenAI API spec 2.3.0: the training files a fine-tuning job names.
Owner only, like the Training page (a local client, or an admin account's full key; a read-only key may read).

  POST   /v1/files                  multipart {file, purpose: "fine-tune"} -> the file object; the upload is checked
                                    line by line at once (fine_tuning_data.check_lines): a file with a bad line is
                                    refused with the line numbers and why, never accepted and failed later
  GET    /v1/files                  {purpose, limit, order, after} -> {"object": "list", data, first_id, last_id,
                                    has_more}
  GET    /v1/files/{id}             the file object
  GET    /v1/files/{id}/content     the bytes as uploaded (a job's result file: its CSV)
  DELETE /v1/files/{id}             {"id", "object": "file", "deleted": true}: the bytes go to CarlEgid's Trash
                                    (recoverable), never removed for good; a job already made keeps its own dataset

Files are written under <training_root>/api (fine_tuning_store.py), streamed to disk with their SHA-256 (never read
into memory whole), at most MAX_FILE_BYTES each.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from engine.api.compat import fine_tuning_store as store
from engine.api.compat.common import api_caller, check_api_key, check_raw_model_access
from engine.api.compat.gpu_admission import caller_access
from engine.api.compat.v1_shapes import error, invalid
from engine.api.dependencies import get_services
from engine.core.service_views import SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

PURPOSE, RESULTS = "fine-tune", "fine-tune-results"
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_LIST = 10_000
CHUNK = 1 << 20


# --------------------------------------------------------------------------- #
# Who may call
# --------------------------------------------------------------------------- #

def owner_access(request: Request, services: SettingsView, write: bool, form: bool = False) -> Access:
    """The owner's Access, else 403; a write needs a full key, a read also takes a read-only one. 404 when the API
    feature is off (the /v1 API does not exist then)."""
    from engine.core.features import active
    from engine.security.auth.api_keys import SCOPE_FULL, SCOPE_READ_ONLY

    if "api" not in active(services.settings):
        raise HTTPException(status_code=404, detail="Not Found")
    check_api_key(request, services, allow_form=form)
    check_raw_model_access(request)
    caller = api_caller(request)
    if caller is not None and caller.scope not in ((SCOPE_FULL,) if write else (SCOPE_FULL, SCOPE_READ_ONLY)):
        raise HTTPException(status_code=403, detail="This API key is not valid for fine-tuning (a full key is needed)")
    access = caller_access(request)
    if not access.owner:
        raise HTTPException(status_code=403, detail="Fine-tuning is reserved for the owner of CarlEgid")
    return access


def not_found(kind: str, item_id: str, param: str = "id") -> JSONResponse:
    return error(f"No such {kind}: {item_id}", 404, param=param, code=f"{kind}_not_found".replace(" ", "_"))


def page(items: list[dict], after: str | None, limit: int, maximum: int) -> tuple[list[dict], bool]:
    """The page after the item `after` (OpenAI's cursor), at most `limit` (1..maximum) items, and whether more follow."""
    if after:
        index = next((i for i, item in enumerate(items) if item["id"] == after), None)
        items = items[index + 1:] if index is not None else []
    limit = max(1, min(int(limit), maximum))
    return items[:limit], len(items) > limit


def listing(data: list[dict], more: bool) -> dict:
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": more}


# --------------------------------------------------------------------------- #
# The file object
# --------------------------------------------------------------------------- #

def file_object(record: dict) -> dict:
    return {"id": record["id"], "object": "file", "bytes": record.get("bytes") or 0,
            "created_at": int(record.get("created_at") or 0), "filename": record.get("filename") or "",
            "purpose": record.get("purpose") or PURPOSE, "status": "processed", "status_details": None,
            "expires_at": None,
            "carlegid": {key: record.get(key) for key in ("sha256", "examples", "stats") if key in record}}


def _save(source, target: Path, limit: int) -> tuple[int, str]:
    """Copies the spooled upload to `target` in chunks: (bytes, sha256); ValueError past the limit (nothing kept)."""
    digest, size = hashlib.sha256(), 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("wb") as out:
            while chunk := source.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise ValueError(f"the file is larger than {limit // (1024 * 1024)} MB")
                digest.update(chunk)
                out.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)                     # the route's own partial copy, never a user's file
        raise
    return size, digest.hexdigest()


def store_upload(base: Path, user_id: str | None, filename: str, source) -> tuple[dict | None, list[str]]:
    """(the new file's record, []) or (None, the problems): saved, checked, kept only when every line is valid."""
    from engine.api.compat.fine_tuning_data import check_lines

    file_id = store.new_id(store.FILE_PREFIX)
    target = store.blob_path(base, file_id)
    size, sha = _save(source, target, MAX_FILE_BYTES)
    examples, errors, stats = check_lines(target)
    if errors or not examples:
        target.unlink(missing_ok=True)
        return None, errors or ["the file holds no training example"]
    return store.add_file(base, {"id": file_id, "user": user_id or "", "filename": filename[:255], "bytes": size,
                                 "sha256": sha, "purpose": PURPOSE, "created_at": int(time.time()),
                                 "examples": examples, "stats": stats}), []


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@router.post("/files")
async def upload_file(request: Request, services: SettingsView = Depends(get_services)):
    access = owner_access(request, services, write=True, form=True)
    try:
        form = await request.form(max_files=1, max_fields=10)
    except Exception as exc:                                # not multipart, or a malformed body
        raise HTTPException(status_code=400, detail="Send the file as multipart/form-data with file and purpose") from exc
    try:
        purpose, upload = str(form.get("purpose") or ""), form.get("file")
        if purpose != PURPOSE:
            return invalid(f"purpose must be {PURPOSE!r}: this CarlEgid keeps fine-tuning files only", "purpose")
        if upload is None or isinstance(upload, str):
            return invalid("file is required", "file")
        if upload.size is not None and upload.size > MAX_FILE_BYTES:
            return error(f"the file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB", 413, param="file")
        try:
            record, problems = await asyncio.to_thread(store_upload, store.root(services.settings), access.user_id,
                                                       upload.filename or "training.jsonl", upload.file)
        except ValueError as exc:
            return error(str(exc), 413, param="file")
    finally:
        await form.close()
    if record is None:
        return invalid("The file is not valid fine-tuning data (one JSON object per line: {\"messages\": [...]}): "
                       + "; ".join(problems), "file", "invalid_file_format")
    return file_object(record)


@router.get("/files")
async def list_files(request: Request, purpose: str = "", limit: int = MAX_LIST, order: str = "desc",
                     after: str | None = None, services: SettingsView = Depends(get_services)):
    access = owner_access(request, services, write=False)
    if order not in ("asc", "desc"):
        return invalid("order must be asc or desc", "order")
    items = await asyncio.to_thread(store.files_of, store.root(services.settings), access.user_id, purpose)
    chosen, more = page(items if order == "desc" else items[::-1], after, limit, MAX_LIST)
    return listing([file_object(item) for item in chosen], more)


@router.get("/files/{file_id}")
async def get_file(file_id: str, request: Request, services: SettingsView = Depends(get_services)):
    access = owner_access(request, services, write=False)
    record = await asyncio.to_thread(store.get_file, store.root(services.settings), access.user_id, file_id)
    return file_object(record) if record else not_found("file", file_id)


@router.get("/files/{file_id}/content")
async def file_content(file_id: str, request: Request, services: SettingsView = Depends(get_services)):
    access = owner_access(request, services, write=False)
    base = store.root(services.settings)
    record = await asyncio.to_thread(store.get_file, base, access.user_id, file_id)
    path = store.blob_of(base, record) if record else None
    if path is None or not path.is_file():
        return not_found("file", file_id)
    kind = "text/csv" if path.suffix == ".csv" else "application/jsonl"
    return FileResponse(path, media_type=kind, filename=record.get("filename") or path.name)


@router.delete("/files/{file_id}")
async def delete_file(file_id: str, request: Request, services: SettingsView = Depends(get_services)):
    access = owner_access(request, services, write=True)
    base = store.root(services.settings)
    record = await asyncio.to_thread(store.get_file, base, access.user_id, file_id)
    if record is None:
        return not_found("file", file_id)
    await asyncio.to_thread(_to_trash, services, base, record)
    return {"id": file_id, "object": "file", "deleted": True}


def _to_trash(services: SettingsView, base: Path, record: dict) -> None:
    """The bytes to CarlEgid's Trash (recoverable); when the Trash cannot keep them they stay where they are."""
    from engine.storage.trash import Trash

    path = store.blob_of(base, record)
    if path.is_file():
        Trash.for_services(services).keep(path, reason=f"/v1/files {record['id']} ({record.get('filename')}) deleted",
                                          source="v1_files")
    store.mark_file_deleted(base, record["id"])


def copy_blob(base: Path, record: dict, target: Path) -> Path:
    """A job's own copy of a file (a hard link when the disk allows it: no space used twice)."""
    source = store.blob_of(base, record)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.hardlink_to(source)
    except OSError:
        shutil.copyfile(source, target)
    return target
