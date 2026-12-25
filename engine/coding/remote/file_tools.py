"""
The file tools of a remote chat: read_file, write_file, edit_file, multi_edit, list_directory, find_files and
search_code with their usual arguments, acting on the remote folder (workspace.py) instead of this computer.

The rules of the local tools hold, translated: paths relative to the remote root and never outside it, secret-looking
paths ask first (tools.py requires_confirmation), an edit needs a read of the file as it is now, exact unique
matches (engine/tools/files/edit.py apply_replacement), the edit-time syntax guard, line endings and encoding kept,
"... existing code ..." sketches refused, and the original kept as a restore point before every change (snapshots.py;
a file larger than remote_workspace.snapshot_file_bytes is not changed by these tools, so every change can be undone).
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

from engine.coding.remote.snapshots import for_chat, turn_token
from engine.coding.remote.workspace import RemoteOpError, RemoteWorkspace
from engine.tools.framework.base import ToolContext, ToolResult, path_list

MAX_MULTI_READ = 8
BINARY_SNIFF = 2048


def file_cap(workspace: RemoteWorkspace) -> int:
    return max(4096, int(getattr(workspace.settings, "snapshot_file_bytes", 2_000_000) or 2_000_000))


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

async def read_file(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    raws = [str(arguments.get("path") or "")] + [raw for raw in path_list(arguments.get("paths"))
                                                 if raw != arguments.get("path")]
    raws = [raw for raw in raws if raw.strip()][:MAX_MULTI_READ]
    if not raws:
        return ToolResult.failure("missing path")
    if len(raws) == 1:
        return await _read_one(workspace, arguments, raws[0], context)
    parts, failures = [], 0
    for index, raw in enumerate(raws):
        result = await _read_one(workspace, arguments if index == 0 else {}, raw, context)
        failures += not result.ok
        parts.append(f"===== {raw} =====\n" + (result.output if result.ok else f"ERROR: {result.output}"))
    return ToolResult("\n\n".join(parts), ok=failures < len(raws))


async def _read_one(workspace: RemoteWorkspace, arguments: dict, raw: str, context: ToolContext) -> ToolResult:
    from engine.tools.files.files import (MAX_READ_LINES, default_read_lines, display_bytes, planned_context_tokens,
                                          read_byte_cap, read_max_bytes, render_lines)

    path = workspace.path(raw)
    data, size = await workspace.read(path, file_cap(workspace))
    if b"\0" in data[:BINARY_SNIFF] and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return ToolResult.failure(f"{workspace.shown(path)} is a binary file: read_file shows text only")
    tokens = planned_context_tokens(context)
    try:
        start = max(int(arguments.get("start_line") or 1), 1)
        count = min(max(int(arguments.get("max_lines") or default_read_lines(tokens)), 1), MAX_READ_LINES)
        byte_offset = max(int(arguments.get("byte_offset") or 0), 0)
    except (TypeError, ValueError):
        return ToolResult.failure("start_line, max_lines and byte_offset must be integers")
    shown, note = display_bytes(data)
    numbered, last, total, resume = render_lines(shown, start, count, byte_offset,
                                                 read_byte_cap(read_max_bytes(context), tokens))
    if start > total and total:
        return ToolResult.failure(f"start_line {start} is past the end: the file has {total} lines")
    footer = f"\n[lines {start}-{last} of {total}]"
    if size > len(data):
        footer += f"\n[Remote file of {size} bytes: only its first {len(data)} bytes can be read]"
    if resume is not None:
        footer += f"\n[Read truncated at byte limit. Continue with start_line={resume[0]}, byte_offset={resume[1]}]"
    elif start <= last < total:
        footer += f"\n[Continue with start_line={last + 1}]"
    return ToolResult(f"{workspace.address.target}:{path}\n" + note + numbered + footer)


async def list_directory(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    from engine.coding.remote.workspace import MAX_LISTED

    path = workspace.path(arguments.get("path"))
    entries = await workspace.listing(path)
    lines = [f"{entry.name}/" if entry.is_dir else f"{entry.name}  {entry.size / 1024:.1f} KB"
             for entry in entries[:MAX_LISTED]]
    more = f"\n... and {len(entries) - MAX_LISTED} more entries" if len(entries) > MAX_LISTED else ""
    return ToolResult(f"{workspace.address.target}:{path}\n" + "\n".join(lines) + more)


async def find_files(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    path = workspace.path(arguments.get("path"))
    pattern = str(arguments.get("pattern") or "**/*")
    found, more = await workspace.find(path, pattern, bool(arguments.get("hidden")))
    if not found:
        return ToolResult(f"No files matching '{pattern}' in {workspace.address.target}:{path}.")
    return ToolResult(f"{workspace.address.target}:{path}\n" + "\n".join(found)
                      + ("\n... more files: narrow the pattern" if more else ""))


async def search_code(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    from engine.coding.remote.workspace import MAX_GREP_LINES

    pattern = str(arguments.get("pattern") or "")
    if not pattern:
        return ToolResult.failure("empty pattern")
    path = workspace.path(arguments.get("path"))
    mode = str(arguments.get("mode") or "content")
    mode = mode if mode in ("content", "files", "count") else "content"      # semantic needs a local index
    try:
        context_lines = min(max(int(arguments.get("context_lines") or 0), 0), 5)
    except (TypeError, ValueError):
        context_lines = 0
    lines = await workspace.grep(pattern, path, str(arguments.get("glob") or "").strip(),
                                 bool(arguments.get("ignore_case")), context_lines, mode)
    where = f"{workspace.address.target}:{path}"
    if not lines:
        return ToolResult(f"No results for '{pattern}' in {where}.")
    more = "\n... more results: narrow the pattern or the path" if len(lines) > MAX_GREP_LINES else ""
    return ToolResult(f"{where}\n" + "\n".join(lines[:MAX_GREP_LINES]) + more)


# --------------------------------------------------------------------------- #
# Writing (every change keeps the original in the chat's remote restore point)
# --------------------------------------------------------------------------- #

async def _current(workspace: RemoteWorkspace, path: str) -> bytes | None:
    """The file's bytes now (None = it does not exist); RemoteOpError for a folder or a file too large to undo."""
    kind = await workspace.exists(path)
    if kind == "":
        return None
    if kind != "file":
        raise RemoteOpError(f"{workspace.shown(path)} is not a regular file")
    remembered = workspace.seen.get(path)
    data, size = await workspace.read(path, file_cap(workspace))
    if remembered is None:
        workspace.seen.pop(path, None)               # fetched to compare, not read by the model
    else:
        workspace.seen[path] = remembered
    if size > len(data):
        raise RemoteOpError(f"{workspace.shown(path)} is larger than {file_cap(workspace)} bytes: the edit tools do "
                            "not change it (no restore point could be kept)")
    return data


async def _store(workspace: RemoteWorkspace, path: str, before: bytes | None, after: bytes,
                 context: ToolContext) -> None:
    snapshots = for_chat(context.services, context.conversation_id)
    snapshots.save(turn_token(context.services, context.conversation_id), workspace.address.url, path, before)
    await workspace.write(path, after)


async def _guarded(path: str, before: str | None, after: str, context: ToolContext) -> str | None:
    from engine.coding.workspace.edit_guard import guard_async

    return await guard_async(Path(PurePosixPath(path).name), before, after, context)


async def write_file(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    from engine.coding.strategies.fast_apply import find_lazy_markers, lazy_refusal
    from engine.core.atomic_write import TextFormat, decode_text, encode_text

    if not str(arguments.get("path") or "").strip():
        return ToolResult.failure("missing path")
    path = workspace.path(arguments.get("path"))
    before = await _current(workspace, path)
    original, fmt = (None, TextFormat()) if before is None else decode_text(before)
    if before is not None and (problem := workspace.edit_problem(path, before)):
        return ToolResult.failure(f"{problem}. To change a part of it use edit_file")
    content = str(arguments.get("content", ""))
    markers = find_lazy_markers(content, original, path)
    if markers:
        return ToolResult.failure(lazy_refusal(markers, "write_file"))
    refusal = await _guarded(path, original, content, context)
    if refusal:
        return ToolResult.failure(refusal.replace("The edit was not applied", "The file was not written"))
    try:
        data = encode_text(content, fmt)
    except UnicodeEncodeError as exc:
        return ToolResult.failure(f"the content does not fit the file's encoding ({fmt.encoding}): {exc.reason}")
    await _store(workspace, path, before, data, context)
    verb = "File overwritten" if before is not None else "File created"
    return ToolResult(f"{verb} on {workspace.address.target}: {path} ({content.count(chr(10)) + 1} lines). "
                      "undo_changes reverts it.")


async def edit_file(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    edits = [{"old_text": arguments.get("old_text"), "new_text": arguments.get("new_text"),
              "replace_all": arguments.get("replace_all")}]
    return await _edit(workspace, arguments, edits, context)


async def multi_edit(workspace: RemoteWorkspace, arguments: dict, context: ToolContext) -> ToolResult:
    edits = arguments.get("edits")
    if not isinstance(edits, list) or not edits or not all(isinstance(item, dict) for item in edits):
        return ToolResult.failure("edits must be a non-empty list of {old_text, new_text} objects")
    return await _edit(workspace, arguments, edits, context)


async def _edit(workspace: RemoteWorkspace, arguments: dict, edits: list[dict], context: ToolContext) -> ToolResult:
    from engine.core.atomic_write import decode_text, encode_text
    from engine.tools.files.edit import EditError, Replacement, apply_replacement, edit_excerpt, replace_lines

    path = workspace.path(arguments.get("path"))
    before = await _current(workspace, path)
    if before is None:
        return ToolResult.failure(f"{workspace.shown(path)} does not exist on the remote host: create it with write_file")
    if problem := workspace.edit_problem(path, before):
        return ToolResult.failure(problem)
    original, fmt = decode_text(before)
    content = original
    notes: list[str] = []
    try:
        if arguments.get("start_line") and arguments.get("end_line") and len(edits) == 1:
            start, end = int(arguments["start_line"]), int(arguments["end_line"])
            if not 1 <= start <= end <= len(content.splitlines()):
                return ToolResult.failure(f"lines {start}-{end} are not in the file")
            content = replace_lines(content, start, end, str(edits[0].get("new_text") or ""))
        else:
            for index, item in enumerate(edits, 1):
                try:
                    content = apply_replacement(content, Replacement(str(item.get("old_text") or ""),
                                                                     str(item.get("new_text") or ""),
                                                                     bool(item.get("replace_all"))),
                                                notes=notes, name=PurePosixPath(path).name)
                except EditError as exc:
                    prefix = f"edit {index} of {len(edits)}: " if len(edits) > 1 else ""
                    return ToolResult.failure(f"{prefix}{exc}. Nothing was changed.")
    except (TypeError, ValueError) as exc:
        return ToolResult.failure(f"invalid arguments: {exc}")
    refusal = await _guarded(path, original, content, context)
    if refusal:
        return ToolResult.failure(refusal)
    await _store(workspace, path, before, encode_text(content, fmt), context)
    excerpt = edit_excerpt(original, content, PurePosixPath(path).name)
    return ToolResult(f"Edited on {workspace.address.target}: {path}\n{excerpt}" + "".join(f"\n{note}" for note in notes))


HANDLERS: dict[str, Any] = {"read_file": read_file, "list_directory": list_directory, "find_files": find_files,
                            "search_code": search_code, "write_file": write_file, "edit_file": edit_file,
                            "multi_edit": multi_edit}
