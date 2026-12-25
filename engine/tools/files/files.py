"""
Tools for the file system: listing folders, reading, writing, opening files.
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime
from pathlib import Path

from engine.core.atomic_write import (TextFormat, atomic_write, decode_text, encode_text, encoding_problem, read_text_file,
                                        replace_problem)
from engine.coding.workspace.paths import is_freely_writable, new_path_problem, resolve_code_path
from engine.core.i18n import msg
from engine.core.platform.os_support import open_command, open_target
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import (PATH_SCOPE_READ, Tool, ToolContext, ToolResult, compact_results, path_list,
                                         resolve_target)
from engine.tools.framework.path_repair import missing_path_hint, repair_read_path
from engine.tools.files import document_read, visual_read
from engine.core.service_views import ModelAccess, PermissionsSandbox, SettingsView
from engine.core.platform import spawn
from engine.core.background_tasks import background

MAX_LISTED_ENTRIES = 200
# Paths that may contain secrets: reading them always requires confirmation
SENSITIVE_NAME_PATTERN = re.compile(
    r"(id_rsa|id_ed25519|\.pem$|\.key$|\.p12$|\.pfx$|\.env$|\.netrc|credential|secret|passw|token|\.kdbx$|keyring|wallet)",
    re.IGNORECASE,
)
BINARY_SNIFF_BYTES = 2048
# read_file: default lines and byte cap follow the model context (ds4 agent_read_default_lines)
READ_LINES_SMALL, READ_LINES_MEDIUM, READ_LINES_LARGE = 120, 240, 500
SMALL_CONTEXT_MAX, MEDIUM_CONTEXT_MAX = 8192, 16384
MIN_READ_BYTES = 4096
MAX_READ_LINES = 2000
MAX_MULTI_READ = 8                       # files of one read_file(paths=[...]) call
MULTI_PATH_PARAMETER = {"type": "array", "items": {"type": "string"},
                        "description": "More files to read in the same call, each from line 1 (at most 8 with path)"}


def expand(path: str) -> Path:
    return Path(os.path.expanduser(path.strip())).resolve()


# Project files whose name starts with a dot but that hold no secret: written without the dialog of a hidden file when
# no folder above them is hidden (live 2026-11-21: writing FACE_TAG's .gitignore asked, nobody saw it, it expired)
PROJECT_DOTFILES = frozenset({".gitignore", ".gitattributes", ".gitkeep", ".dockerignore", ".editorconfig",
                              ".prettierrc", ".prettierignore", ".eslintrc", ".eslintignore", ".flake8", ".pylintrc",
                              ".pre-commit-config.yaml", ".python-version", ".nvmrc", ".node-version",
                              ".markdownlint.json", ".clang-format", ".rgignore", ".ignore"})


def _sensitive(path: Path) -> bool:
    parts = path.parts[:-1] if path.name in PROJECT_DOTFILES else path.parts
    hidden = any(part.startswith(".") and part not in {".", ".."} for part in parts)
    return hidden or bool(SENSITIVE_NAME_PATTERN.search(str(path)))


def is_sensitive_path(raw: str | None, context: ToolContext | None = None) -> bool:
    """Hidden folders/files (e.g. ~/.ssh, ~/.config) or typical names of secrets, checked on the path as written AND on
    the real path (a link in the project to ~/.ssh/id_rsa is sensitive). With a context, relative paths are resolved
    like the tools do (against the project / working folder), not against the engine's own folder."""
    if not raw:
        return False
    text = os.path.expanduser(str(raw).strip())
    if context is not None and not os.path.isabs(text):
        base = getattr(context, "code_root", None)
        text = os.path.join(str(base), text) if base is not None else text
    lexical = Path(os.path.abspath(text))
    return _sensitive(lexical) or _sensitive(lexical.resolve())


def is_sensitive_in_folder(path: Path, folder: Path) -> bool:
    """is_sensitive_path for a file found inside a folder the user chose (e.g. an indexed folder), without a tool
    context: only the part below the folder is checked (a folder path that itself contains "token" or a dot-folder does
    not hide all its files); a real path that leaves the folder (a link to ~/.ssh/id_rsa) is checked whole."""
    def below(target: Path, root: Path) -> bool:
        return _sensitive(target.relative_to(root)) if target.is_relative_to(root) else _sensitive(target)

    lexical, root = Path(os.path.abspath(path)), Path(os.path.abspath(folder))
    try:
        return below(lexical, root) or below(lexical.resolve(), root.resolve())
    except OSError:
        return below(lexical, root)


def is_inside(path: Path, folder: Path) -> bool:
    return path.resolve().is_relative_to(folder.resolve())


def sensitive_target(tool: Tool, arguments: dict, context: ToolContext) -> bool:
    """is_sensitive_path on the path as written AND on the (possibly repaired) path the tool will act on."""
    raw = arguments.get(tool.path_arguments[0]) or tool.default_path
    if is_sensitive_path(raw, None if tool.paths_from_process_cwd else context):
        return True
    try:
        return any(is_sensitive_path(str(path)) for path in tool.target_paths(arguments, context))
    except (OSError, ValueError, AttributeError):
        return False


def looks_binary(path: Path) -> bool:
    with path.open("rb") as handle:
        return b"\0" in handle.read(BINARY_SNIFF_BYTES)


UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def is_utf16_text(path: Path) -> bool:
    """A UTF-16 text file with its byte order mark (Notepad "Unicode", PowerShell output): text, not binary."""
    with path.open("rb") as handle:
        return handle.read(2) in UTF16_BOMS


def display_bytes(data: bytes) -> tuple[bytes, str]:
    """The bytes read_file numbers, as UTF-8, and a note naming the file's real encoding ("" = already UTF-8). A legacy
    8-bit file (cp1252, latin-1) is shown with its real characters, the ones edit_file matches, not as U+FFFD."""
    if data[:2] in UTF16_BOMS:
        try:
            return data.decode("utf-16").encode("utf-8"), "[file encoded as UTF-16: shown converted to UTF-8]\n"
        except UnicodeDecodeError:
            return data, ""
    try:
        data.decode("utf-8")
        return data, ""
    except UnicodeDecodeError:
        pass
    text, fmt = decode_text(data)
    if fmt.newline == "\r\n":
        text = text.replace("\n", "\r\n")                  # same line numbering, byte offsets close to the file's
    return text.encode("utf-8"), f"[file encoded as {fmt.encoding}: shown converted to UTF-8]\n"


class ListDirectoryTool(Tool):
    name = "list_directory"
    read_only = True
    path_scope = "file_read"
    default_path = "~"
    repairs_read_paths = True
    group = "files"
    # Relative paths start from the open project (or the working folder), like read_file: "shapes" in a project is
    # <project>/shapes, never a folder next to CarlEgid's own code (the process cwd)
    description = (
        "Lists one folder (not recursive): type, name, size in KB, date; max 200 entries. Name patterns: find_files."
    )
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "default": "~", "description": "Folder"}}}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return sensitive_target(self, arguments, context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw = arguments.get("path") or "~"
        base = self.path_base(context)
        directory, corrected = repair_read_path(raw, resolve_target(raw, base), base, context)
        if not directory.is_dir():
            return ToolResult.failure(f"not a folder: {directory}" + missing_path_hint(raw, directory, base, context))
        try:
            entries = sorted(((entry, entry.is_dir()) for entry in directory.iterdir()),
                             key=lambda item: (not item[1], item[0].name.lower()))
        except OSError as exc:                               # e.g. a folder the user cannot read
            return ToolResult.failure(f"cannot list {directory}: {exc.strerror or exc}")
        lines = []
        compact = compact_results(context) or context.project_root is not None
        for entry, is_dir in entries[:MAX_LISTED_ENTRIES]:
            try:
                stat = entry.stat()
            except OSError:
                continue
            size = "" if is_dir else f"{stat.st_size / 1024:.1f} KB"
            if compact:                                  # code: 90 padded chars per line for a name and a size (G41)
                lines.append(f"{entry.name}/" if is_dir else f"{entry.name}  {size}")
                continue
            kind = "DIR " if is_dir else "FILE"
            lines.append(f"{kind}  {entry.name:<50} {size:>12}  {datetime.fromtimestamp(stat.st_mtime):%Y-%m-%d %H:%M}")
        more = f"\n... and {len(entries) - MAX_LISTED_ENTRIES} more entries" if len(entries) > MAX_LISTED_ENTRIES else ""
        return ToolResult(f"{corrected}{directory}\n" + "\n".join(lines) + more)


def planned_context_tokens(context: ToolContext) -> int:
    """Context window planned for the chat's model (memory planner decision), else the configured num_ctx."""
    services: ModelAccess = context.services
    planner = getattr(services, "memory_planner", None)
    decided = (getattr(planner, "_decisions", None) or {}).get(context.model_name) or {}
    try:
        return int(decided.get("num_ctx") or services.settings.ollama.num_ctx)
    except (AttributeError, TypeError, ValueError):
        return 0


def default_read_lines(context_tokens: int) -> int:
    if 0 < context_tokens <= SMALL_CONTEXT_MAX:
        return READ_LINES_SMALL
    if 0 < context_tokens <= MEDIUM_CONTEXT_MAX:
        return READ_LINES_MEDIUM
    return READ_LINES_LARGE


def read_byte_cap(setting: int, context_tokens: int) -> int:
    """Byte cap of one read: the setting, lowered to about a quarter of the window (~4 bytes per token) when small."""
    cap = max(int(setting or 65536), MIN_READ_BYTES)
    return min(cap, max(context_tokens, MIN_READ_BYTES)) if context_tokens > 0 else cap


def _utf8_cut(data: bytes, limit: int) -> int:
    """Largest cut <= limit (>= 1 when possible) that does not split a UTF-8 character."""
    cut = min(limit, len(data))
    while 0 < cut < len(data) and (data[cut] & 0xC0) == 0x80:
        cut -= 1
    if cut == 0 and data:
        cut = 1
        while cut < len(data) and (data[cut] & 0xC0) == 0x80:
            cut += 1
    return cut


def render_lines(data: bytes, start: int, count: int, byte_offset: int, cap: int) -> tuple[str, int, int, tuple[int, int] | None]:
    """
    Numbered lines from `start` (skipping byte_offset bytes of that line), at most `count` lines and `cap` bytes of
    content. A line longer than the cap is split; its next piece is labelled "N (continued)".
    Returns (text, last line shown, total lines, (line, byte offset) to continue from or None).
    """
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        lines.pop()
    total = len(lines) if data else 0

    def piece_of(number: int, offset: int) -> bytes:
        raw = lines[number - 1]
        return (raw[:-1] if raw.endswith(b"\r") else raw)[offset:]

    return _render(piece_of, start, count, byte_offset, cap, total)


def _render(piece_of, start: int, count: int, byte_offset: int, cap: int,
            total: int) -> tuple[str, int, int, tuple[int, int] | None]:
    """render_lines on a line source: piece_of(line, byte offset) -> the line's bytes from the offset (None = not loaded)."""
    shown: list[str] = []
    used, number, offset, last = 0, start, max(byte_offset, 0), start - 1
    resume = None
    while number <= total and len(shown) < count:
        piece = piece_of(number, offset)
        if piece is None:                                    # beyond what a windowed read loaded (only past the cap)
            resume = (number, offset)
            break
        room = cap - used
        label = f"{number:>5} (continued)  " if offset else f"{number:>5}  "
        if len(piece) > room:
            if shown and (len(piece) <= cap or room < cap // 4):
                resume = (number, offset)                    # next call starts at this line (or this piece)
                break
            cut = _utf8_cut(piece, room)
            shown.append(label + piece[:cut].decode("utf-8", errors="replace"))
            last, resume = number, (number, offset + cut)
            break
        shown.append(label + piece.decode("utf-8", errors="replace"))
        used += len(piece) + 1
        last, number, offset = number, number + 1, 0
    return "\n".join(shown), last, total, resume


def render_window(data, start: int, count: int, byte_offset: int,
                  cap: int) -> tuple[str, int, int, tuple[int, int] | None]:
    """
    render_lines on a buffer that is not copied whole (an mmap of a file larger than the read cap): only the lines
    shown are sliced out (a long line at most cap + 2 bytes), the total is counted in chunks.
    """
    size = len(data)
    chunk = 1 << 20
    total = sum(data[i:i + chunk].count(b"\n") for i in range(0, size, chunk))
    if size and data[size - 1:size] != b"\n":
        total += 1
    position, number = 0, 1
    while number < start and position < size:
        newline = data.find(b"\n", position)
        position = size if newline < 0 else newline + 1
        number += 1
    pieces: dict[int, bytes] = {}
    used, offset = 0, max(byte_offset, 0)
    while number <= total and len(pieces) < count and used <= cap:
        newline = data.find(b"\n", position)
        end = size if newline < 0 else newline
        begin = min(position + offset, end)
        if end - begin <= cap + 2:
            piece = data[begin:end]
            piece = piece[:-1] if piece.endswith(b"\r") else piece
        else:
            piece = data[begin:begin + cap + 2]               # longer than the cap: render_lines cuts it anyway
        pieces[number] = piece
        used += len(piece) + 1
        position, number, offset = end + 1, number + 1, 0
    # _render asks each line once: the first at byte_offset (already applied above), the next ones from byte 0
    return _render(lambda number, _offset: pieces.get(number), start, count, byte_offset, cap, total)


def _map_large(path: Path, cap: int):
    """A read-only mmap of a file larger than the read cap (None: small, or not mappable -> read whole)."""
    import mmap

    try:
        if path.stat().st_size <= cap:
            return None
        with path.open("rb") as handle:
            return mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return None


def read_max_bytes(context: ToolContext) -> int:
    """agent.read_max_bytes, the byte cap of one read before the context window scales it."""
    services: SettingsView = context.services
    return getattr(services.settings.agent, "read_max_bytes", 65536)


LINE_SPAN = re.compile(r"\[?\s*(\d+)\s*(?:,|-|–|:|\.\.)\s*(\d+)\s*\]?")


class ReadFileTool(Tool):
    name = "read_file"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    repairs_read_paths = True
    group = "files"
    description = ("Reads a text file with numbered lines, in pieces for long files (the footer says where to "
                   "continue). Non-UTF-8 text is converted. Images: seen by a vision model, else analyze_image; PDF: "
                   "pages; Office, data: inspect_file. Reading a file allows edit_file / write_file on it. "
                   "Secret-looking paths ask the user first.")
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File (relative: open project, else working folder)"},
            "start_line": {"type": "integer", "default": 1, "description": "First line (1-based)"},
            "max_lines": {"type": "integer", "description": "Lines to show (omitted: 120-500 by context; max 2000)"},
            "byte_offset": {"type": "integer", "default": 0, "description": "As given by a byte-truncated read"},
            "pages": {"type": "string", "description": 'PDF pages, e.g. "1-5"'},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    path_arguments = ("path", "paths")      # every file of a multi-file read goes through the permission checks

    # read_file(paths=[...]) (agent.read_file_multi_path, engine/tools/framework/tool_variants.py): off = the schema above
    multi_path = False

    def set_multi_path(self, on: bool) -> None:
        """Turns the `paths` argument on or off (the schema follows: off = the original one)."""
        self.multi_path = bool(on)
        if not on:
            self.input_schema = type(self).input_schema
            return
        properties = {**type(self).input_schema["properties"], "paths": MULTI_PATH_PARAMETER}
        self.input_schema = {**type(self).input_schema, "properties": properties}

    def choice_words(self, arguments: dict) -> dict:
        """
        A range in start_line ("115,200", "115-200") is the first line and the count it means: refused as "not an
        integer" it was sent again the same way (v2/13, 2026-12-24: three times in a row).
        """
        span = LINE_SPAN.fullmatch(str(arguments.get("start_line") or "").strip())
        if span is None:
            return arguments
        first, last = int(span.group(1)), int(span.group(2))
        if not 1 <= first <= last:
            return arguments
        return {**arguments, "start_line": first, "max_lines": arguments.get("max_lines") or last - first + 1}

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        if sensitive_target(self, arguments, context):
            return True
        return any(is_sensitive_path(raw, context) for raw in path_list(arguments.get("paths")))

    def _paths(self, arguments: dict) -> list[str]:
        """The files of this call: `path`, then the `paths` of a multi-file read (duplicates once, at most the cap)."""
        first = str(arguments.get("path", ""))
        if not self.multi_path:
            return [first]
        result = [first] if first.strip() else []
        for raw in path_list(arguments.get("paths")):
            if raw not in result:
                result.append(raw)
        return result[:MAX_MULTI_READ] or [first]

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        paths = self._paths(arguments)
        if len(paths) == 1:
            single = arguments if paths[0] == str(arguments.get("path", "")) else {**arguments, "path": paths[0]}
            return await self._read_one(single, context)
        # Several files: each from its start (start_line / max_lines / byte_offset only for `path`), the byte cap shared
        tokens = planned_context_tokens(context)
        cap = read_byte_cap(read_max_bytes(context), tokens)
        share = max(MIN_READ_BYTES, cap // len(paths))
        parts, failures, images = [], 0, []
        for index, raw in enumerate(paths):
            own = dict(arguments) if index == 0 and raw == str(arguments.get("path", "")) else {}
            own.update({"path": raw})
            own.pop("paths", None)
            result = await self._read_one(own, context, cap=share)
            failures += not result.ok
            images += result.images or []
            parts.append(f"===== {raw} =====\n" + (result.output if result.ok else f"ERROR: {result.output}"))
        if failures == len(paths):
            return ToolResult.failure("\n\n".join(parts))
        return ToolResult("\n\n".join(parts), images=images or None)

    async def _read_one(self, arguments: dict, context: ToolContext, cap: int | None = None) -> ToolResult:
        raw = str(arguments.get("path", ""))
        base = self.path_base(context)
        path, corrected = repair_read_path(raw, resolve_code_path(raw, context), base, context)
        if not path.is_file():
            hint = missing_path_hint(raw, path, base, context) if not path.exists() else ""
            return ToolResult.failure(f"file does not exist: {path}" + hint)
        tokens = planned_context_tokens(context)
        settings_cap = read_max_bytes(context)
        # An image seen by a vision model, PDF pages (engine/tools/files/visual_read.py); None: read as text
        visual = await visual_read.read_visual(path, arguments, context, tokens, cap or read_byte_cap(settings_cap, tokens))
        if visual is not None:
            return visual
        if document_read.is_document(path):        # Pages, Word, OpenDocument: their text (a read-only view)
            return await document_read.read_document(path, arguments, default_read_lines(tokens), MAX_READ_LINES,
                                                     cap or read_byte_cap(settings_cap, tokens))
        try:
            utf16 = is_utf16_text(path)
            if not utf16 and looks_binary(path):
                return ToolResult.failure(visual_read.binary_message(path))
        except OSError as exc:
            return ToolResult.failure(f"cannot read {path}: {exc.strerror or exc}")
        try:
            start = max(int(arguments.get("start_line") or 1), 1)
            count = min(max(int(arguments.get("max_lines") or default_read_lines(tokens)), 1), MAX_READ_LINES)
            byte_offset = max(int(arguments.get("byte_offset") or 0), 0)
        except (TypeError, ValueError):
            return ToolResult.failure("start_line, max_lines and byte_offset must be integers")
        cap = cap or read_byte_cap(settings_cap, tokens)
        mapped = None if utf16 else _map_large(path, cap)
        note = ""
        services: PermissionsSandbox = context.services
        reads = services.file_reads
        if mapped is None:
            data = path.read_bytes()
            reads.record(context.conversation_id, path, data)
            shown, note = display_bytes(data)
            numbered, last, total, resume = render_lines(shown, start, count, byte_offset, cap)
        else:
            # Larger than the cap: never copied into memory whole (the hash and the window read the mapped pages)
            with mapped:
                reads.record(context.conversation_id, path, mapped)
                numbered, last, total, resume = render_window(mapped, start, count, byte_offset, cap)
        if start > total and total:
            return ToolResult.failure(f"start_line {start} is past the end: the file has {total} lines")
        if not byte_offset:                               # a line cut at the byte limit was not seen
            reads.saw_lines(context.conversation_id, path, start, last if resume is None else min(last, resume[0] - 1))
        footer = f"\n[lines {start}-{last} of {total}]"
        if resume is not None:
            footer += f"\n[Read truncated at byte limit. Continue with start_line={resume[0]}, byte_offset={resume[1]}]"
        elif start <= last < total:
            footer += f"\n[Continue with start_line={last + 1}]"
        return ToolResult(corrected + note + numbered + footer)


class WriteFileTool(Tool):
    name = "write_file"
    path_scope = "file_write"
    group = "files"
    description = (
        "Creates a text file or replaces a whole one (read it first; partial changes: edit_file). Undoable."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File (relative: open project, else working folder)"},
            "content": {"type": "string", "description": "Whole content"},
        },
        "required": ["path", "content"],
    }
    # Replacing a file is undoable: the restore point of the turn keeps the original bytes (checkpoints.py)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        content = str(arguments.get("content", ""))
        return msg("Write the file {path} ({count} characters):\n\n{content}",
                   path=arguments.get("path"), count=len(content), content=content[:3000])

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """In the working folder and in the open project writing is free; elsewhere permission is asked."""
        target = resolve_code_path(str(arguments.get("path", "")), context)
        return (is_sensitive_path(str(arguments.get("path", "")), context) or is_sensitive_path(str(target))
                or not is_freely_writable(target, context))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.checkpoints import record_before_change
        from engine.coding.analysis.edit_lint import after_write_checks

        raw = str(arguments.get("path", "")).strip()
        if not raw:
            return ToolResult.failure("missing path")
        if not resolve_code_path(raw, context).exists() and (problem := new_path_problem(raw, context)):
            return ToolResult.failure(problem)                  # a new file only: an existing one is what it is
        path = resolve_code_path(raw, context)
        if not context.computer_access and not is_freely_writable(path, context):
            return ToolResult.failure("with computer access disabled I can write only in the working folder of the chat")
        from engine.coding.workspace.protected_paths import write_problem
        protected = write_problem(path, context)            # CarlEgid's own folders: never, whatever the permission
        if protected:
            return ToolResult.failure(protected)
        original, original_bytes, fmt = None, None, TextFormat()
        services: PermissionsSandbox = context.services
        if path.is_file():
            # Overwriting an existing file: only if it has been read and not changed since
            # (to change a part of it edit_file is better)
            problem = services.file_reads.problem_before_edit(context.conversation_id, path)
            if problem:
                return ToolResult.failure(f"{problem}. To change a part of it use edit_file")
            problem = replace_problem(path)
            if problem:
                return ToolResult.failure(problem)
            original, fmt, original_bytes = read_text_file(path)     # overwrite keeps line endings and encoding
        content = str(arguments.get("content", ""))
        # "Lazy" content ("# ... existing code ..." placeholders): merged into the original by the apply model, or
        # refused, never written as it is (it would truncate the file) (engine/coding/strategies/fast_apply.py)
        from engine.coding.strategies.fast_apply import find_lazy_markers, lazy_refusal, merge_edit, merged_note, sketch_request
        markers = find_lazy_markers(content, original, path)
        fast_model = ""
        if markers:
            from engine.tools.files.edit_match import tolerant    # exact: a sketch is refused, never merged
            merged = (await merge_edit(context, path, original, sketch_request(content))
                      if original is not None and tolerant(context) else None)
            if merged is None:
                return ToolResult.failure(lazy_refusal(markers, self.name))
            content, fast_model = merged
        from engine.tools.files import masked_text
        problem = encoding_problem(content, fmt, path) or masked_text.problem(content, original)
        if problem:
            return ToolResult.failure(lazy_refusal(markers, self.name) if fast_model else problem)
        from engine.coding.workspace.edit_guard import guard_async
        from engine.tools.files import rejected_edit
        refusal = await guard_async(path, original, content, context)   # edit-time syntax guard
        if refusal:
            if fast_model:
                return ToolResult.failure(lazy_refusal(markers, self.name))
            hint = rejected_edit.keep(context, path, original, content)      # a small edit_file corrects it
            return ToolResult.failure(refusal.replace("The edit was not applied", "The file was not written") + hint)
        data = encode_text(content, fmt)
        record_before_change(context, path, original_bytes)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            atomic_write(path, data)
        except OSError as exc:
            return ToolResult.failure(str(exc))
        services.file_reads.record(context.conversation_id, path, data)
        rejected_edit.forget(context, path)
        checks = await after_write_checks(context, path, original, content)   # formatter, diagnostics, project lint
        content = checks.after
        verb = "File overwritten" if original is not None else "File created"
        from engine.coding.repo_index import after_write    # repository index update + "search before writing" note
        index_note = await after_write(context, path, original, content)
        from engine.coding.workspace.scratch import run_hint
        result = ToolResult((merged_note(fast_model, "sketch") if fast_model else "")
                            + f"{verb}: {path} ({content.count(chr(10)) + 1} lines)\n{checks.text}{index_note}"
                            + run_hint(path, context), files=[path])
        if fast_model:
            from engine.tools.files.edit import unified_diff
            result.output += "\n" + unified_diff(original or "", content, path.name)
            result.fast_applied = fast_model                 # the content itself was a sketch (edit statistics)
        result.edit_texts = (path, original, content)    # read by the model-gap assists (engine/coding/assist)
        return result


class OpenPathTool(Tool):
    name = "open_path"
    group = "computer"
    # The file or folder opened on the desktop is subject to the user's folder rules (URLs are not paths)
    path_scope = PATH_SCOPE_READ
    path_arguments = ("target",)
    paths_from_process_cwd = True                       # run() expands the target like the shell (expand)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        if str(arguments.get("target") or "").strip().startswith(("http://", "https://")):
            return []
        return super().target_paths(arguments, context)
    description = "Opens a file, folder or URL in its default desktop app (to read it: read_file)."
    input_schema = {"type": "object",
                    "properties": {"target": {"type": "string", "description": "URL, absolute or ~/ path"}},
                    "required": ["target"]}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Open on the desktop: {target}", target=arguments.get("target"))

    def permission_plan(self, arguments: dict, context: ToolContext):
        from engine.tools.desktop.control import _chat_desktop     # desktop_agent.enabled: the chat's chip decides
        return desk.open_permission_plan(context) if (desk := _chat_desktop(context)) else None

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        target = str(arguments.get("target", "")).strip()
        if not target:
            return ToolResult.failure("nothing to open")
        if not target.startswith(("http://", "https://")):
            target = str(expand(target))
            if not Path(target).exists():                   # the desktop opener would fail silently
                return ToolResult.failure(f"does not exist: {target}")
        from engine.tools.desktop.control import _chat_desktop     # off: None, open as before (chat_desktop.open_path)
        if desk := _chat_desktop(context):
            return await desk.open_path(target, context, lambda: self._open(target))
        return await self._open(target)

    async def _open(self, target: str) -> ToolResult:
        command = open_command(target)          # xdg-open on Linux, open on macOS; None on Windows
        if command is None:
            try:
                open_target(target)             # Windows: os.startfile, the associated application
            except OSError as exc:
                return ToolResult.failure(f"cannot open {target}: {exc}")
            return ToolResult(f"Opened: {target}")
        opener = await spawn.start(*command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        background.spawn(opener.wait(), name="opener reaped")   # nobody waits for it: reaped, never a zombie
        return ToolResult(f"Opened: {target}")
