"""
Tool for canvas documents (see storage/canvas_store.py): texts written and refined
together with the user in the panel beside the chat, with version history. With the old canvas
off (interface.canvas_documents false, the default) the same actions write a document artifact
(canvas_artifact.py; docs/ARTIFACTS.md §9).
"""

from __future__ import annotations

from engine.assistant.artifacts import canvas_migration
from engine.core.ids import new_id
from engine.storage.canvas_store import AUTHOR_ASSISTANT
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.tools.files import canvas_artifact
from engine.tools.files.edit import EditError, Replacement, apply_replacement, unified_diff
from engine.core.service_views import ConversationStorage

MAX_READ_CHARS = 12000
ACTIONS = ("create", "read", "edit", "rewrite")


PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "document_id": {"type": "string", "description": "The document to read or change (read, edit, rewrite)"},
    "title": {"type": "string", "description": "create: the title ('Document' when omitted); rewrite: an optional "
                                               "new title"},
    "content": {"type": "string", "description": "The full Markdown text (create, rewrite)"},
    "old_text": {"type": "string", "description": "edit: the passage to replace, copied from the current text"},
    "new_text": {"type": "string", "description": "edit: the replacement (empty = delete the passage)"},
}


def _args(names: tuple[str, ...], required: tuple[str, ...]) -> dict:
    """One operation's arguments (its catalogue entry): those properties of the tool's schema, the required ones."""
    return {"type": "object", "properties": {name: PROPERTIES[name] for name in names}, "required": list(required)}


def canvas_preview(document: dict) -> dict:
    """Preview descriptor that makes the interface open (or refresh) the document in the side panel."""
    return {"id": new_id(), "kind": "preview", "preview_kind": "document", "document_id": document["id"],
            "name": document["title"], "title": document["title"]}


class CanvasDocumentTool(Tool):
    name = "canvas_document"
    group = "documents"
    description = (
        "Writes a DOCUMENT in the canvas beside the chat, where the user edits it and keeps versions: for texts to "
        "refine together (letters, articles, essays, plans, stories). 'create' returns its document_id; 'read' the "
        "current text (read before editing: the user may have changed it); 'edit' one unique passage; 'rewrite' the "
        "whole text. Laid-out files (docx, pdf): create_document."
    )
    # short descriptions; the catalogue keeps the detailed ones (find_tools 'canvas_document <action>')
    input_schema = {"type": "object", "required": ["action"], "properties": brief_properties(PROPERTIES, {
        "action": "Action", "document_id": "Document", "title": "Title", "content": "Full Markdown",
        "old_text": "edit: passage", "new_text": "edit: replacement"})}
    operation_key = "action"
    operations = {
        "create": OperationSpec("Open a new document in the canvas", _args(("content", "title"), ("content",))),
        "read": OperationSpec("The current text of a document of this chat", _args(("document_id",), ("document_id",))),
        "edit": OperationSpec("Replace one unique passage", _args(("document_id", "old_text", "new_text"),
                                                                 ("document_id", "old_text"))),
        "rewrite": OperationSpec("Replace the whole text (optionally the title)",
                                 _args(("document_id", "content", "title"), ("document_id", "content"))),
    }
    # Every change is stored as a new version the user can go back to (storage/canvas_store.py)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ConversationStorage = context.services
        if not canvas_migration.canvas_on(services.settings):   # the old canvas off: the document artifact instead
            return await canvas_artifact.run(arguments, context)
        store = services.canvas
        action = arguments.get("action")
        if action == "create":
            content = str(arguments.get("content") or "")
            if not content.strip():
                return ToolResult.failure("content is empty")
            document = store.create(context.conversation_id, context.user_id, str(arguments.get("title") or "Document"), content)
            return ToolResult(f"Document opened in the canvas: \"{document['title']}\" (document_id: {document['id']}). "
                              "The user can read and edit it there; do not paste the full text in the chat.",
                              preview=canvas_preview(document))

        document = store.get(str(arguments.get("document_id") or ""))
        if not document or document["conversation_id"] != context.conversation_id:
            open_documents = ", ".join(f"{d['id']} (\"{d['title']}\")" for d in store.list_for_conversation(context.conversation_id))
            return ToolResult.failure(f"document not found in this chat. Open documents: {open_documents or 'none'}")
        if action == "read":
            text = document["content"]
            clipped = text if len(text) <= MAX_READ_CHARS else text[:MAX_READ_CHARS] + f"\n... [{len(text) - MAX_READ_CHARS} more characters]"
            return ToolResult(f"\"{document['title']}\" (version {document['version']}, {len(text)} characters):\n\n{clipped}")
        if action == "edit":
            try:
                updated = apply_replacement(document["content"], Replacement(str(arguments.get("old_text") or ""),
                                                                             str(arguments.get("new_text") or "")),
                                            tolerant=True)          # a prose document: line-edge spaces tolerated
            except EditError as exc:
                return ToolResult.failure(f"{exc} (read the document again: the user may have changed it)")
            saved = store.save(document["id"], updated, AUTHOR_ASSISTANT, "edit")
            return ToolResult(f"Document updated (version {saved['version']}):\n{unified_diff(document['content'], updated, document['title'])}",
                              preview=canvas_preview(saved))
        if action == "rewrite":
            content = str(arguments.get("content") or "")
            if not content.strip():
                return ToolResult.failure("content is empty")
            saved = store.save(document["id"], content, AUTHOR_ASSISTANT, "rewrite", title=arguments.get("title"))
            return ToolResult(f"Document rewritten (version {saved['version']}, {len(content)} characters).", preview=canvas_preview(saved))
        return ToolResult.failure("unknown action: use create, read, edit or rewrite")

