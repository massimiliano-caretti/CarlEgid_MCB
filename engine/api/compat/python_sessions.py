"""
Python sessions of the /v1 API (A63-10), opt-in: integrations.openai_api.python_sessions (off = every route answers
404 and nothing else changes). The sessions themselves, their limits and their files: python_session_store.py; the
code_interpreter tool of /v1/responses that runs code in them: responses_python.py.

  POST   /v1/python_sessions                             a new session of the caller's account (429 past the quota)
  GET    /v1/python_sessions/{session_id}                the session and its files (uploads and what the code wrote)
  DELETE /v1/python_sessions/{session_id}                its kernel closed and its folder removed now
  POST   /v1/python_sessions/{session_id}/files          multipart {file}: into the session's working folder
  GET    /v1/python_sessions/{session_id}/files/{file_id}  the file's bytes, always as a download

Every call checks the /v1 key rules (check_api_key) and refuses a key bound to a project or a collection (agent only);
another account's session, another key's (for a scoped key), an expired one and a file of another session all answer
404, never 403. Each call first releases the expired sessions of every account.
"""

from __future__ import annotations

import asyncio
import mimetypes
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from engine.api.compat import python_session_store as sessions
from engine.api.compat.common import check_api_key, check_raw_model_access
from engine.api.compat.responses_state import request_caller
from engine.api.compat.responses_store import Caller
from engine.api.compat.v1_shapes import error
from engine.api.dependencies import get_services
from engine.core.service_views import CompatApi

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

# Never shown by a browser as a page of the engine's origin: always a download, never sniffed, sandboxed if opened
DOWNLOAD_HEADERS = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                    "Cache-Control": "no-store"}
ACTIVE_TYPES = ("text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/xml",
                "text/javascript", "application/javascript")


async def _caller(request: Request, services: CompatApi, form: bool = False) -> Caller:
    """The caller after the /v1 key rules; 404 when the switch is off (the routes do not exist)."""
    if not sessions.sessions_on(services):
        raise HTTPException(status_code=404, detail="Not Found")
    check_api_key(request, services, allow_form=form)
    check_raw_model_access(request)
    await sessions.sweep(services)
    return request_caller(request)


def _missing(session_id: str):
    return error(f"No such Python session: {session_id}", 404, param="session_id", code="python_session_not_found")


def _failed(exc: sessions.SessionError):
    return error(exc.message, exc.status, param=exc.param, code=exc.code)


@router.post("/python_sessions")
async def create_session(request: Request, services: CompatApi = Depends(get_services)):
    caller = await _caller(request, services)
    settings = sessions.session_settings(services)
    try:
        record = sessions.store_for(services).create(caller, settings)
    except sessions.SessionError as exc:
        return _failed(exc)
    return sessions.session_object(record, settings)


@router.get("/python_sessions/{session_id}")
async def get_session(session_id: str, request: Request, services: CompatApi = Depends(get_services)):
    caller = await _caller(request, services)
    store, settings = sessions.store_for(services), sessions.session_settings(services)
    record = store.get(caller, session_id, settings)
    if record is None:
        return _missing(session_id)
    async with sessions.session_lock(record["id"]):
        await asyncio.to_thread(sessions.refresh_index, store, record)
    return sessions.session_object(record, settings)


@router.delete("/python_sessions/{session_id}")
async def delete_session(session_id: str, request: Request, services: CompatApi = Depends(get_services)):
    caller = await _caller(request, services)
    store = sessions.store_for(services)
    record = store.get(caller, session_id, sessions.session_settings(services))
    if record is None:
        return _missing(session_id)
    await sessions.release(services, store, record)
    return {"id": session_id, "object": "python_session.deleted", "deleted": True}


@router.post("/python_sessions/{session_id}/files")
async def upload_file(session_id: str, request: Request, file: UploadFile = File(...),
                      services: CompatApi = Depends(get_services)):
    caller = await _caller(request, services, form=True)
    store, settings = sessions.store_for(services), sessions.session_settings(services)
    record = store.get(caller, session_id, settings)
    if record is None:
        return _missing(session_id)
    limit = settings.upload_mb * 1024 * 1024
    if file.size is not None and file.size > limit:
        return error(f"the file is larger than {settings.upload_mb} MB", 413, param="file")
    async with sessions.session_lock(record["id"]):
        try:
            entry = await asyncio.to_thread(sessions.save_upload, store, record, file.filename or "", file.file, limit)
        except ValueError as exc:
            return error(str(exc), 413, param="file")
        except sessions.SessionError as exc:
            return _failed(exc)
        store.touch(record)
    return sessions.file_object(record, entry)


@router.get("/python_sessions/{session_id}/files/{file_id}")
async def download_file(session_id: str, file_id: str, request: Request, services: CompatApi = Depends(get_services)):
    caller = await _caller(request, services)
    store = sessions.store_for(services)
    record = store.get(caller, session_id, sessions.session_settings(services))
    if record is None:
        return _missing(session_id)
    try:
        handle, entry = await asyncio.to_thread(sessions.open_result, store, record, file_id)
    except OSError:
        return error(f"No such file in this session: {file_id}", 404, param="file_id", code="file_not_found")
    name = entry["path"].rsplit("/", 1)[-1]
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if kind in ACTIVE_TYPES:
        kind = "application/octet-stream"

    def chunks():
        with handle:
            while chunk := handle.read(sessions.CHUNK):
                yield chunk

    headers = {**DOWNLOAD_HEADERS, "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}
    return StreamingResponse(chunks(), media_type=kind, headers=headers)
