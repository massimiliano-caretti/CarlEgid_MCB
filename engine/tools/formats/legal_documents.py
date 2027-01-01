"""
Legal document checks (engine/formats/legal_documents): word_revisions and pdf_redaction_check.

word_revisions   describe a .docx's tracked changes and comments (marked text, accept-all / reject-all views),
                 compare two versions word by word (a redline, also as a .docx with tracked changes), or write a copy
                 with tracked changes from a list of edits (validated by reopening it).
pdf_redaction_check
                 check a PDF for text left under black boxes or redaction-looking annotations, unapplied Redact
                 annotations, hidden layers / text, metadata, incremental-update history, attachments and JavaScript;
                 or write a cleaned NEW copy (true redaction, metadata and attachments removed) verified by
                 re-extracting its text.

Both only READ the given files: every result goes into the chat's outputs folder under a new name, the originals are
never written. The files are marked as confidential legal data (engine/security/privacy/sensitive.mark_sensitive). Every result
says it is a technical check, not legal advice. The tools are NOT core tools: engine/agents/tool_choice/tool_selector/ offers
them only when the request names tracked changes / redlines / redaction / PDF metadata (several languages).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.files.files import is_sensitive_path
from engine.core.service_views import SettingsView


def _mark_legal(context: ToolContext, path: Path) -> None:
    from engine.security.privacy.sensitive import mark_sensitive

    mark_sensitive(context, "legal", path.name)


def _with_notice(text: str) -> str:
    from engine.formats.legal_documents import NOT_LEGAL_ADVICE

    return f"{text}\n\n{NOT_LEGAL_ADVICE}"


def _flat(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ("path",)) -> dict:
    """The flat argument schema of one action."""
    return {"type": "object", "properties": {name: properties[name] for name in names}, "required": list(required)}


_EDIT_PROPERTIES = {
    "find": {"type": "string", "description": "Text inside one paragraph: what to change, or the anchor"},
    "replace": {"type": "string", "description": "The new text (\"\" = delete)"},
    "delete": {"type": "boolean", "description": "Delete the found text"},
    "insert_after": {"type": "string", "description": "Text inserted after the found text"},
    "insert_before": {"type": "string", "description": "Text inserted before the found text"},
    "comment": {"type": "string", "description": "A comment on the found text (alone: only the comment)"},
    "occurrence": {"type": ["integer", "string"], "default": 1,
                   "description": "Which match, from 1 (0 or less = 1), or \"all\""},
}
_EDIT = {"type": "object", "properties": _EDIT_PROPERTIES,
         "description": "One edit: find + one of replace / delete / insert_after / insert_before, and / or a comment"}
# the full argument schemas: the catalogue (find_tools) shows them and validation merges them in (operation_schema)
WORD_PROPERTIES = {
    "action": {"type": "string", "enum": ["describe", "compare", "apply_edits"], "default": "describe",
               "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "The .docx (compare: the old version, .docx or text file)"},
    "view": {"type": "string", "default": "marked",
             "description": "describe: marked (revisions marked), accept (all accepted) or reject (all rejected); "
                            "another value = marked"},
    "other_path": {"type": "string", "description": "compare: the new version (.docx or text file); or other_text"},
    "other_text": {"type": "string", "description": "compare: the new version as text; or other_path"},
    "edits": {"type": ["array", "object"], "items": _EDIT, "properties": _EDIT_PROPERTIES,
              "description": "apply_edits: the edits, applied in order (one edit object is accepted too)"},
    "author": {"type": "string", "description": "Author of the new tracked changes (omitted: CarlEgid for "
                                               "apply_edits, CarlEgid comparison for compare)"},
    "filename": {"type": "string", "description": "Output file name without extension (omitted: <name>_redline "
                                                 "or <name>_tracked)"},
}
WORD_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **brief_properties(WORD_PROPERTIES, {
            "action": "Action", "path": "The .docx (compare: old version)", "view": "describe: marked|accept|reject",
            "other_path": "compare: new version file", "other_text": "compare: new version text",
            "author": "Author of the changes", "filename": "Output name"}),
        "edits": {"type": "array", "description": "apply_edits: in order", "items": {
            "type": "object", "description": "find + replace | delete | insert_after | insert_before, comment",
            "properties": {"find": {"type": "string", "description": "Text to find"},
                           "occurrence": {"type": ["integer", "string"], "default": 1,
                                          "description": "n or \"all\""}}}},
    },
    "required": ["path"],
}
WORD_OPERATIONS = {
    "describe": OperationSpec("Tracked changes and comments, with a text view", _flat(WORD_PROPERTIES,
                                                                                     ("path", "view"))),
    "compare": OperationSpec("Word-level redline of two versions, also as a .docx with tracked changes",
                             _flat(WORD_PROPERTIES, ("path", "other_path", "other_text", "author", "filename"))),
    "apply_edits": OperationSpec("A copy of the .docx with the edits as tracked changes",
                                 _flat(WORD_PROPERTIES, ("path", "edits", "author", "filename"), ("path", "edits"))),
}

_FLAGS = {"apply_redact_annotations": ("apply the unapplied Redact annotations", True),
          "cover_detected": ("redact the text under dark boxes", True),
          "remove_hidden": ("remove hidden-layer / off-page / tiny text", True),
          "remove_white_text": ("remove white text too", False),
          "strip_metadata": ("strip the metadata", True),
          "remove_attachments": ("remove the embedded files", True),
          "remove_javascript": ("remove the JavaScript", True)}
_BOX_PROPERTIES = {"page": {"type": "integer", "description": "Page number from 1"},
                   "rect": {"type": "array", "items": {"type": "number"},
                            "description": "[x0, y0, x1, y1] in PDF points from the bottom-left corner"}}
PDF_PROPERTIES = {
    "action": {"type": "string", "enum": ["check", "clean"], "default": "check",
               "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "The PDF file"},
    "terms": {"type": "array", "items": {"type": "string"},
              "description": "clean: texts to redact everywhere (any case, also across text runs)"},
    "boxes": {"type": ["array", "object"], "items": {"type": "object", "properties": _BOX_PROPERTIES},
              "properties": _BOX_PROPERTIES,
              "description": "clean: areas to redact (one box object is accepted too; an invalid one is ignored "
                             "with a warning)"},
    # run() reads "false" / "no" / "0" / "off" (any case) as false, "" as the default
    **{name: {"type": ["boolean", "string"], "default": default, "description": f"clean: {text}"}
       for name, (text, default) in _FLAGS.items()},
    "filename": {"type": "string", "description": "clean: output file name without extension (omitted: "
                                                 "<name>_cleaned)"},
}
PDF_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **brief_properties(PDF_PROPERTIES, {"action": "Action", "terms": "clean: texts to redact",
                                            "filename": "clean: output name"}),
        "boxes": {"type": "array", "description": "clean: areas to redact",
                  "items": {"type": "object", "properties": {
                      "page": {"type": "integer", "description": "From 1"},
                      "rect": {**_BOX_PROPERTIES["rect"], "description": "x0, y0, x1, y1 (points)"}}}},
        **{name: {"type": "boolean", "default": default, "description": "clean"} for name, (_, default) in _FLAGS.items()},
    },
    "required": ["path"],
}
PDF_OPERATIONS = {
    "check": OperationSpec("What a PDF still holds: hidden or covered text, metadata, history, attachments, scripts",
                           _flat(PDF_PROPERTIES, ("path",))),
    "clean": OperationSpec("A cleaned, verified copy with true redaction",
                           _flat(PDF_PROPERTIES, tuple(name for name in PDF_PROPERTIES if name != "action"))),
}
# Results are new files in the outputs folder (the originals are only read); nothing leaves the computer
ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


class WordRevisionsTool(Tool):
    name = "word_revisions"
    group = "documents"
    path_scope = PATH_SCOPE_READ            # the files are only read: results go into the chat's outputs folder
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "other_path")
    description = (
        "Word .docx tracked changes and comments, locally (technical check, not legal advice). action: describe "
        "(insertions, deletions, moves, formatting changes with author and date; comments with replies; the text "
        "marked, all accepted or all rejected), compare (word-level redline from path, the old version, to "
        "other_path or other_text, also as a .docx with tracked changes), apply_edits (a COPY of path with the edits "
        "as tracked changes and comments; edits not placed are listed). Copies are verified on reopening. Arguments: "
        "find_tools 'word_revisions <action>'. Results go to the outputs folder; originals are never written."
    )
    input_schema = WORD_INPUT_SCHEMA
    operations, operation_key = WORD_OPERATIONS, "action"
    annotations = ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return (is_sensitive_path(arguments.get("path"), context)
                or is_sensitive_path(arguments.get("other_path"), context))

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action") or "describe"
        other = arguments.get("other_path") or ("text" if arguments.get("other_text") else "")
        return f"word_revisions {action}: {arguments.get('path') or '?'}" + (f" vs {other}" if other else "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import UnsafeDocument
        from engine.formats.legal_documents.docx_revisions import DocxError

        action = str(arguments.get("action") or "describe")
        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        path = resolve_target(raw, self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        _mark_legal(context, path)
        try:
            if action == "describe":
                return await self._describe(path, arguments, context)
            if action == "compare":
                return await self._compare(path, arguments, context)
            if action == "apply_edits":
                return await self._apply(path, arguments, context)
        except (DocxError, UnsafeDocument, OSError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        return ToolResult.failure(f"unknown action {action!r}: describe, compare or apply_edits")

    async def _describe(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.legal_documents import is_docx
        from engine.formats.legal_documents.docx_revisions import DocxReport

        if not is_docx(path):
            return ToolResult.failure(f"{path.name} is not a Word .docx file")
        await context.status(msg("Reading the tracked changes of {name}", name=path.name))
        view = str(arguments.get("view") or "marked")
        if view not in ("marked", "accept", "reject"):
            view = "marked"
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        report = await asyncio.to_thread(DocxReport.read, path)
        return ToolResult(truncate(_with_notice(report.describe(view, max_chars=max(2000, limit // 2))), limit))

    async def _compare(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.legal_documents import unique_output
        from engine.formats.legal_documents.docx_revisions import redline, verify_redline, version_paragraphs, write_redline_docx

        other_raw = str(arguments.get("other_path") or "").strip()
        other_text = arguments.get("other_text")
        if bool(other_raw) == (other_text is not None and str(other_text) != ""):
            return ToolResult.failure("give the new version as other_path (a file) or other_text, exactly one")
        other = None
        if other_raw:
            other = resolve_target(other_raw, self.path_base(context))
            if not other.is_file():
                return ToolResult.failure(f"file not found: {other}")
            _mark_legal(context, other)
        await context.status(msg("Comparing {old} with {new}", old=path.name, new=other.name if other else "the text"))
        old, old_note = await asyncio.to_thread(version_paragraphs, path)
        new, new_note = await asyncio.to_thread(version_paragraphs, other, None if other else str(other_text))
        result = await asyncio.to_thread(redline, old, new)
        lines = [f"Redline {path.name} -> {other.name if other else 'the given text'}: {result.summary()}."]
        lines += [note for note in (old_note, new_note) if note]
        stem = str(arguments.get("filename") or f"{path.stem}_redline")
        output = unique_output(context.workspace / "outputs", stem, ".docx")
        files = []
        if result.words_inserted or result.words_deleted or result.added or result.removed:
            await asyncio.to_thread(write_redline_docx, result, output, str(arguments.get("author") or
                                                                              "CarlEgid comparison"))
            checks = await asyncio.to_thread(verify_redline, output, old, new)
            lines.append(f"Redline written as a Word file with tracked changes: {output} (verified on reopening: "
                         + "; ".join(checks) + ")")
            files.append(output)
        else:
            lines.append("The two versions have the same text (no redline file written).")
        lines += ["", "Differences ([-deleted-] {+inserted+}; unchanged paragraphs left out):"]
        changed = [text for text, paragraph in zip(result.marked(), result.paragraphs)
                   if paragraph.whole != "=" or any(op != "=" for op, _ in paragraph.ops)]
        lines += changed or ["(none)"]
        services: SettingsView = context.services
        limit = services.settings.agent.max_tool_output_chars
        return ToolResult(truncate(_with_notice("\n".join(lines)), limit), files=files)

    async def _apply(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        import json

        from engine.formats.legal_documents import is_docx, unique_output
        from engine.formats.legal_documents.docx_revisions import apply_edits

        if not is_docx(path):
            return ToolResult.failure(f"{path.name} is not a Word .docx file")
        edits = arguments.get("edits")
        if isinstance(edits, str):
            try:
                edits = json.loads(edits)
            except ValueError as exc:
                return ToolResult.failure(f"edits is not valid JSON: {exc}")
        if isinstance(edits, dict):
            edits = [edits]
        if not isinstance(edits, list) or not edits:
            return ToolResult.failure("edits must be a non-empty list of {find, replace | delete | insert_after | "
                                      "insert_before, comment, occurrence}")
        stem = str(arguments.get("filename") or f"{path.stem}_tracked")
        output = unique_output(context.workspace / "outputs", stem, path.suffix.lower())
        await context.status(msg("Writing a copy of {name} with tracked changes", name=path.name))
        outcome = await asyncio.to_thread(apply_edits, path, edits, output, str(arguments.get("author") or "CarlEgid"))
        lines = []
        if outcome.output is None:
            lines.append(f"No edit could be applied: nothing written ({path.name} unchanged).")
        else:
            lines.append(f"Copy with tracked changes written: {outcome.output} (the original {path.name} is "
                         "unchanged).")
            lines.append(("Verified" if outcome.verified else "VERIFICATION FAILED") + " on reopening: "
                         + "; ".join(outcome.checks))
        lines += [f"Applied: {line}" for line in outcome.applied]
        lines += [f"Not applied: {line}" for line in outcome.skipped]
        files = [outcome.output] if outcome.output is not None else []
        result = ToolResult(_with_notice("\n".join(lines)), ok=outcome.output is not None, files=files)
        return result


class PdfRedactionCheckTool(Tool):
    name = "pdf_redaction_check"
    group = "documents"
    path_scope = PATH_SCOPE_READ            # the PDF is only read: the cleaned copy is a new file in the outputs folder
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    description = (
        "Checks a PDF before it is sent, locally (technical check, not legal advice). action: check (text under black "
        "boxes or covering annotations, unapplied Redact annotations, hidden layers, white / off-page text, metadata, "
        "incremental-update history, embedded files, JavaScript). action: clean (a NEW copy in the outputs folder: "
        "true redaction of Redact annotations, dark boxes, the given boxes and terms; hidden text, metadata, "
        "attachments, JavaScript stripped as chosen; verified by re-extracting the text). check reads the first "
        "legaldocs.max_pdf_pages pages; clean refuses longer PDFs. Tell the user when the verification failed."
    )
    input_schema = PDF_INPUT_SCHEMA
    operations, operation_key = PDF_OPERATIONS, "action"
    annotations = ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        return f"pdf_redaction_check {arguments.get('action') or 'check'}: {arguments.get('path') or '?'}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.legal_documents.pdf_redaction import PdfCheckError

        action = str(arguments.get("action") or "check")
        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("path is required")
        path = resolve_target(raw, self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        with path.open("rb") as handle:
            if not handle.read(1024).lstrip().startswith(b"%PDF") and path.suffix.lower() != ".pdf":
                return ToolResult.failure(f"{path.name} is not a PDF")
        _mark_legal(context, path)
        services: SettingsView = context.services
        settings = legaldocs_settings(services.settings)
        limit = services.settings.agent.max_tool_output_chars
        try:
            if action == "check":
                return await self._check(path, settings, limit, context)
            if action == "clean":
                return await self._clean(path, arguments, settings, limit, context)
        except (PdfCheckError, OSError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        return ToolResult.failure(f"unknown action {action!r}: check or clean")

    async def _check(self, path: Path, settings, limit: int, context: ToolContext) -> ToolResult:
        from engine.formats.legal_documents.pdf_redaction import check_pdf

        await context.status(msg("Checking {name} for hidden text and metadata", name=path.name))
        report = await asyncio.to_thread(check_pdf, path, settings.max_pdf_pages)
        text = report.describe()
        if report.risk_count():
            text += "\n\naction=clean writes a cleaned copy (true redaction, metadata and attachments removed)."
        return ToolResult(truncate(_with_notice(text), limit))

    async def _clean(self, path: Path, arguments: dict, settings, limit: int, context: ToolContext) -> ToolResult:
        from engine.formats.legal_documents import unique_output
        from engine.formats.legal_documents.pdf_redaction import CLEAN_SUFFIX, clean_pdf

        def flag(name: str, default: bool) -> bool:
            value = arguments.get(name)
            if isinstance(value, str):                    # some models send "false": bool("false") would be True
                lowered = value.strip().lower()
                return default if not lowered else lowered not in ("false", "no", "0", "off")
            return default if value is None else bool(value)

        terms = arguments.get("terms") or []
        if isinstance(terms, str):
            terms = [terms]
        boxes = arguments.get("boxes") or []
        if isinstance(boxes, dict):
            boxes = [boxes]
        stem = str(arguments.get("filename") or f"{path.stem}{CLEAN_SUFFIX}")
        output = unique_output(context.workspace / "outputs", stem, ".pdf")
        await context.status(msg("Writing a cleaned copy of {name}", name=path.name))
        outcome = await asyncio.to_thread(
            clean_pdf, path, output, list(boxes), [str(t) for t in terms],
            flag("apply_redact_annotations", True), flag("cover_detected", True), flag("remove_hidden", True),
            flag("remove_white_text", False), flag("strip_metadata", True), flag("remove_attachments", True),
            flag("remove_javascript", True), settings.max_pdf_pages)
        lines = [f"Cleaned copy written: {outcome.output} (the original {path.name} is unchanged).",
                 ("Verified" if outcome.verified else "VERIFICATION FAILED") + " by re-extracting the text: "
                 + "; ".join(outcome.checks),
                 f"Redaction: {outcome.removed_glyphs} characters removed from the page content, {outcome.areas} "
                 f"black boxes drawn, {outcome.images_removed} images removed."]
        if outcome.redacted_text:
            lines.append("Removed text: " + "; ".join(repr(t) for t in outcome.redacted_text[:30]))
        if outcome.stripped:
            lines.append("Stripped: " + ", ".join(outcome.stripped))
        lines += [f"Warning: {w}" for w in outcome.warnings]
        if not outcome.verified:
            lines.append("Do not send the cleaned copy before checking the failed items above.")
        return ToolResult(truncate(_with_notice("\n".join(lines)), limit), files=[outcome.output])


def legaldocs_settings(settings):
    from engine.core.settings import LegalDocsSettings

    return getattr(settings, "legaldocs", None) or LegalDocsSettings()
