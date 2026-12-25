"""
Targeted editing of code files (instead of rewriting them whole).

  edit_file   replaces an EXACT fragment of the file with new text
  multi_edit  several replacements in the same file, applied all or none

Rules:
  - only a file read in this chat and not changed since then can be edited (file_versions:
    sha256 + size + mtime + inode, so changes made by VS Code or other programs are caught)
  - the fragment to replace must match EXACTLY and be unique (or replace_all=true); a miss is an error showing the
    occurrences or the closest region to copy (agent.edit_matching: exact, edit_match.py)
  - agent.edit_matching: tolerant = as before: differences in trailing spaces and in indentation are tolerated,
    near-match apply (agent.edit_near_match, near_match.py) replaces an almost-matching UNIQUE block, the local apply
    model may place a miss, and an exact unique fragment needs no prior read
  - line ranges (agent.edit_line_ranges, off by default; engine/tools/framework/tool_variants.py): instead of the
    nearest scattered lines, a failed edit_file shows a CONTIGUOUS numbered window (at most 60 lines) around the block
    most similar to old_text, and edit_file accepts start_line/end_line + new_text from the first edit: only lines of
    that window or lines read_file (or the excerpt of an edit) showed, only while the file is unchanged since (sha256).
    An old_text of a long block costs its whole text again (23 of 73 edits: 4x the change, about 13.9k tokens)
  - a refused edit is kept (agent.edit_keep_rejected, off; rejected_edit.py) and patched by line, not regenerated
  - anchored edits (ds4): old_text "HEAD[upto]TAIL" replaces the whole span from the unique
    HEAD to the first TAIL after it (unique after the head), without retyping the middle
  - an edit that introduces a syntax error is refused before writing (engine/coding/workspace/edit_guard.py)
  - the file is replaced atomically (temporary file + fsync + rename, see atomic_write) and keeps its format:
    the text is edited with "\n" line endings and written back with the file's dominant ending (CRLF stays
    CRLF) and its encoding (UTF-8, UTF-8 with BOM, legacy 8-bit); the restore point keeps the original bytes
  - after the edit: the project's formatter on the turn's lines, then diff of the change, numbered excerpt of the
    file after it with the line shift, automatic diagnostics and the project's lint rules on the changed lines
    (engine/coding/analysis/edit_lint.py: agent.format_on_edit, agent.edit_lint)
In the working folder and in the open project no permission is needed; elsewhere it is asked.
"""

from __future__ import annotations

import difflib
import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from engine.core.atomic_write import TextFormat, atomic_write, encode_text, encoding_problem, read_text_file
from engine.coding.analysis.edit_lint import after_write_checks
from engine.coding.workspace.edit_guard import guard_async
from engine.coding.workspace.paths import display_path, is_freely_writable, resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PROJECT_EDITS, Tool, ToolContext, ToolResult, compact_results
from engine.tools.framework.receipts import edit_landed
from engine.tools.files import edit_match, masked_text, near_match, rejected_edit
from engine.tools.files.edit_match import (  # noqa: F401  (re-exported: near_match, patch, tests)
    _find_tolerant, _reindent, best_match_block, closest_lines)
from engine.tools.files.edit_schemas import (
    EDIT_ANNOTATIONS, EDIT_FILE_DESCRIPTION, EDIT_FILE_SCHEMA, EDIT_FILE_TOLERANT_DESCRIPTION, FIX_REJECTED_PARAMETER,
    LINE_RANGE_PARAMETERS, MULTI_EDIT_DESCRIPTION, MULTI_EDIT_SCHEMA)
from engine.tools.files.files import is_sensitive_path, is_utf16_text, looks_binary
from engine.core.service_views import PermissionsSandbox

MAX_DIFF_LINES = 60
UPTO_MARKER = "[upto]"
# Numbered excerpt after an edit (ds4 agent_edit_result_append_context)
CONTEXT_BEFORE, CONTEXT_AFTER = 5, 8
EDITED_CONTEXT_HEAD = EDITED_CONTEXT_TAIL = 18
MAX_EXCERPTS = 4
MAX_SUMMARY_EDITS = 6                                   # multi_edit permission dialog: edits shown in full
# Line-range fallback: lines around the best match, longest window, lines of old_text used as anchors, candidate
# positions per anchor, windows remembered (one per chat and file)
WINDOW_MARGIN = 4
MAX_WINDOW_LINES = 60
MAX_OFFERED_WINDOWS = 256


# "no change" alone was answered with the same edit again: five times in a row in v2/23 (2026-12-24, 95 s)
IDENTICAL = ("old_text and new_text are identical: no change. If the file already has what you want, go on to the next "
             "step; otherwise send the few lines that change, with the change written in new_text.")


class EditError(ValueError):
    """The replacement cannot be applied (text not found, ambiguous...)."""


class NotFoundError(EditError):
    """The text to replace (or the HEAD / TAIL of an anchored edit) is not in the file: the apply model may place it."""


@dataclass
class Replacement:
    old_text: str
    new_text: str
    replace_all: bool = False


def _reads(context: ToolContext):
    services: PermissionsSandbox = context.services
    return services.file_reads


def _nearest(content: str, text: str, first_line: int = 1) -> str:
    hint = closest_lines(content, text, first_line)
    return f"\nNearest lines:\n{hint}" if hint else ""


# --------------------------------------------------------------------------- #
# Line-range fallback (agent.edit_line_ranges): a contiguous numbered window around the best match of a failed
# edit, and an edit by line numbers allowed on that window only
# --------------------------------------------------------------------------- #

def numbered_window(content: str, old_text: str) -> tuple[int, int, str] | None:
    """(first, last, numbered lines) of a contiguous window around the best match, at most MAX_WINDOW_LINES lines."""
    block = best_match_block(content, old_text, UPTO_MARKER)
    if block is None:
        return None
    lines = content.splitlines()
    first = max(1, block[0] - WINDOW_MARGIN)
    last = min(len(lines), block[1] + WINDOW_MARGIN, first + MAX_WINDOW_LINES - 1)
    return first, last, "\n".join(f"{number:>5}  {lines[number - 1]}" for number in range(first, last + 1))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


# (conversation, resolved path) -> (digest of the file shown, first, last line of the window)
_windows: OrderedDict[tuple[str, str], tuple[str, int, int]] = OrderedDict()


def offer_window(conversation_id: str, path: Path, content: str, old_text: str) -> str:
    """The window text for a failed edit ("" when nothing is similar), remembered for one line-range edit."""
    window = numbered_window(content, old_text)
    if window is None:
        return ""
    first, last, text = window
    key = (conversation_id or "", str(path))
    _windows[key] = (_digest(content), first, last)
    _windows.move_to_end(key)
    while len(_windows) > MAX_OFFERED_WINDOWS:
        _windows.popitem(last=False)
    return (f"\nClosest region, lines {first}-{last} of {len(content.splitlines())} (current content, numbered):\n"
            f"{text}\nTo replace lines of this region by number, call edit_file again with start_line and end_line "
            f"(inclusive, within {first}-{last}) and new_text (the replacement for exactly those lines); "
            "old_text is then not needed.")


def replace_lines(content: str, start: int, end: int, new_text: str) -> str:
    """content with lines start..end (1-based, inclusive) replaced by new_text (its line ending added when missing)."""
    lines = content.splitlines(keepends=True)
    block = "".join(lines[start - 1:end])
    if new_text and block.endswith("\n") and not new_text.endswith("\n"):
        new_text += "\n"
    return "".join(lines[:start - 1]) + new_text + "".join(lines[end:])


def forget_windows() -> None:
    """Tests: no window offered."""
    _windows.clear()


def find_upto_span(content: str, old_text: str) -> tuple[int, int]:
    """
    Span (start, end) in characters of an anchored old_text "HEAD[upto]TAIL" (ds4 agent_edit_find_old_span):
    HEAD must be unique in the file, TAIL (leading newlines removed) unique in the text after HEAD.
    """
    if old_text.count(UPTO_MARKER) > 1:
        raise EditError("old_text contains more than one [upto] marker: use exactly one (HEAD[upto]TAIL)")
    head, _, tail = old_text.partition(UPTO_MARKER)
    tail = tail.lstrip("\r\n")
    if not head.strip():
        raise EditError("the text before [upto] is empty: give a unique HEAD (the first lines of the span to replace)")
    if not tail.strip():
        raise EditError("the text after [upto] is empty: give a unique TAIL (the last lines of the span to replace)")
    count = content.count(head)
    if count == 0:
        raise NotFoundError("the HEAD before [upto] was not found in the file (it must match exactly, read the file again)."
                        + _nearest(content, head))
    if count > 1:
        raise EditError(f"the HEAD before [upto] appears {count} times in the file: add lines to the HEAD to make it unique")
    start = content.index(head)
    after_head = start + len(head)
    rest = content[after_head:]
    tail_count = rest.count(tail)
    first_line = content.count("\n", 0, after_head) + 1
    if tail_count == 0:
        raise NotFoundError("the TAIL after [upto] was not found after the HEAD (it must match exactly and come after the HEAD)."
                        + _nearest(rest, tail, first_line))
    if tail_count > 1:
        raise EditError(f"the TAIL after [upto] appears {tail_count} times after the HEAD: use a more specific TAIL "
                        "(not a generic line like '}' or 'return'), e.g. the distinctive last line of the span")
    return start, after_head + rest.index(tail) + len(tail)


def apply_replacement(content: str, replacement: Replacement, tolerant: bool = False,
                      notes: list[str] | None = None) -> str:
    """content with the replacement applied; exact match unless `tolerant` (agent.edit_matching, edit_match.py).
    A placement by a tolerance the model should know about (blank lines / trailing spaces) adds a line to `notes`."""
    old, new = replacement.old_text, replacement.new_text
    if "\r\n" not in content:                           # files are edited with "\n" endings (CRLF restored on write)
        old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    if not old:
        raise EditError("old_text is empty: to create a new file use write_file")
    if old == new:
        raise EditError(IDENTICAL)
    old, new = masked_text.unmask(content, old, new)      # a secret shown masked: the file's own value
    if (problem := masked_text.problem(new, content)):
        raise EditError(problem)
    count = content.count(old)
    if UPTO_MARKER in old and count != 1:
        # Anchored edit (a file that literally contains the whole old_text is edited as usual)
        if replacement.replace_all:
            raise EditError("[upto] cannot be combined with replace_all")
        begin, end = find_upto_span(content, old)
        return content[:begin] + new + content[end:]
    if count == 1 or (count > 1 and replacement.replace_all):
        return content.replace(old, new)
    if count > 1 and not tolerant:
        raise EditError(edit_match.ambiguous(content, old, count))
    if count > 1:
        raise EditError(f"the text to replace appears {count} times: add context lines to make it unique "
                        "or use replace_all=true")
    if not tolerant:
        shifted = edit_match.shifted_replacement(content, old, new)       # the same block, uniformly re-indented
        if shifted is None:
            shifted = edit_match.reindented_replacement(content, old, new)  # a few lines off in their indentation
        if shifted is None:
            shifted = edit_match.mapped_replacement(content, old, new)      # most lines off, all in the same way
        if shifted is not None:
            return shifted
        drifted = edit_match.blank_drift_replacement(content, old, new)  # blank-line count / trailing spaces only
        if drifted is not None:
            if notes is not None:
                notes.append(edit_match.BLANK_DRIFT_NOTE.format(first=drifted[1], last=drifted[2]))
            return drifted[0]
        raise NotFoundError(edit_match.not_found(content, old, UPTO_MARKER))
    span = _find_tolerant(content, old)
    if span:
        block = content[span[0]:span[1]]
        return content[:span[0]] + _reindent(new if new.endswith("\n") or not block.endswith("\n") else new + "\n",
                                             block, old) + content[span[1]:]
    hint = closest_lines(content, old)
    raise NotFoundError("text to replace not found in the file (it must match exactly, read the file again)."
                    + (f"\nNearest lines:\n{hint}" if hint else ""))


def _changed_regions(before_lines: list[str], after_lines: list[str],
                     gap: int = CONTEXT_BEFORE + CONTEXT_AFTER) -> list[tuple[int, int, int, int]]:
    """Changed line ranges as (old_start, old_end, new_start, new_end), 0-based and end-exclusive, grouped when close."""
    matcher = difflib.SequenceMatcher(None, before_lines, after_lines, autojunk=len(before_lines) > 5000)
    regions: list[list[int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if regions and j1 - regions[-1][3] <= gap:
            regions[-1][1], regions[-1][3] = i2, j2
        else:
            regions.append([i1, i2, j1, j2])
    return [tuple(region) for region in regions]


def result_context_lines(context: ToolContext) -> int:
    """agent.edit_result_context_lines: unchanged lines shown after each changed region (8 = the excerpt as always)."""
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    try:
        return max(0, int(getattr(agent, "edit_result_context_lines", CONTEXT_AFTER)))
    except (TypeError, ValueError):
        return CONTEXT_AFTER


def edit_excerpt(before: str, after: str, name: str, context_after: int = CONTEXT_AFTER) -> str:
    """
    Numbered lines of the file AFTER the change around each changed region (5 before and `context_after` after,
    8 unless agent.edit_result_context_lines says otherwise, the lines before never more than those after; a region
    of more than 36 lines shows its first and last 18) and the line shift, so the model keeps working without re-reading.
    """
    before_lines, after_lines = before.splitlines(), after.splitlines()
    context_before = min(CONTEXT_BEFORE, context_after)
    regions = _changed_regions(before_lines, after_lines, context_before + context_after)
    if not regions or not after_lines:
        return ""
    total = len(after_lines)
    parts: list[str] = []
    for old_start, old_end, new_start, new_end in regions[:MAX_EXCERPTS]:
        anchor_start = min(new_start + 1, total)
        anchor_end = max(min(new_end, total), anchor_start)
        first, last = max(anchor_start - context_before, 1), min(anchor_end + context_after, total)
        numbers = list(range(first, last + 1))
        if anchor_end - anchor_start + 1 > EDITED_CONTEXT_HEAD + EDITED_CONTEXT_TAIL:
            head_end, tail_start = anchor_start + EDITED_CONTEXT_HEAD - 1, anchor_end - EDITED_CONTEXT_TAIL + 1
            numbers = [n for n in numbers if n <= head_end] + [0] + [n for n in numbers if n >= tail_start]
            omitted = tail_start - head_end - 1
        body = "\n".join(f"... {omitted} edited lines omitted ..." if n == 0 else f"{n:>5}  {after_lines[n - 1]}"
                         for n in numbers)
        section = f"Current {name} lines {first}-{last} of {total} (after the edit):\n{body}"
        shift = new_end - old_end
        if shift:
            section += (f"\nLine shift: old line {old_end + 1} is now line {new_end + 1}; "
                        f"line numbers below this point moved by {shift:+d}.")
        parts.append(section)
    if len(regions) > MAX_EXCERPTS:
        parts.append(f"... {len(regions) - MAX_EXCERPTS} more changed regions: see the diff")
    return "\n".join(parts)


def unified_diff(before: str, after: str, name: str) -> str:
    diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{name}", f"b/{name}", lineterm="", n=2))
    if len(diff) > MAX_DIFF_LINES:
        diff = diff[:MAX_DIFF_LINES] + [f"... ({len(diff) - MAX_DIFF_LINES} diff lines omitted)"]
    return "\n".join(diff)


async def write_and_report(path: Path, before: str, after: str, context: ToolContext, action: str) -> ToolResult:
    """Writes the file atomically, updates the version registry and returns diff + excerpt + diagnostics."""
    from engine.coding.workspace.checkpoints import record_before_change   # local import: optional module of the restore points
    from engine.coding.workspace.protected_paths import write_problem

    protected = write_problem(path, context)                # CarlEgid's own folders: never, whatever the permission
    if protected:
        return ToolResult.failure(protected)
    try:
        current, fmt, original = read_text_file(path)
    except OSError:
        current, fmt, original = before, TextFormat(), before.encode("utf-8")
    if current != before:                                   # changed between the read above and now
        return ToolResult.failure(_reads(context).changed_since_read(context.conversation_id, path)
                                  or "the file changed while editing: read it again")
    problem = encoding_problem(after, fmt, path)
    if problem:
        return ToolResult.failure(problem)
    refusal = await guard_async(path, before, after, context)     # edit-time syntax guard (engine/coding/workspace/edit_guard.py)
    if refusal:
        return ToolResult.failure(refusal + rejected_edit.keep(context, path, before, after))
    data = encode_text(after, fmt)                          # original line endings and encoding
    record_before_change(context, path, original)
    try:
        atomic_write(path, data)
    except OSError as exc:
        return ToolResult.failure(str(exc))
    _reads(context).record(context.conversation_id, path, data)
    rejected_edit.forget(context, path)
    name = display_path(path, context)
    checks = await after_write_checks(context, path, before, after)      # formatter on the turn's lines, diagnostics, project lint
    after = checks.after
    added = after.count("\n") - before.count("\n")
    excerpt = edit_excerpt(before, after, name, result_context_lines(context))
    _reads(context).saw_excerpt(context.conversation_id, path, excerpt)
    from engine.coding.repo_index import after_write    # repository index update + "search before writing" note
    index_note = await after_write(context, path, before, after)
    head, diff = f"{action}: {name} ({added:+d} lines)\n", unified_diff(before, after, name) + "\n"
    tail = (f"\n{excerpt}\n" if excerpt else "") + f"\n{checks.text}{index_note}"
    compact = excerpt and compact_results(context)       # the excerpt replaces 635 of 1,708 chars; the chat keeps them
    result = ToolResult(head + ("" if compact else diff) + tail, ok=True, display_output=head + diff + tail)
    result.edit_texts = (path, before, after)            # read by the model-gap assists (engine/coding/assist)
    result.receipts = [edit_landed(path, before, after)]  # the new text checked on disk (SG-2, framework/receipts.py)
    return result


async def fast_apply_fallback(path: Path, before: str, request, context: ToolContext, action: str,
                              error: str) -> ToolResult:
    """
    The exact edit failed: the local apply model (engine/coding/strategies/fast_apply.py) merges the intended edit into the file,
    then the normal write path runs (syntax guard, restore point, diagnostics). Any doubt: the original error.
    """
    from engine.coding.strategies.fast_apply import merge_edit, merged_note

    merged = await merge_edit(context, path, before, request)
    if merged is None:
        return ToolResult.failure(error)
    after, model = merged
    result = await write_and_report(path, before, after, context, action)
    if not result.ok:
        return ToolResult.failure(error)
    result.output = merged_note(model, request.kind) + result.output
    result.fast_applied = model                          # the edit tool itself failed (edit statistics)
    return result


async def correct_refused(path: Path, edits: list[Replacement], tolerant: bool, context: ToolContext) -> ToolResult | None:
    """
    The edits applied to the text the syntax guard refused for this file (rejected_edit.py), when the file itself does
    not have what they replace (or was never written). None: nothing kept, or the file has it, so they are edited as
    always. The result goes through the same guards as any write, and stays kept while it is still broken.
    """
    try:
        before = read_text_file(path)[0] if path.is_file() else None
    except OSError:
        return None
    refused = rejected_edit.kept(context, path, before)
    if refused is None or (before is None and path.exists()):
        return None
    if not context.computer_access and not is_freely_writable(path, context):
        return None                                        # _load refuses it with its reason
    if before is not None and _applied(before, edits, tolerant) is not None:
        return None
    after = _applied(refused, edits, tolerant)
    if after is None:
        if before is not None:
            return None                                    # not there either: the file's own error says more
        try:
            apply_replacement(refused, edits[0], tolerant)
        except EditError as exc:
            return ToolResult.failure(f"{exc}\n({path.name} is not written yet: this is its refused text, still kept.)")
        return ToolResult.failure("one of the edits does not match the refused text: send them one at a time")
    if before is None:                                     # as a write_file of the corrected text: same checks
        from engine.tools.files.files import WriteFileTool
        result = await WriteFileTool().run({"path": str(path), "content": after}, context)
    else:
        result = await write_and_report(path, before, after, context, "File edited (refused edit corrected)")
    if result.ok:
        result.output = f"(your edit was applied to the refused text of {path.name}, now without syntax errors)\n{result.output}"
    return result


def _applied(content: str, edits: list[Replacement], tolerant: bool) -> str | None:
    """content after the edits, None when one of them does not apply."""
    try:
        for edit in edits:
            content = apply_replacement(content, edit, tolerant)
    except EditError:
        return None
    return content


class _EditToolBase(Tool):
    group = "files"
    path_scope, project_writes = "file_write", PROJECT_EDITS     # in-place editors (engine/agents/delegation/writers.py)

    def _target(self, arguments: dict, context: ToolContext) -> Path:
        return resolve_code_path(str(arguments.get("path", "")), context)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """In the working folder and in the open project editing is free; elsewhere permission is asked."""
        target = self._target(arguments, context)
        return (is_sensitive_path(str(arguments.get("path", "")), context) or is_sensitive_path(str(target))
                or not is_freely_writable(target, context))

    def _load(self, path: Path, context: ToolContext, known_text: str = "") -> str:   # tolerant: known_text unique = seen
        if not context.computer_access and not is_freely_writable(path, context):     # as write_file / apply_patch
            raise EditError("with computer access disabled I can write only in the working folder of the chat")
        if not path.is_file():
            from engine.tools.framework.path_repair import missing_path_hint    # a write tool: the repair is only suggested
            hint = missing_path_hint(str(path), path, context.code_root, context, write=True) if not path.exists() else ""
            raise EditError(f"file does not exist: {path} (to create it use write_file)" + hint)
        # UTF-16 with its byte order mark (Notepad, PowerShell) is text: edited and written back as UTF-16
        if not is_utf16_text(path) and looks_binary(path):
            raise EditError("binary file: it cannot be edited with edit_file")
        problem, cid = _reads(context).problem_before_edit(context.conversation_id, path), context.conversation_id
        text = read_text_file(path)[0]                     # "\n" endings; write_and_report restores the format
        if problem and not (known_text and _reads(context).version(cid, path) is None and text.count(known_text) == 1):
            raise EditError(problem)
        return text


class EditFileTool(_EditToolBase):
    name = "edit_file"
    description, input_schema, annotations = EDIT_FILE_DESCRIPTION, EDIT_FILE_SCHEMA, EDIT_ANNOTATIONS

    # edit_file(start_line, end_line) (agent.edit_line_ranges, engine/tools/framework/tool_variants.py): off = the schema above
    line_ranges = False
    keep_rejected = False                                # edit_file(fix_rejected) (agent.edit_keep_rejected)

    def set_line_ranges(self, on: bool) -> None:
        """Turns the line ranges on or off (the schema follows: off = the original one)."""
        self.line_ranges = bool(on)
        self._variant_schema()

    def set_keep_rejected(self, on: bool) -> None:
        self.keep_rejected = bool(on)
        self._variant_schema()

    def set_tolerant_matching(self, on: bool) -> None:
        """agent.edit_matching tolerant: the description of before (exact: the class's own)."""
        self.description = EDIT_FILE_TOLERANT_DESCRIPTION if on else type(self).description

    def _variant_schema(self) -> None:
        if not (self.line_ranges or self.keep_rejected):
            self.input_schema = type(self).input_schema
            return
        properties = {**type(self).input_schema["properties"], **LINE_RANGE_PARAMETERS,
                      **(FIX_REJECTED_PARAMETER if self.keep_rejected else {})}
        self.input_schema = {**type(self).input_schema, "properties": properties,
                             "required": ["path", "new_text"]}

    @staticmethod
    def _line_range(arguments: dict) -> tuple[int, int] | None:
        if arguments.get("start_line") in (None, "") and arguments.get("end_line") in (None, ""):
            return None
        try:
            first, last = arguments.get("start_line"), arguments.get("end_line")
            start = int(last if first in (None, "") else first)
            end = int(start if last in (None, "") else last)
        except (TypeError, ValueError):
            return (0, 0)
        return start, end

    def permission_summary(self, arguments: dict) -> str:
        lines = self._line_range(arguments) if self.line_ranges or self.keep_rejected else None
        old = f"[{lines[0]}-{lines[1]}]" if lines else str(arguments.get("old_text", ""))[:1500]
        return msg("Edit {path}:\n\n--- before ---\n{old}\n--- after ---\n{new}", path=arguments.get("path"),
                   old=old, new=str(arguments.get("new_text", ""))[:1500])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = self._target(arguments, context)
        old_text, new_text = str(arguments.get("old_text", "")), str(arguments.get("new_text", ""))
        if self.keep_rejected and arguments.get("fix_rejected"):
            return await self._fix_rejected(path, self._line_range(arguments), new_text, context)
        lines = self._line_range(arguments) if self.line_ranges else None
        if lines is not None:
            return await self._edit_lines(path, lines, new_text, context)
        wanted = Replacement(old_text, new_text, bool(arguments.get("replace_all")))
        tolerant = edit_match.tolerant(context)          # agent.edit_matching (edit_match.py)
        corrected = await correct_refused(path, [wanted], tolerant, context)
        if corrected is not None:
            return corrected
        try:
            before = self._load(path, context, "" if wanted.replace_all else
                                old_text if tolerant or edit_match.proves_current_text(old_text) else "")
            notes: list[str] = []
            after = apply_replacement(before, wanted, tolerant, notes)
        except NotFoundError as exc:
            from engine.coding.strategies.fast_apply import edit_request
            error = str(exc)
            if not tolerant:                             # exact: the miss is described, never placed
                window = offer_window(context.conversation_id, path, before, old_text) if self.line_ranges else ""
                return ToolResult.failure(error.split(edit_match.REGION_MARK)[0] + window if window else error)
            rescue = near_match.Rescue(context)          # the one block old_text almost matches (near_match.py)
            near = await rescue.apply(before, wanted)
            if near is not None and (result := await rescue.write(path, before, near, "File edited")) is not None:
                return result
            if self.line_ranges:
                window = offer_window(context.conversation_id, path, before, old_text)
                if window:
                    error = error.split("\nNearest lines:")[0] + window
            return await fast_apply_fallback(path, before, edit_request([(old_text, new_text)]), context,
                                             "File edited", error)
        except EditError as exc:
            return ToolResult.failure(str(exc))
        result = await write_and_report(path, before, after, context, "File edited")
        if notes and result.ok:
            result.output += "\n" + "\n".join(notes)
        return result

    async def _edit_lines(self, path: Path, lines: tuple[int, int], new_text: str, context: ToolContext) -> ToolResult:
        """Lines start..end shown to the chat in this version (read, edit excerpt, a failed edit's window)."""
        try:
            before = self._load(path, context)
        except EditError as exc:
            return ToolResult.failure(str(exc))
        key = (context.conversation_id or "", str(path))
        start, end = lines
        if not (1 <= start <= end and _reads(context).lines_seen(context.conversation_id, path, start, end)):
            offered = _windows.get(key)
            if offered is None:
                return ToolResult.failure(f"start_line/end_line work only on lines you were shown in this version of "
                                          f"the file ({start}-{end} were not): read them, or use old_text")
            digest, first, last = offered
            if digest != _digest(before):
                _windows.pop(key, None)
                return ToolResult.failure("the file changed since its numbered window was shown: read it again and use "
                                          "old_text")
            if not first <= start <= end <= last:
                return ToolResult.failure(f"start_line/end_line must be inside the window shown ({first}-{last}), "
                                          "with start_line <= end_line")
        after = replace_lines(before, start, end, new_text)
        if after == before:
            return ToolResult.failure("the new text is identical to those lines: no change")
        result = await write_and_report(path, before, after, context, f"File edited (lines {start}-{end})")
        if result.ok:
            _windows.pop(key, None)                      # the line numbers of the window are no longer the file's
        return result

    async def _fix_rejected(self, path: Path, lines: tuple[int, int] | None, new_text: str,
                            context: ToolContext) -> ToolResult:
        """Lines of the text the syntax guard refused (rejected_edit.py): the file changes only if it now passes."""
        try:
            before = self._load(path, context)
        except EditError as exc:
            return ToolResult.failure(str(exc))
        refused = rejected_edit.kept(context, path, before)
        if refused is None:
            return ToolResult.failure("no refused edit is kept for this file, or the file changed since: use old_text")
        total = len(refused.splitlines())
        if lines is None or not 1 <= lines[0] <= lines[1] <= total:
            return ToolResult.failure(f"fix_rejected needs start_line <= end_line within the refused text (1-{total})")
        return await write_and_report(path, before, replace_lines(refused, lines[0], lines[1], new_text), context,
                                      f"File edited (refused edit corrected, lines {lines[0]}-{lines[1]})")


class MultiEditTool(_EditToolBase):
    name = "multi_edit"
    description, input_schema, annotations = MULTI_EDIT_DESCRIPTION, MULTI_EDIT_SCHEMA, EDIT_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        edits = arguments.get("edits")
        edits = edits if isinstance(edits, list) else []
        parts = []
        for number, edit in enumerate(edits[:MAX_SUMMARY_EDITS], 1):
            edit = edit if isinstance(edit, dict) else {}
            parts.append(msg("Edit {number}:\n--- before ---\n{old}\n--- after ---\n{new}", number=number,
                             old=str(edit.get("old_text", ""))[:600], new=str(edit.get("new_text", ""))[:600]))
        if len(edits) > MAX_SUMMARY_EDITS:
            parts.append(msg("... and {count} more edits", count=len(edits) - MAX_SUMMARY_EDITS))
        return msg("Apply {count} edits to {path}", count=len(edits), path=arguments.get("path")) + \
            ("\n\n" + "\n\n".join(parts) if parts else "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = self._target(arguments, context)
        edits = arguments.get("edits") or []
        if not isinstance(edits, list) or not edits:
            return ToolResult.failure("no edit given (edits)")
        not_found = False
        rescue = near_match.Rescue(context)              # edits applied to the block they almost matched
        action = f"File edited ({len(edits)} edits)"
        tolerant = edit_match.tolerant(context)          # agent.edit_matching (edit_match.py)
        asked = [Replacement(str(e.get("old_text", "")), str(e.get("new_text", "")), bool(e.get("replace_all")))
                 for e in edits if isinstance(e, dict)]
        corrected = await correct_refused(path, asked, tolerant, context) if asked else None
        if corrected is not None:
            return corrected
        notes: list[str] = []
        try:
            after = before = self._load(path, context)
            unchanged = []                               # live 2026-11-17: edit 2 of 3 unchanged refused all three
            for number, edit in enumerate(edits, 1):
                edit = edit if isinstance(edit, dict) else {}
                wanted = Replacement(str(edit.get("old_text", "")), str(edit.get("new_text", "")), bool(edit.get("replace_all")))
                if wanted.old_text and wanted.old_text == wanted.new_text and len(edits) > 1:
                    unchanged.append(number)
                    continue
                try:
                    count = len(notes)
                    after = apply_replacement(after, wanted, tolerant, notes)
                    notes[count:] = [f"edit {number}: {note}" for note in notes[count:]]
                except EditError as exc:
                    not_found = tolerant and isinstance(exc, NotFoundError)
                    near = await rescue.apply(after, wanted, number) if not_found else None
                    if near is None and tolerant:
                        raise EditError(f"edit {number} of {len(edits)}: {exc} (no change applied)") from exc
                    if near is None:                     # exact: the lines shown are those after the edits before
                        numbering = ", line numbers after the edits before it" if number > 1 else ""
                        raise EditError(f"edit {number} of {len(edits)} (no change applied{numbering}): {exc}") from exc
                    after, not_found = near, False
        except EditError as exc:
            if not_found:
                from engine.coding.strategies.fast_apply import edit_request
                pairs = [(str(e.get("old_text", "")), str(e.get("new_text", ""))) for e in edits if isinstance(e, dict)]
                return await fast_apply_fallback(path, before, edit_request(pairs), context, action, str(exc))
            return ToolResult.failure(str(exc))
        if len(unchanged) == len(edits):
            return ToolResult.failure("every edit has old_text identical to new_text: no change")
        result = await rescue.write(path, before, after, action, len(edits))     # near-matched or exact
        if unchanged and result is not None and result.ok:
            listed = ", ".join(str(number) for number in unchanged)
            result.output += f"\n(edit {listed} skipped: its old_text and new_text were identical, nothing to change)"
        if notes and result is not None and result.ok:
            result.output += "\n" + "\n".join(notes)
        return result
