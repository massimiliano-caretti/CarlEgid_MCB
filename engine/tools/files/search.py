"""
Search in code and files (read-only, no permissions needed except on sensitive paths such as ~/.ssh, as read_file).

  search_code  searches for a regular expression in the files (ripgrep; Python as a fallback, search_fallback.py)
               with lines around (the same or 'before,after'), a glob or a ripgrep file type, multiline patterns,
               hidden files on request, pages of results (offset / limit) and three answer modes:
               matching lines, only the files, counts per file; mode "semantic" (or a question in words that
               matches nothing literally): code by meaning from the embeddings of the repository index
               (engine/coding/repo_index/semantic.py) fused by RRF with the files matching the words; without a
               built semantic index it degrades to the word search
  find_files   finds files by name with a glob pattern (e.g. "**/*.py", "src/**/test_*.js"),
               most recent first

Searches skip dependencies, caches and build folders (see coding/paths.py) and hidden files unless hidden=true
(which asks first, as read_file on a dotfile; .git internals stay skipped).
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sys
from pathlib import Path

from engine.core import foreign_dirs
from engine.core.platform import spawn
from engine.coding.workspace.paths import IGNORED_DIRS, display_path, resolve_code_path
from engine.coding.repo_index import semantic as _semantic
from engine.tools.files.search_fallback import FILE_TYPES, SearchOptions, python_search, unknown_type_problem
from engine.tools.files.search_foreign import ripgrep_lines
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.path_repair import missing_path_hint, repair_read_path
from engine.core.service_views import SettingsView

# --------------------------------------------------------------------------- #
# Limits and the structured results' schemas
# --------------------------------------------------------------------------- #

MAX_MATCH_LINES = 120
MAX_PAGE_LINES = 400                # the largest `limit`
MAX_CONTEXT_LINES = 5               # context_lines as one number
MAX_SIDE_LINES = 20                 # context_lines as 'before,after'
VCS_DIRS = (".git", ".hg", ".svn")  # excluded again after the caller's glob when hidden files are searched
FILE_TYPE_NAME = re.compile(r"^[A-Za-z0-9_+-]{1,32}$")
MAX_FILES_LISTED = 200
MAX_FILES_COLLECTED = 5000          # find_files stops collecting after this many matches
SEARCH_TIMEOUT_S = 60

logger = logging.getLogger(__name__)

# The structured results (MCP structuredContent, AR-8): the hits as records; the text is what the model reads
SEARCH_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "root": {"type": "string", "description": "The folder or file searched"},
        "mode": {"type": "string", "description": "content, files, count, semantic (by meaning), words (the "
                                                  "semantic search without its index)"},
        "total": {"type": "integer", "description": "Result lines found (content: with context lines), or hits"},
        "matches": {"type": "array", "description": "The hits shown, in order", "items": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative to root"},
                "line": {"type": "integer"},
                "end_line": {"type": "integer"},
                "text": {"type": "string"},
                "count": {"type": "integer", "description": "count / words: matching lines in the file"},
                "name": {"type": "string", "description": "semantic: the symbol"},
                "score": {"type": "number", "description": "semantic: similarity"},
                "sources": {"type": "string", "description": "semantic: meaning, words, meaning + words"}},
            "required": ["path"]}},
    },
    "required": ["root", "mode", "total", "matches"],
}
FIND_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "root": {"type": "string"},
        "pattern": {"type": "string"},
        "total": {"type": "integer", "description": "Files found (collection stops after 5000)"},
        "over_limit": {"type": "boolean", "description": "More than 5000 files matched"},
        "files": {"type": "array", "items": {"type": "string"}, "description": "Relative to root, newest first"},
    },
    "required": ["root", "pattern", "total", "files"],
}


# --------------------------------------------------------------------------- #
# search_code
# --------------------------------------------------------------------------- #

def ripgrep_executable() -> str | None:
    bundled = Path(sys.executable).parent / "rg"
    return str(bundled) if bundled.exists() else shutil.which("rg")


class SearchCodeTool(Tool):
    name = "search_code"
    read_only = True
    path_scope = "file_read"
    default_path = "."
    repairs_read_paths = True
    group = "files"
    description = (
        "Searches files for a regex (ripgrep syntax): where a function, variable or error message is defined or used. "
        "Returns file:line:text (max 120 lines), file names or counts; skips dependency, build, hidden and ignored "
        "folders. A question in words searches by meaning. Before reading files at random; by name: find_files."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regex (escape ( [ . literally)"},
            "path": {"type": "string", "default": ".", "description": "Folder or file"},
            "glob": {"type": "string", "description": "e.g. '*.py', 'src/**'"},
            "ignore_case": {"type": "boolean", "description": "Case-insensitive"},
            "context_lines": {"type": "integer", "default": 0, "description": "Around each match, clamped 0-5"},
            "mode": {"type": "string", "default": "content",
                     "description": "content, files, count, semantic; others: content"},
            "options": {"type": "string", "description": "e.g. 'multiline hidden type=py before=2 after=4 offset=120'"},
        },
        "required": ["pattern"],
    }
    output_schema = SEARCH_OUTPUT_SCHEMA
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """Searching ~/.ssh, a .env file, or the dotfiles (hidden) prints their lines: the confirmation of read_file."""
        from engine.tools.files.files import sensitive_target
        return _flag(with_options(arguments).get("hidden")) or sensitive_target(
            self, {"path": str(arguments.get("path") or "").strip() or None}, context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        pattern = str(arguments.get("pattern", ""))
        if not pattern:
            return ToolResult.failure("empty pattern")
        raw = str(arguments.get("path") or ".")
        root, corrected = repair_read_path(raw, resolve_code_path(raw, context), self.path_base(context), context)
        if not root.exists():
            return ToolResult.failure(f"path does not exist: {root}"
                                      + missing_path_hint(raw, root, self.path_base(context), context))
        result = await self._search(pattern, root, arguments, context)
        if corrected:
            result.output = corrected + result.output
        return result

    async def _search(self, pattern: str, root: Path, arguments: dict, context: ToolContext) -> ToolResult:
        glob = (arguments.get("glob") or "").strip() or None
        requested = arguments.get("mode")
        mode = requested if requested in ("files", "count") else "content"
        ignore_case = bool(arguments.get("ignore_case"))
        _schedule_semantic_index(context)
        if requested == "semantic":
            return await semantic_search(pattern, root, glob, context)

        arguments = with_options(arguments)                 # the compact `options` string, then the named arguments
        offset = _whole(arguments.get("offset"), 0, 0, 10**9)
        limit = _whole(arguments.get("limit"), MAX_MATCH_LINES, 1, MAX_PAGE_LINES)
        paged = arguments.get("offset") is not None or arguments.get("limit") is not None
        before, after = context_sides(arguments.get("context_lines"))
        file_type = str(arguments.get("type") or "").strip().lower() or None
        options = SearchOptions(before=before, after=after, multiline=_flag(arguments.get("multiline")),
                                file_type=file_type, hidden=_flag(arguments.get("hidden")),
                                collect=max(2 * MAX_MATCH_LINES, offset + limit))
        lines, error = await run_search(pattern, root, glob, ignore_case, mode, options=options)
        if error:
            return ToolResult.failure(error)
        if not lines:
            if mode == "content" and _semantic.looks_natural(pattern):
                # a question written in words found no literal match: search by meaning (degrades to the words)
                return await semantic_search(pattern, root, glob, context)
            return ToolResult(f"No results for '{pattern}' in {display_path(root, context)}.",
                              structured=_record(root, mode, 0, []))
        shortened = _relative_lines(lines, root)
        if paged:
            header, shown, more = _page(shortened, offset, limit, display_path(root, context))
        else:                                              # no offset / limit: the answer of before paging, unchanged
            shown = shortened[:MAX_MATCH_LINES]
            more = f"\n... {len(shortened) - MAX_MATCH_LINES} more results: narrow the search" if len(shortened) > MAX_MATCH_LINES else ""
            header = f"Results in {display_path(root, context)} ({len(shortened)} lines):"
        services: SettingsView = context.services
        return ToolResult(truncate(header + "\n" + "\n".join(shown) + more, services.settings.agent.max_tool_output_chars),
                          structured=_record(root, mode, len(shortened), _parse_lines(shown, root, mode)))


# --------------------------------------------------------------------------- #
# Arguments: lines around, flags, pages
# --------------------------------------------------------------------------- #

def _flag(value) -> bool:
    """A boolean argument (a model may write "true")."""
    return value is True or str(value).strip().lower() in ("true", "1", "yes")


def with_options(arguments: dict) -> dict:
    """
    The arguments with search_code's `options` string spread out ("multiline hidden type=py before=2 after=4
    offset=120 limit=200"): one short schema property for every option a small model rarely needs; a named argument
    of the same option (an older client, a larger model) wins. Unknown words are ignored.
    """
    raw = str(arguments.get("options") or "").replace(",", " ").split()
    if not raw:
        return arguments
    found: dict = {}
    for word in raw:
        key, _, value = word.partition("=")
        key = key.strip().lower()
        if key in ("multiline", "hidden") and not value:
            found[key] = True
        elif key in ("type", "offset", "limit") and value:
            found[key] = value
        elif key in ("before", "after") and value:
            found[key] = value
    if "before" in found or "after" in found:
        found["context_lines"] = f"{found.pop('before', 0)},{found.pop('after', 0)}"
    return {**found, **{k: v for k, v in arguments.items() if k != "options"}}


def _whole(value, default: int, low: int, high: int) -> int:
    """An integer argument clamped to [low, high]; the default for a missing or unreadable one."""
    try:
        number = default if value is None or value == "" else int(value)
    except (TypeError, ValueError):
        number = default
    return min(max(number, low), high)


def context_sides(value) -> tuple[int, int]:
    """
    (lines before, lines after) of context_lines: one number around each match (clamped 0-5, as always), or
    "before,after" ("2,10", "0,5", up to 20 each); anything unreadable is 0.
    """
    if isinstance(value, str) and "," in value:
        first, _, second = value.partition(",")
        return _whole(first.strip(), 0, 0, MAX_SIDE_LINES), _whole(second.strip(), 0, 0, MAX_SIDE_LINES)
    around = _whole(value.strip() if isinstance(value, str) else value, 0, 0, MAX_CONTEXT_LINES)   # 2.5 -> 2
    return around, around


def _page(lines: list[str], offset: int, limit: int, where: str) -> tuple[str, list[str], str]:
    """(header, shown lines, trailer) of one page of the results: the trailer names the offset of the next page."""
    shown = lines[offset:offset + limit]
    if not shown:
        return f"Results in {where} ({len(lines)} lines): none from offset {offset}.", [], ""
    end = offset + len(shown)
    left = len(lines) - end
    more = f"\n... {left} more: call again with offset={end}" if left > 0 else ""
    return f"Results in {where} ({len(lines)} lines, {offset + 1}-{end} shown):", shown, more


# --------------------------------------------------------------------------- #
# Result lines as records
# --------------------------------------------------------------------------- #

def _record(root: Path, mode: str, total: int, matches: list[dict]) -> dict:
    return {"root": str(root), "mode": mode, "total": total, "matches": matches}


def _parse_lines(lines: list[str], root: Path, mode: str) -> list[dict]:
    """
    The shown output lines as records: "path" (files), "path:count" (count), "path:line:text" (content; context lines
    "path-line-text" and the "--" separators are not hits; split_match). A single file searched: ripgrep leaves its
    name out ("line:text", "count"), and every record names the file.
    """
    single = root.is_file()
    base = root.parent if single else root
    records: list[dict] = []
    for line in lines:
        if mode == "files":
            records.append({"path": root.name if single else line})
            continue
        if mode == "count":
            path, _, count = line.rpartition(":")
            if count.isdigit() and (path or single):
                records.append({"path": root.name if single else path, "count": int(count)})
            continue
        bare = LINE_ONLY.match(line) if single else None
        if bare is not None:
            records.append({"path": root.name, "line": int(bare.group(1)), "text": bare.group(2)})
            continue
        match = split_match(line, base)
        if match is not None:
            records.append({"path": root.name if single else match[0], "line": match[1], "text": match[2]})
    return records


def split_match(line: str, base: Path) -> tuple[str, int, str] | None:
    """
    (path, line number, text) of a "path:line:text" result line, None for anything else. A path may hold
    ":<digits>:" itself, so the split is the first one naming an existing file under base (the first one at all when
    none does).
    """
    splits = list(MATCH_SPLIT.finditer(line))
    chosen = next((split for split in splits if (base / line[:split.start()]).is_file()), splits[0] if splits else None)
    if chosen is None or chosen.start() == 0:
        return None
    return line[:chosen.start()], int(chosen.group(1)), line[chosen.end():]


def _relative_lines(lines: list[str], root: Path) -> list[str]:
    prefix = f"{root}/" if root.is_dir() else ""
    return [line[len(prefix):] if prefix and line.startswith(prefix) else line for line in lines]


# --------------------------------------------------------------------------- #
# The text search: one ripgrep run, the Python fallback without it
# --------------------------------------------------------------------------- #

async def run_search(pattern: str, root: Path, glob: str | None, ignore_case: bool, mode: str,
                     context_lines: int = 0, options: SearchOptions | None = None) -> tuple[list[str], str | None]:
    """
    (output lines "path:line:text" / "path" / "path:count", error) of a text search (ripgrep, Python fallback).
    options (search_fallback.SearchOptions) holds everything beyond the pattern; without it context_lines lines
    around each match. One ripgrep run whatever the options.
    """
    options = options or SearchOptions(before=context_lines, after=context_lines)
    ripgrep = ripgrep_executable()
    if options.file_type and not FILE_TYPE_NAME.match(options.file_type):
        return [], unknown_type_problem(options.file_type, ripgrep is not None)
    if ripgrep:
        command = _ripgrep_command(ripgrep, pattern, root, glob, ignore_case, mode, options)
        process = await spawn.start(*command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            output, errors = await asyncio.wait_for(process.communicate(), timeout=SEARCH_TIMEOUT_S)
        except asyncio.TimeoutError:
            await _stop(process)
            return [], "the search is taking too long: narrow the folder or use glob"
        except BaseException:                            # the turn was stopped: ripgrep must not keep scanning
            await _stop(process)
            raise
        if process.returncode == 2:
            problem = errors.decode(errors="replace")
            if options.file_type and "unrecognized file type" in problem:
                return [], unknown_type_problem(options.file_type, True)
            return [], f"invalid expression: {problem[:300]}"
        lines = ripgrep_lines(output.decode(errors="replace"), mode, root)   # without foreign folders
        blocks = (options.before or options.after) and mode not in ("files", "count")
        return (lines if blocks else _by_path(lines, str(root))), None
    if options.file_type and options.file_type not in FILE_TYPES:
        return [], unknown_type_problem(options.file_type, False)
    flags = (re.IGNORECASE if ignore_case else 0) | (re.DOTALL | re.MULTILINE if options.multiline else 0)
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        return [], f"invalid expression: {exc}"
    return await asyncio.to_thread(python_search, root, regex, glob, mode, options), None


def _ripgrep_command(ripgrep: str, pattern: str, root: Path, glob: str | None, ignore_case: bool, mode: str,
                     options: SearchOptions) -> list[str]:
    """The ripgrep command line: without options, the one of before them, flag for flag."""
    command = [ripgrep, "--no-heading", "--line-number", "--color", "never", "--max-columns", "300", "--null",
               "--max-filesize", "2M", *[f"--glob=!{d}" for d in sorted(IGNORED_DIRS)]]
    if ignore_case:
        command.append("--ignore-case")
    if options.multiline:
        command += ["--multiline", "--multiline-dotall"]
    if options.file_type:
        command.append(f"--type={options.file_type}")
    if glob:
        command.append(f"--glob={glob}")
    if options.hidden:                       # a later glob wins in ripgrep: '*' would bring .git back otherwise
        command += ["--hidden", *[f"--glob=!{d}" for d in VCS_DIRS]]
    if mode == "files":
        command.append("--files-with-matches")
    elif mode == "count":
        command.append("--count")
    elif options.before == options.after and options.before:
        command += ["--context", str(options.before), "--sort", "path"]   # blocks: ripgrep's own (serial) order
    elif options.before or options.after:
        command += ["--before-context", str(options.before), "--after-context", str(options.after), "--sort", "path"]
    return command + ["--regexp", pattern, str(root)]


def _by_path(lines: list[str], root: str) -> list[str]:
    """
    ripgrep searches files in parallel, so the ORDER of the files changes from run to run (a model then sees other
    first hits, and the prompt cache breaks). Stable sort by path: the lines of one file keep their order.
    """
    def path_of(line: str) -> str:
        colon = line.find(":", len(root))           # the first ":" after the root: a Windows drive's is inside it
        return line if colon < 0 else line[:colon]
    return sorted(lines, key=path_of)


async def _stop(process: asyncio.subprocess.Process) -> None:
    """Kills a search process and reaps it (no zombie ripgrep), also when the caller is being cancelled."""
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:                       # it ended in the meantime
            pass
    await asyncio.shield(process.wait())


def _schedule_semantic_index(context: ToolContext) -> None:
    """The semantic index of the open project is built in the background (residency permitting)."""
    try:
        _semantic.schedule(context.services, getattr(context, "project_root", None))
    except Exception as exc:                               # a help: never a reason to fail the search
        logger.debug("Semantic index not scheduled: %s", exc)


# --------------------------------------------------------------------------- #
# Search by meaning (semantic mode)
# --------------------------------------------------------------------------- #

MATCH_SPLIT = re.compile(r":(\d+):")
LINE_ONLY = re.compile(r"^(\d+):(.*)$")
SEMANTIC_RESULTS = 15


def _text_ranking(lines: list[str], root: Path) -> dict[str, tuple[int, int, str]]:
    """path -> (matching lines, first line number, first line text) of "path:line:text" output."""
    files: dict[str, tuple[int, int, str]] = {}
    base = root if root.is_dir() else root.parent
    for line in lines:
        match = split_match(line, base)
        if match is None:
            continue
        path, number, text = match
        count, first, first_text = files.get(path, (0, number, text))
        files[path] = (count + 1, first, first_text)
    return files


async def semantic_search(pattern: str, root: Path, glob: str | None, context: ToolContext) -> ToolResult:
    """
    Natural-language search: code chunks similar in meaning (embeddings of the repository index) fused by RRF with
    the files matching the words of the query (ripgrep). Without a usable semantic index: the word search alone.
    """
    from fnmatch import fnmatch

    from engine.coding.repo_index.retrieval import query_words

    words = query_words(pattern)[:12] or re.findall(r"\w{3,}", pattern)[:12]
    text_lines: list[str] = []
    if words:
        regex = r"\b(?:" + "|".join(re.escape(word) for word in words) + ")"
        text_lines, _ = await run_search(regex, root, glob, True, "content", 0)
    text_files = _text_ranking(_relative_lines(text_lines, root), root)
    text_order = sorted(text_files, key=lambda path: (-text_files[path][0], path))
    project = getattr(context, "project_root", None)
    under = ""
    hits = None
    if project is not None and root.is_dir():
        try:
            under = root.resolve().relative_to(Path(project).resolve()).as_posix()
            hits = await _semantic.query(context.services, project, pattern, limit=40, under=under)
        except ValueError:
            hits = None                                    # a folder outside the project: words only
    where = display_path(root, context)
    services: SettingsView = context.services
    limit = services.settings.agent.max_tool_output_chars
    if hits is None:
        if not text_order:
            return ToolResult(f"No results for '{pattern}' in {where} (the semantic code index is not available: "
                              "search for an identifier or a regular expression).",
                              structured=_record(root, "words", 0, []))
        body = [f"{path}:{text_files[path][1]}: {text_files[path][2].strip()[:160]}  ({text_files[path][0]} matching lines)"
                for path in text_order[:SEMANTIC_RESULTS]]
        matches = [{"path": path, "line": text_files[path][1], "text": text_files[path][2].strip()[:160],
                    "count": text_files[path][0]} for path in text_order[:SEMANTIC_RESULTS]]
        return ToolResult(truncate(f"Semantic code index not available yet: files matching the words of the query in "
                                   f"{where}:\n" + "\n".join(body), limit),
                          structured=_record(root, "words", len(text_order), matches))
    prefix = f"{under}/" if under and under != "." else ""
    shown_hits = []
    for hit in hits:
        relative = hit.path[len(prefix):] if prefix and hit.path.startswith(prefix) else hit.path
        if glob and not (fnmatch(relative, glob) or fnmatch(Path(relative).name, glob)):
            continue
        shown_hits.append((relative, hit))
    best_hit = {}
    for relative, hit in shown_hits:
        best_hit.setdefault(relative, hit)
    semantic_keys = [(relative, hit.start) for relative, hit in shown_hits]
    text_keys = [(path, best_hit[path].start) if path in best_hit else (path, 0) for path in text_order]
    fused = _semantic.rrf(semantic_keys, text_keys)[:SEMANTIC_RESULTS]
    by_key = {(relative, hit.start): hit for relative, hit in shown_hits}
    in_text = set(text_keys)
    lines_out, matches = [], []
    for key, _ in fused:
        path, _start = key
        hit = by_key.get(key)
        sources = "meaning + words" if hit is not None and key in in_text else ("meaning" if hit is not None else "words")
        if hit is not None:
            label = f" {hit.name}" if hit.name else ""
            snippet = _first_code_line(root, path, hit.start, hit.end)
            lines_out.append(f"{path}:{hit.start}-{hit.end}{label}  [{sources}, similarity {hit.score:.2f}]"
                             + (f"\n    {snippet}" if snippet else ""))
            matches.append({"path": path, "line": int(hit.start), "end_line": int(hit.end), "text": snippet,
                            "name": str(hit.name or ""), "score": round(float(hit.score), 4), "sources": sources})
        else:
            count, first, text = text_files[path]
            lines_out.append(f"{path}:{first}: {text.strip()[:160]}  [{sources}, {count} matching lines]")
            matches.append({"path": path, "line": first, "text": text.strip()[:160], "count": count,
                            "sources": sources})
    if not lines_out:
        return ToolResult(f"No results for '{pattern}' in {where}.", structured=_record(root, "semantic", 0, []))
    header = f"Code related to '{pattern}' in {where} (by meaning, fused with word matches):"
    return ToolResult(truncate(header + "\n" + "\n".join(lines_out), limit),
                      structured=_record(root, "semantic", len(matches), matches))


def _first_code_line(root: Path, relative: str, start: int, end: int) -> str:
    try:
        lines = (root / relative).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for number in range(max(start, 1), min(end, len(lines)) + 1):
        text = lines[number - 1].strip()
        if text and not text.startswith(("#", "//", "/*", "*", "@")):
            return text[:160]
    return ""


# --------------------------------------------------------------------------- #
# find_files
# --------------------------------------------------------------------------- #

def _patterns_of(pattern: str) -> list[str]:
    """Several patterns written in one string, by spaces or commas; one pattern when a piece is not one by itself."""
    pieces = [piece for piece in re.split(r"[\s,]+", pattern) if piece]
    if len(pieces) < 2 or "{" in pattern or not all(re.search(r"[*?/]|\.\w+$", piece) for piece in pieces):
        return [pattern]                                   # "My notes*.txt" is a name with a space
    return pieces


class FindFilesTool(Tool):
    name = "find_files"
    read_only = True
    path_scope = "file_read"
    default_path = "."
    repairs_read_paths = True
    group = "files"
    description = (
        "Finds files by glob under a folder, newest first (max 200; '*.py' alone: top folder only), skipping "
        "dependency, build and hidden folders. Text inside: search_code."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "default": "**/*", "description": "e.g. '**/*.py'"},
            "path": {"type": "string", "default": ".", "description": "Folder"},
            "hidden": {"type": "boolean", "description": "Dot folders too (no .git)"},
        },
    }
    output_schema = FIND_OUTPUT_SCHEMA
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw = str(arguments.get("path") or ".")
        base = self.path_base(context)
        root, corrected = repair_read_path(raw, resolve_code_path(raw, context), base, context)
        if not root.is_dir():
            hint = missing_path_hint(raw, root, base, context) if not root.exists() else ""
            return ToolResult.failure(f"not a folder: {root}" + hint)
        pattern = str(arguments.get("pattern") or "**/*").strip()
        hidden = _flag(arguments.get("hidden"))

        def skipped(part: str) -> bool:                    # IGNORED_DIRS (.git among them) even with hidden
            return part in IGNORED_DIRS or (part.startswith(".") and not hidden)

        def collect(patterns: list[str]) -> list[Path]:
            found, inside = [], foreign_dirs.checker(root)        # never inside a foreign folder (foreign_dirs.py)
            for path in dict.fromkeys(path for one in patterns for path in root.glob(one)):
                relative = path.relative_to(root).parts
                if path.is_file() and not any(skipped(part) for part in relative[:-1]) and not inside(relative):
                    found.append(path)
                if len(found) > MAX_FILES_COLLECTED:
                    break
            return sorted(found, key=_mtime, reverse=True)

        try:
            several = _patterns_of(pattern)                # "**/*.ini **/*.toml": every one of them
            files = await asyncio.to_thread(collect, several)
        except (ValueError, NotImplementedError) as exc:
            return ToolResult.failure(f"invalid pattern: {exc}")
        if not files:
            return ToolResult(f"{corrected}No file matches '{pattern}' in {root}.",
                              structured={"root": str(root), "pattern": pattern, "total": 0, "over_limit": False,
                                          "files": []})
        shown = [str(p.relative_to(root)) for p in files[:MAX_FILES_LISTED]]
        listing = "\n".join(shown)
        more = f"\n... and {len(files) - MAX_FILES_LISTED} more files" if len(files) > MAX_FILES_LISTED else ""
        count = f"over {MAX_FILES_COLLECTED}" if len(files) > MAX_FILES_COLLECTED else str(len(files))
        return ToolResult(f"{corrected}{count} files in {root}:\n{listing}{more}",
                          structured={"root": str(root), "pattern": pattern, "total": len(files),
                                      "over_limit": len(files) > MAX_FILES_COLLECTED, "files": shown})


def _mtime(path: Path) -> float:
    """Modification time for the most-recent-first order (0 for a file deleted meanwhile)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
