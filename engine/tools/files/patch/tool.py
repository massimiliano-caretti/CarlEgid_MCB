"""apply_patch: every file checked first, written together, rolled back on a failure."""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from engine.core.atomic_write import TextFormat, atomic_write, encode_text, encoding_problem, read_text_file, remove_file
from engine.coding.analysis.edit_lint import after_write_checks
from engine.coding.workspace.edit_guard import guard_async
from engine.coding.workspace.paths import display_path, is_freely_writable, resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_WRITE, PROJECT_EDITS, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.framework.receipts import edit_landed
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.files import edit_match
from engine.tools.files.edit import edit_excerpt, unified_diff
from engine.tools.files.files import is_sensitive_path, is_utf16_text, looks_binary

from engine.tools.files.patch.parsing import (
    DEV_NULL,
    FAST_APPLY_NOTE,
    HunkMismatch,
    MAX_FILES,
    MAX_SUMMARY_CHARS,
    PatchError,
    parse_patch,
)
from engine.tools.files.patch.applying import apply_hunks
from typing import TYPE_CHECKING

from engine.core.service_views import PermissionsSandbox

if TYPE_CHECKING:
    from engine.tools.files.patch.parsing import FilePatch


# --------------------------------------------------------------------------- #
# Tool
# --------------------------------------------------------------------------- #

@dataclass
class _Planned:
    path: Path
    name: str
    before: str | None            # None: new file
    after: str
    fmt: TextFormat
    original: bytes | None
    notes: list[str]


class ApplyPatchTool(Tool):
    name = "apply_patch"
    group = "files"
    path_scope, project_writes = PATH_SCOPE_WRITE, PROJECT_EDITS     # in-place editor (engine/agents/delegation/writers.py)
    description = (
        "Applies a unified diff (---/+++ headers, @@ hunks) to up to 40 text files, all or nothing; line offsets "
        "are tolerated. Read the files first. New file: --- /dev/null; deletes and renames refused. Undoable."
    )
    input_schema = {"type": "object", "required": ["patch"], "properties": {
        "patch": {"type": "string", "description": "Unified diff"},
        "path": {"type": "string", "description": "File, if no ---/+++ headers"}}}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def _files(self, arguments: dict) -> list[FilePatch]:
        return parse_patch(str(arguments.get("patch", "")), str(arguments.get("path") or "").strip())

    def _paths(self, arguments: dict) -> list[str]:
        try:
            return [patch.path for patch in self._files(arguments)][:MAX_FILES]
        except PatchError:
            raw = str(arguments.get("path") or "").strip()
            return [raw] if raw else []

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """The files named by the patch headers (path permission rules see every one of them)."""
        base = self.path_base(context)
        return [resolve_target(raw, base) for raw in self._paths(arguments) if raw and raw != DEV_NULL]

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """In the working folder and in the open project patching is free; elsewhere permission is asked."""
        paths = self._paths(arguments)
        if not paths:
            return False
        for raw in paths:
            target = resolve_code_path(raw, context)
            if is_sensitive_path(raw, context) or is_sensitive_path(str(target)) or not is_freely_writable(target, context):
                return True
        return False

    def permission_summary(self, arguments: dict) -> str:
        paths = self._paths(arguments)
        return msg("Apply a patch to {count} files ({paths}):\n\n{patch}", count=len(paths),
                   paths=", ".join(paths[:8]), patch=str(arguments.get("patch", ""))[:MAX_SUMMARY_CHARS])

    def _restricted_problem(self, path: Path, context: ToolContext) -> str | None:
        if context.restricted:
            from engine.tools.framework.access_guard import path_allowed
            if not path_allowed(path.resolve(), context):
                return f"path not allowed ({path.name}): you can only use the files of this user's chats"
        if not context.computer_access and not is_freely_writable(path, context):
            return "with computer access disabled I can write only in the working folder of the chat"
        from engine.coding.workspace.protected_paths import write_problem
        return write_problem(path, context)                 # CarlEgid's own folders: never, whatever the permission

    def _plan(self, patch: FilePatch, context: ToolContext) -> _Planned:
        if patch.deletes:
            raise PatchError(f"{patch.old_path}: apply_patch does not delete files (+++ /dev/null); deleting needs "
                             "the user's confirmation through run_shell")
        if not patch.creates and patch.old_path and patch.new_path and patch.old_path != patch.new_path:
            raise PatchError(f"{patch.old_path} -> {patch.new_path}: apply_patch does not rename files; use the "
                             "refactor tool (move) or run_shell, then patch the file under its new name")
        raw = patch.path
        if not raw:
            raise PatchError("a file of the patch has no path in its ---/+++ headers")
        path = resolve_code_path(raw, context)
        problem = self._restricted_problem(path, context)
        if problem:
            raise PatchError(problem)
        name = display_path(path, context)
        if patch.creates:
            if path.exists():
                raise PatchError(f"{name} already exists: a patch from /dev/null creates new files only "
                                 "(read it and patch it with --- a/{name})".replace("{name}", name))
            after, notes = apply_hunks("", patch.hunks, name, edit_match.tolerant(context))
            return _Planned(path, name, None, after, TextFormat(), None, notes)
        if not path.is_file():
            raise PatchError(f"file does not exist: {name} (to create it use --- /dev/null, or write_file)")
        if looks_binary(path) and not is_utf16_text(path):     # UTF-16 with its BOM is text (written back as such)
            raise PatchError(f"binary file: {name} cannot be patched")
        services: PermissionsSandbox = context.services
        problem = services.file_reads.problem_before_edit(context.conversation_id, path)
        if problem:
            raise PatchError(f"{name}: {problem}")
        before, fmt, original = read_text_file(path)
        try:
            after, notes = apply_hunks(before, patch.hunks, name, edit_match.tolerant(context))
        except PatchError as exc:
            raise HunkMismatch(str(exc), _Planned(path, name, before, before, fmt, original, []), patch) from exc
        if after == before:
            raise PatchError(f"the patch changes nothing in {name}")
        return _Planned(path, name, before, after, fmt, original, notes)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.checkpoints import record_before_change

        try:
            patches = self._files(arguments)
            if len(patches) > MAX_FILES:
                raise PatchError(f"the patch touches {len(patches)} files: at most {MAX_FILES} per call")
            planned: list[_Planned] = []
            seen: set[Path] = set()
            for patch in patches:
                item = self._plan(patch, context)
                if item.path in seen:
                    raise PatchError(f"{item.name} appears twice in the patch: put all its hunks under one header")
                seen.add(item.path)
                planned.append(item)
        except HunkMismatch as exc:
            # agent.edit_matching exact: a hunk that does not match is an error, never merged by the apply model
            merged = await self._fast_apply(arguments, patches, exc, context) if edit_match.tolerant(context) else None
            if merged is None:
                return ToolResult.failure(f"{exc} (no file changed)")
            planned, fallback_error = [merged], f"{exc} (no file changed)"
        except PatchError as exc:
            return ToolResult.failure(f"{exc} (no file changed)")
        else:
            fallback_error = ""
        # Every check before the first write: encodings and the edit-time syntax guard (a merge of the apply model
        # that fails one: the patch's own error)
        for item in planned:
            problem = encoding_problem(item.after, item.fmt, item.path)
            if problem:
                return ToolResult.failure(fallback_error or f"{item.name}: {problem} (no file changed)")
            refusal = await guard_async(item.path, item.before, item.after, context)
            if refusal:
                return ToolResult.failure(fallback_error or f"{item.name}: {refusal} (no file changed)")
        services: PermissionsSandbox = context.services
        # Changed by someone else since the plan?
        for item in planned:
            if item.before is None:
                if item.path.exists():                   # a new file that appeared meanwhile is never overwritten
                    return ToolResult.failure(f"{item.name} was created while patching: read it and patch it "
                                              "(no file changed)")
                continue
            try:
                current = read_text_file(item.path)[0]
            except OSError:
                current = None
            if current != item.before:
                return ToolResult.failure((services.file_reads.changed_since_read(context.conversation_id, item.path)
                                           or f"{item.name} changed while patching: read it again") + " (no file changed)")
        written: list[_Planned] = []
        try:
            for item in planned:
                record_before_change(context, item.path, item.original)
                item.path.parent.mkdir(parents=True, exist_ok=True)
                data = encode_text(item.after, item.fmt)
                atomic_write(item.path, data)
                written.append(item)
                services.file_reads.record(context.conversation_id, item.path, data)
        except OSError as exc:
            restored = _roll_back(written, context)
            return ToolResult.failure(f"writing {item.name} failed: {exc}. "
                                      + ("The files already written were restored." if restored else
                                         "Some files could not be restored: check them (undo_changes can help)."))
        result = await self._report(planned, context)
        if planned[0].notes and planned[0].notes[0].startswith(FAST_APPLY_NOTE):
            from engine.coding.strategies.fast_apply import merged_note
            model = planned[0].notes[0][len(FAST_APPLY_NOTE):]
            result.output = merged_note(model, "patch") + result.output
            result.fast_applied = model                  # the patch itself failed (edit statistics)
        return result

    async def _fast_apply(self, arguments: dict, patches: list[FilePatch], mismatch: HunkMismatch,
                          context: ToolContext) -> "_Planned | None":
        """One-file patch whose hunks do not match: the local apply model merges it (engine/coding/strategies/fast_apply.py)."""
        from engine.coding.strategies.fast_apply import merge_edit, patch_request

        if len(patches) != 1:
            return None                                  # several files: all or nothing stays exact
        item = mismatch.planned
        hunks = mismatch.patch.hunks
        request = patch_request(str(arguments.get("patch", "")), [line for h in hunks for line in h.old_lines],
                                [line for h in hunks for line in h.new_lines],
                                [text for h in hunks for op, text in h.lines if op == "+"])
        merged = await merge_edit(context, item.path, item.before or "", request)
        if merged is None:
            return None
        after, model = merged
        return _Planned(item.path, item.name, item.before, after, item.fmt, item.original, [FAST_APPLY_NOTE + model])

    async def _report(self, planned: list[_Planned], context: ToolContext) -> ToolResult:
        from engine.coding.repo_index import after_write    # repository index update + "search before writing" note

        added = removed = 0
        sections = []
        for item in planned:
            before = item.before or ""
            checks = await after_write_checks(context, item.path, item.before, item.after)   # formatter, diagnostics, lint
            item.after = checks.after
            matcher = difflib.SequenceMatcher(None, before.splitlines(), item.after.splitlines(), autojunk=False)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                if tag != "equal":
                    removed, added = removed + (i2 - i1), added + (j2 - j1)
            index_note = await after_write(context, item.path, item.before, item.after)
            verb = "created" if item.before is None else "patched"
            parts = [f"{item.name} {verb}"]
            if item.notes:
                parts.append("Tolerant placement: " + "; ".join(item.notes))
            parts.append(unified_diff(before, item.after, item.name))
            excerpt = edit_excerpt(before, item.after, item.name) if item.before is not None and len(planned) <= 3 else ""
            if excerpt:
                parts.append(excerpt)
            parts.append(checks.text + index_note)
            sections.append("\n".join(part for part in parts if part))
        header = f"Patch applied: {len(planned)} file{'s' if len(planned) != 1 else ''} (+{added} -{removed} lines)"
        result = ToolResult(header + "\n\n" + "\n\n".join(sections), ok=True)
        result.changed_files = [str(item.path) for item in planned]
        result.receipts = [edit_landed(item.path, item.before or "", item.after) for item in planned]   # SG-2
        if len(planned) == 1:
            result.edit_texts = (planned[0].path, planned[0].before, planned[0].after)   # model-gap assists
        return result


def _roll_back(written: list[_Planned], context: ToolContext) -> bool:
    """Restores the files written before a failure (original bytes; new files removed). True when all restored."""
    ok = True
    for item in reversed(written):
        try:
            if item.original is None:
                remove_file(item.path)
            else:
                atomic_write(item.path, item.original)
                services: PermissionsSandbox = context.services
                services.file_reads.record(context.conversation_id, item.path, item.original)
        except OSError:
            ok = False
    return ok
