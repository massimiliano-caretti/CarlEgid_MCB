"""
edit_document: changes the text of a Pages, Word, OpenDocument or older word-processing document and writes the result
as a NEW Word copy next to it (owner 2026-11-11, "aprire leggere e modificare i file pages"); the original is only
read. engine/formats/document_edit.py does the work (conversion, edits, checks; on a Mac with Pages, a .pages copy too).
Reading these files: read_file gives their text (engine/tools/files/document_read.py).

Keyword-only (engine/agents/tool_choice/tool_selector/keywords.py): offered when the request names a Pages file or an
edit of a .docx / .odt / .doc, so every other prompt stays as it was.
"""

from __future__ import annotations

import asyncio
import json

from engine.core.i18n import msg
from engine.tools.files.files import is_sensitive_path
from engine.tools.framework.base import PATH_SCOPE_WRITE, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

EDIT = {
    "type": "object",
    "properties": {
        "find": {"type": "string", "description": "Text in one paragraph"},
        "replace": {"type": "string", "description": "New text"},
        "delete": {"type": "boolean", "description": "Delete it"},
        "insert_after": {"type": "string", "description": "Text added after it"},
        "insert_before": {"type": "string", "description": "Text added before it"},
        "comment": {"type": "string", "description": "Comment on it"},
        "occurrence": {"type": ["integer", "string"], "default": 1, "description": "Match number, or \"all\""},
    },
    "required": ["find"],
}


class EditDocumentTool(Tool):
    name = "edit_document"
    group = "documents"
    path_scope = PATH_SCOPE_WRITE           # the source is only read; the new copy is written next to it
    description = (
        "Edits a Pages, Word, ODT or RTF document into a NEW Word copy next to it (name_edited.docx; on a Mac with "
        "Pages also .pages); the original never changes. Read it first with read_file.")
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The document"},
            "edits": {"type": "array", "items": EDIT, "description": "Changes, in order"},
            "tracked": {"type": "boolean", "default": False, "description": "As tracked changes"},
        },
        "required": ["path", "edits"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        return f"edit_document: a new edited copy of {arguments.get('path') or '?'}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import UnsafeDocument
        from engine.formats.document_edit import EDITABLE_SUFFIXES, edit_document, editable
        from engine.formats.legal_documents.docx_revisions import DocxError

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        path = resolve_target(raw, self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not editable(path):
            return ToolResult.failure(f"{path.name}: edit_document handles {', '.join(EDITABLE_SUFFIXES)}")
        edits = edits_list(arguments.get("edits"))
        if isinstance(edits, str):
            return ToolResult.failure(edits)
        await context.status(msg("Editing a copy of {name}", name=path.name))
        try:
            done = await asyncio.to_thread(edit_document, path, edits, bool(arguments.get("tracked")))
        except (DocxError, UnsafeDocument, OSError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        return ToolResult(report(path.name, done), ok=done.output is not None,          # short: a line per edit
                          files=[item for item in (done.output, done.pages_copy) if item])


def edits_list(value) -> list[dict] | str:
    """The edits as a list of objects, or why not (a JSON string and a single object are accepted)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            return f"edits is not valid JSON: {exc}"
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list) or not value:
        return "edits must be a non-empty list of {find, replace | delete | insert_after | insert_before, comment}"
    return value


def report(name: str, done) -> str:
    if done.output is None:
        lines = [f"No edit could be applied: nothing written ({name} unchanged)."]
    else:
        lines = [f"Edited copy written: {done.output} (the original {name} is unchanged)."]
        if done.pages_copy:
            lines.append(f"Also saved as Pages: {done.pages_copy}")
        lines.append(("Verified" if done.verified else "VERIFICATION FAILED") + ": " + "; ".join(done.checks))
    lines += [f"Applied: {line}" for line in done.applied]
    lines += [f"Not applied: {line}" for line in done.skipped]
    lines += [f"Note: {line}" for line in done.notes]
    return "\n".join(lines)


__all__ = ["EditDocumentTool"]
