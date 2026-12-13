"""
Canvas document routes: read, save edits made by the user, version history,
rewrite of a selected passage, export to a file.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from engine.assistant.artifacts import canvas_migration
from engine.assistant.canvas_editor import EXPORT_FORMATS, CanvasEditError, export_document, transform_selection
from engine.api.contracts import typed
from engine.api.contracts.canvas import CanvasDocument, CanvasListItem, CanvasVersion
from engine.api.dependencies import current_user_id, get_services, owned_conversation
from engine.core.i18n import msg
from engine.storage.canvas_store import AUTHOR_ASSISTANT, AUTHOR_USER
from engine.core.service_views import ChatModels, ConversationStorage, ToolTurn

router = APIRouter(prefix="/api/canvas", tags=["canvas"])


class SaveBody(BaseModel):
    content: str
    title: str | None = None


class TransformBody(BaseModel):
    start: int = 0
    end: int = 0
    instruction: str
    content: str | None = None        # text currently in the editor (saved first when it has unsaved changes)


def owned_document(services: ConversationStorage, document_id: str, user_id: str | None) -> dict:
    document = services.canvas.get(document_id)
    if not document:
        raise HTTPException(status_code=404, detail=msg("Document not found"))
    owned_conversation(services, document["conversation_id"], user_id)
    return document


def saved(document: dict | None) -> dict:
    """A save's result; None = the document was deleted meanwhile: 404 (never a typed 500)."""
    if document is None:
        raise HTTPException(status_code=404, detail=msg("Document not found"))
    return document


@router.get("/conversation/{conversation_id}", **typed(list[CanvasListItem]))
async def list_documents(conversation_id: str, user_id: str | None = Depends(current_user_id),
                         services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    return services.canvas.list_for_conversation(conversation_id)


@router.get("/{document_id}", **typed(CanvasDocument))
async def get_document(document_id: str, user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    """The document; with the old canvas off also the document artifact it was copied into (the interface opens that:
    docs/ARTIFACTS.md §9)."""
    document = owned_document(services, document_id, user_id)
    return {**document, "artifact_id": await asyncio.to_thread(canvas_migration.copied_into, services, document_id)}


@router.put("/{document_id}", **typed(CanvasDocument))
async def save_document(document_id: str, body: SaveBody, user_id: str | None = Depends(current_user_id),
                        services: ConversationStorage = Depends(get_services)):
    owned_document(services, document_id, user_id)
    return saved(services.canvas.save(document_id, body.content, AUTHOR_USER, title=body.title))


@router.get("/{document_id}/versions/{number}", **typed(CanvasVersion))
async def get_version(document_id: str, number: int, user_id: str | None = Depends(current_user_id),
                      services: ConversationStorage = Depends(get_services)):
    owned_document(services, document_id, user_id)
    content = services.canvas.version_content(document_id, number)
    if content is None:
        raise HTTPException(status_code=404, detail=msg("Version not found"))
    return {"number": number, "content": content}


@router.post("/{document_id}/versions/{number}/restore", **typed(CanvasDocument))
async def restore_version(document_id: str, number: int, user_id: str | None = Depends(current_user_id),
                          services: ConversationStorage = Depends(get_services)):
    owned_document(services, document_id, user_id)
    restored = services.canvas.restore(document_id, number)
    if restored is None:
        raise HTTPException(status_code=404, detail=msg("Version not found"))
    return restored


@router.post("/{document_id}/transform", **typed(CanvasDocument))
async def transform(document_id: str, body: TransformBody, user_id: str | None = Depends(current_user_id),
                    services: ChatModels = Depends(get_services)):
    """Rewrites the selected passage (or the whole text) following the instruction; the result is a new version."""
    document = owned_document(services, document_id, user_id)
    if not body.instruction.strip():
        raise HTTPException(status_code=400, detail=msg("Write what to change"))
    if body.content is not None and body.content != document["content"]:
        document = saved(services.canvas.save(document_id, body.content, AUTHOR_USER))
    try:
        updated = await transform_selection(services, document, body.start, body.end, body.instruction)
    except CanvasEditError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return saved(services.canvas.save(document_id, updated, AUTHOR_ASSISTANT, body.instruction.strip()))


@router.get("/{document_id}/export")
async def export(document_id: str, format: str = "docx", user_id: str | None = Depends(current_user_id),
                 services: ToolTurn = Depends(get_services)):
    document = owned_document(services, document_id, user_id)
    if format not in EXPORT_FORMATS:
        raise HTTPException(status_code=400, detail=msg("Unsupported format"))
    try:
        path = await export_document(services, document, format)
    except CanvasEditError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return FileResponse(path, filename=path.name)
