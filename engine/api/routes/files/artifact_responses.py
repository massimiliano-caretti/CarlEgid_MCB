"""
Routes of a form's responses (engine/assistant/artifacts/runtime/form_responses.py), what the page's
window.carlegid.form calls through the interface's bridge (interface/js/components/artifact_bridge.js). They start
from the runtime's check (artifact_runtime.runtime_artifact: the viewer may open the AppliCE, else 404); the AppliCE
must be a form that collects responses.

  POST   .../runtime/form/responses              a response: multipart, "answers" (JSON) and "file.<field id>"
                                                 files; anyone who may open the form
  GET    .../runtime/form/responses              a page of the responses: the owner and the editors only
  DELETE .../runtime/form/responses/{id}         one response and its files: the owner and the editors only
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request

from engine.api.contracts import typed
from engine.api.contracts.artifact_runtime import FormResponseDeleted, FormResponses, FormSubmitted
from engine.api.dependencies import get_services, read_upload
from engine.api.routes.files.artifact_runtime import answering, runtime_artifact
from engine.assistant.artifacts.runtime import form_responses
from engine.assistant.artifacts.runtime.access import Opened
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/artifacts/{artifact_id}/runtime/form", tags=["artifacts"])

MAX_ANSWERS_CHARS = 400_000
MAX_FIELDS = 60                    # = kinds/form_text.MAX_FIELDS (the kinds load only when a form is used)
MAX_FILE_MB = 10                   # = kinds/form_text.MAX_FILE_MB


@router.post("/responses", **typed(FormSubmitted))
async def submit(request: Request, opened: Opened = Depends(runtime_artifact),
                 services: ConversationStorage = Depends(get_services)):
    size = request.headers.get("content-length")
    if size and size.isdigit() and int(size) > form_responses.MAX_UPLOAD_BYTES + MAX_ANSWERS_CHARS * 4:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    sent = await request.form(max_files=MAX_FIELDS, max_fields=4, max_part_size=MAX_ANSWERS_CHARS * 4)
    try:
        written = sent.get("answers")
        answers = json.loads(written) if isinstance(written, str) and len(written) <= MAX_ANSWERS_CHARS else None
    except ValueError:
        answers = None
    files: dict[str, tuple[str, bytes]] = {}
    for key, value in sent.multi_items():
        if key.startswith("file.") and not isinstance(value, str):
            files[key[5:]] = (value.filename or "file", await read_upload(value, MAX_FILE_MB * 1024 * 1024))
    await sent.close()
    with answering():
        return form_responses.submit(services, opened, answers, files)


@router.get("/responses", **typed(FormResponses))
async def responses(after: str | None = None, limit: int | None = None, opened: Opened = Depends(runtime_artifact),
                    services: ConversationStorage = Depends(get_services)):
    with answering():
        return form_responses.listing(services, opened, after, limit)


@router.delete("/responses/{response_id}", **typed(FormResponseDeleted))
async def delete(response_id: str, opened: Opened = Depends(runtime_artifact),
                 services: ConversationStorage = Depends(get_services)):
    with answering():
        return {"id": response_id, "deleted": form_responses.delete(services, opened, response_id)}
