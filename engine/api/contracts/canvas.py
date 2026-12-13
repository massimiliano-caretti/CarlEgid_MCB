"""Response contracts of the canvas documents (engine/api/routes/files/canvas.py; the export is a file)."""

from __future__ import annotations

from engine.api.contracts import Contract


class CanvasListItem(Contract):
    """A document of a chat (engine/storage/canvas_store.py list_for_conversation), most recently changed first."""

    id: str
    title: str
    updated_at: str
    version: int | None          # its newest version
    size: int | None             # characters of the newest version


class CanvasVersionInfo(Contract):
    number: int
    author: str                  # user | assistant
    note: str
    created_at: str
    size: int


class CanvasDocument(Contract):
    """A document with its current content and its versions, newest first (canvas_store.get)."""

    id: str
    conversation_id: str
    user_id: str | None
    title: str
    created_at: str
    updated_at: str
    content: str
    version: int
    versions: list[CanvasVersionInfo]
    artifact_id: str | None = None   # GET only, the old canvas off: the document artifact it was copied into


class CanvasVersion(Contract):
    number: int
    content: str
