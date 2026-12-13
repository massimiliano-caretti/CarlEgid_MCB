"""
The canvas_document tool with the old canvas off (interface.canvas_documents false, the default; docs/ARTIFACTS.md §9):
the same four actions on a DOCUMENT ARTIFACT of the chat, so a model (or a saved habit) that still calls the canvas
tool writes in the one document editor:

  create    a new document artifact of this chat (index.md), its card in the chat
  read      its current Markdown (document_id: the artifact's id, or a canvas document's id copied into it)
  edit      one unique passage replaced (the same tolerant match as before), a new version
  rewrite   the whole text (and the title), a new version

A canvas document id is first copied into its artifact (canvas_migration.copied_into), so an id of a chat of before
works.
The artifact must be the turn user's own and of this chat; anything else answers the chat's documents.
"""

from __future__ import annotations

import asyncio

from engine.assistant.artifacts import canvas_migration
from engine.assistant.artifacts.service import ArtifactService, Viewer
from engine.assistant.artifacts.store import ArtifactError
from engine.core.service_views import ConversationStorage
from engine.tools.artifacts.common import card, service_of, summary, viewer_of
from engine.tools.files.edit import EditError, Replacement, apply_replacement, unified_diff
from engine.tools.framework.base import ToolContext, ToolResult

MAX_READ_CHARS = 12000
ENTRY = canvas_migration.ENTRY


def _documents(service: ArtifactService, viewer: Viewer, conversation_id: str | None) -> str:
    found = service.list(viewer, "mine", "document", conversation_id=conversation_id) if conversation_id else []
    return ", ".join(f"{item['id']} (\"{item['title']}\")" for item in found[:10]) or "none"


def _target(services: ConversationStorage, service: ArtifactService, viewer: Viewer, given: str,
            conversation_id: str | None) -> dict | None:
    """The chat's document artifact named by `given` (its id, or the canvas document copied into it), or None."""
    artifact_id = canvas_migration.copied_into(services, given) or given
    try:
        record = service.get(artifact_id, viewer)
    except ArtifactError:
        return None
    same_chat = (record.get("conversation_id") or None) == (conversation_id or None)
    if record.get("kind") != canvas_migration.KIND or not same_chat:
        return None
    return record


def _text(service: ArtifactService, viewer: Viewer, record: dict) -> str:
    found = service.read(record["id"], viewer, path=ENTRY, limit=16 * 1024 * 1024)
    content = found.get("content")
    return content if isinstance(content, str) else ""


def _run(arguments: dict, context: ToolContext) -> ToolResult:
    services: ConversationStorage = context.services
    service, viewer = service_of(context), viewer_of(context)
    action = arguments.get("action")
    if action == "create":
        content = str(arguments.get("content") or "")
        if not content.strip():
            return ToolResult.failure("content is empty")
        record = service.create(viewer, str(arguments.get("title") or "Document"),
                                [{"path": ENTRY, "content": content}], canvas_migration.KIND,
                                conversation_id=context.conversation_id, author="assistant")
        return ToolResult(f"Document artifact created: {summary(record)} (document_id: {record['id']}). The user reads "
                          "and edits it in the panel beside the chat; do not paste the full text in the chat.",
                          cards=[card(record)])
    if action not in ("read", "edit", "rewrite"):
        return ToolResult.failure("unknown action: use create, read, edit or rewrite")
    record = _target(services, service, viewer, str(arguments.get("document_id") or ""), context.conversation_id)
    if record is None:
        return ToolResult.failure("document not found in this chat. Open documents: "
                                  f"{_documents(service, viewer, context.conversation_id)}")
    text = _text(service, viewer, record)
    version = int(record["current_version"])
    if action == "read":
        clipped = text if len(text) <= MAX_READ_CHARS else (text[:MAX_READ_CHARS]
                                                            + f"\n... [{len(text) - MAX_READ_CHARS} more characters]")
        return ToolResult(f"\"{record['title']}\" (version {version}, {len(text)} characters):\n\n{clipped}")
    if action == "edit":
        try:
            updated = apply_replacement(text, Replacement(str(arguments.get("old_text") or ""),
                                                          str(arguments.get("new_text") or "")), tolerant=True)
        except EditError as exc:
            return ToolResult.failure(f"{exc} (read the document again: the user may have changed it)")
        saved = service.publish(record["id"], viewer, [{"path": ENTRY, "content": updated}], "assistant", "edit",
                                version)
        return ToolResult(f"Document updated (version {saved['current_version']}):\n"
                          f"{unified_diff(text, updated, record['title'])}", cards=[card(saved)])
    content = str(arguments.get("content") or "")
    if not content.strip():
        return ToolResult.failure("content is empty")
    title = arguments.get("title") if isinstance(arguments.get("title"), str) and arguments["title"].strip() else None
    saved = service.publish(record["id"], viewer, [{"path": ENTRY, "content": content}], "assistant", "rewrite",
                            version, title=title)
    return ToolResult(f"Document rewritten (version {saved['current_version']}, {len(content)} characters).",
                      cards=[card(saved)])


async def run(arguments: dict, context: ToolContext) -> ToolResult:
    """The tool's answer on the document artifacts (see the module doc); an artifact refusal is its failure."""
    try:
        return await asyncio.to_thread(_run, arguments, context)
    except ArtifactError as error:
        return ToolResult.failure(str(error.message))


__all__ = ["run"]
