"""
An edit that does not apply to the file as it is, and what can still be done with it without a new answer of the model.

  correct_refused(...)      it corrects the text the syntax guard refused for this file (rejected_edit.py), or goes on
                            with a file whose write_file was cut at the output limit (cut_text.py)
  fast_apply_fallback(...)  the local apply model merges it (engine/coding/strategies/fast_apply.py)

Both write through the same guards as any edit (edit.write_and_report). edit.py imports them, so its functions are
imported inside.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.workspace.paths import is_freely_writable
from engine.core.atomic_write import read_text_file
from engine.tools.files import cut_text, rejected_edit
from engine.tools.framework.base import ToolContext, ToolResult

if TYPE_CHECKING:
    from engine.tools.files.edit import Replacement


async def fast_apply_fallback(path: Path, before: str, request, context: ToolContext, action: str,
                              error: str) -> ToolResult:
    """
    The exact edit failed: the local apply model (engine/coding/strategies/fast_apply.py) merges the intended edit into the file,
    then the normal write path runs (syntax guard, restore point, diagnostics). Any doubt: the original error.
    """
    from engine.coding.strategies.fast_apply import merge_edit, merged_note
    from engine.tools.files.edit import write_and_report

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
    from engine.tools.files.edit import EditError, apply_replacement, write_and_report

    try:
        before = read_text_file(path)[0] if path.is_file() else None
    except OSError:
        return None
    if (cut := rejected_edit.cut_kept(context, path, before)) is not None and \
            (result := await _continue_cut(path, before, cut, edits, tolerant, context)) is not None:
        return result
    refused = rejected_edit.kept(context, path, before)
    if refused is None or (before is None and path.exists()):
        return None
    if not context.computer_access and not is_freely_writable(path, context):
        return None                                        # _load refuses it with its reason
    if before is not None and _applied(before, edits, tolerant, path.name) is not None:
        return None
    after = _applied(refused, edits, tolerant, path.name)
    if after is None:
        if before is not None:
            return None                                    # not there either: the file's own error says more
        try:
            apply_replacement(refused, edits[0], tolerant, name=path.name)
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


async def _continue_cut(path: Path, before: str | None, cut: str, edits: list[Replacement], tolerant: bool,
                        context: ToolContext) -> ToolResult | None:
    """
    The edit that goes on from the end of a cut write_file (cut_text.py): the joined text is written like any write.
    Another edit of the kept part changes it there: it is not the whole file yet, so it is not written. None = an edit
    of the file itself, or of nothing.
    """
    from engine.tools.files import masked_text
    from engine.tools.files.edit import write_and_report

    if (before is None and path.exists()) or not (context.computer_access or is_freely_writable(path, context)):
        return None
    joined = cut_text.continued(cut, edits[0].old_text, edits[0].new_text) if len(edits) == 1 else None
    if joined is None:
        if before is not None and _applied(before, edits, tolerant, path.name) is not None:
            return None
        after = _applied(cut, edits, tolerant, path.name)
        if after is None:
            return None
        rejected_edit.keep_cut(context, path, before, after)
        return ToolResult.failure(f"Your edit was applied to the kept first part of {path.name}, which is still NOT "
                                  f"written: it is not the whole file yet. {cut_text.go_on(path.name, after)}")
    after, seam = joined
    if before is None:                                     # as a write_file of the whole text: same checks
        from engine.tools.files.files import WriteFileTool
        result = await WriteFileTool().run({"path": str(path), "content": after}, context)
    else:
        problem = masked_text.problem(after, before) or cut_text.unfinished(context, path, before, after)
        result = ToolResult.failure(problem) if problem else await write_and_report(
            path, before, after, context, "File edited (the cut write_file completed)")
    if result.ok:
        result.output = f"(your text was added after the kept first part of {path.name})\n{result.output}{seam}"
    return result


def _applied(content: str, edits: list[Replacement], tolerant: bool, name: str) -> str | None:
    """content after the edits, None when one of them does not apply."""
    from engine.tools.files.edit import EditError, apply_replacement

    try:
        for edit in edits:
            content = apply_replacement(content, edit, tolerant, name=name)
    except EditError:
        return None
    return content


__all__ = ["correct_refused", "fast_apply_fallback"]
