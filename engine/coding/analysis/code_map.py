"""
Code structure: symbols of a file and compact map of a project.

  file_symbols(path)       classes, functions and methods with line and signature
                           (Python with ast; other languages with tree-sitter)
  repo_map(root, request)  map of the project within a character budget: first
                           the files mentioned in the request, then the recently
                           modified ones and those most imported by the others. It shows
                           the model where things are without opening dozens of files
                           (like Aider's "repo map")

When the repository index (engine/coding/repo_index) is ready the map is ranked by semantic impact instead:
definitions of the symbols named in the request, their callers / callees, related tests and files changed together
with them, plus centrality (importers), recency and git churn; without the index (still building, disabled) the
keyword / recency ranking below is used.
"""

from __future__ import annotations

import ast
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core.service_views import EditorWork
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

MAX_FILES_SCANNED = 3000
MAX_FILE_BYTES = 400_000
REPO_MAP_CHARS = 5000
MAP_SYMBOLS = 25            # symbols of one file shown at most
PAGERANK_POINTS = 8.0       # score of the top file by personalized PageRank (sqrt-scaled below it)
FOCUS_POINTS = 6.0          # file of the turn (edited earlier in the chat, open in the editor)
MAX_FOCUS_FILES = 20
INDEX_WAIT_S = 3.0          # first map of a project: wait this long for the index (small projects finish), else legacy

# grammar names of analysis/tree_sitter_grammars.py ("csharp", not the legacy "c_sharp") (review 2026-10-29)
TREE_SITTER_LANGUAGES = {
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".go": "go", ".rs": "rust", ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
    ".rb": "ruby", ".php": "php", ".cs": "csharp", ".kt": "kotlin", ".swift": "swift", ".r": "r",
}
# tree-sitter nodes that define symbols (common to the main languages)
DEFINITION_NODES = {
    "function_declaration": "function", "function_definition": "function", "method_definition": "method",
    "method_declaration": "method", "class_declaration": "class", "class_definition": "class", "interface_declaration": "interface",
    "struct_item": "struct", "enum_item": "enum", "impl_item": "impl", "function_item": "function", "trait_item": "trait",
    "type_declaration": "type", "struct_specifier": "struct", "enum_declaration": "enum", "lexical_declaration": "const",
}
SOURCE_SUFFIXES = {".py", *TREE_SITTER_LANGUAGES}


@dataclass
class Symbol:
    kind: str
    name: str
    line: int
    signature: str
    depth: int = 0           # 0 = file level, 1 = inside a class


# --------------------------------------------------------------------------- #
# Symbols of a file
# --------------------------------------------------------------------------- #

def _python_symbols(source: str) -> list[Symbol]:
    symbols: list[Symbol] = []

    def signature(node) -> str:
        arguments = ast.unparse(node.args) if hasattr(node, "args") else ""
        returns = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""
        prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
        return f"{prefix} {node.name}({arguments}){returns}"

    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(Symbol("function", node.name, node.lineno, signature(node)))
        elif isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            symbols.append(Symbol("class", node.name, node.lineno, f"class {node.name}({bases})" if bases else f"class {node.name}"))
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append(Symbol("method", child.name, child.lineno, signature(child), depth=1))
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets):
            value = ast.unparse(node.value)
            symbols.append(Symbol("const", node.targets[0].id, node.lineno,
                                  f"{node.targets[0].id} = {value[:60]}{'...' if len(value) > 60 else ''}"))
    return symbols


def _tree_sitter_symbols(source: bytes, language: str) -> list[Symbol]:
    from engine.coding.analysis import tree_sitter_grammars

    tree = tree_sitter_grammars.parse(language, source)        # local grammars only (never a download)
    if tree is None:
        return []
    lines = source.decode(errors="replace").splitlines()
    symbols: list[Symbol] = []

    def visit(node, depth: int) -> None:
        kind = DEFINITION_NODES.get(node.type)
        if kind:
            name_node = node.child_by_field_name("name")
            if name_node is None and node.type == "lexical_declaration":   # const f = () => ...
                declarator = next((c for c in node.children if c.type == "variable_declarator"), None)
                value = declarator.child_by_field_name("value") if declarator else None
                if value is None or value.type not in ("arrow_function", "function", "function_expression"):
                    return
                name_node, kind = declarator.child_by_field_name("name"), "function"
            if name_node is not None:
                row = node.start_point[0]
                symbols.append(Symbol(kind, name_node.text.decode(errors="replace"), row + 1,
                                      lines[row].strip()[:120] if row < len(lines) else "", min(depth, 1)))
                depth += 1
        if depth <= 2:
            for child in node.children:
                visit(child, depth)

    visit(tree.root_node, 0)
    return symbols


# Least recently used first; bounded relative to one map's scan, so two or three projects open in a long-running
# engine keep their symbols while files of projects no longer used are dropped (before: grew without limit)
SYMBOL_CACHE_FILES = 3 * MAX_FILES_SCANNED
_symbol_cache: OrderedDict[Path, tuple[float, list[Symbol]]] = OrderedDict()
_symbol_cache_lock = threading.Lock()            # file_symbols also runs in worker threads (code_intel_tools)


def file_symbols(path: Path) -> list[Symbol]:
    """Symbols of the file (empty list when the language is not supported or the file cannot be parsed)."""
    try:
        stat = path.stat()
        with _symbol_cache_lock:
            cached = _symbol_cache.get(path)
            if cached and cached[0] == stat.st_mtime:
                _symbol_cache.move_to_end(path)
                return cached[1]
        if stat.st_size > MAX_FILE_BYTES:
            symbols = []
        elif path.suffix == ".py":
            symbols = _python_symbols(path.read_text(encoding="utf-8", errors="replace"))
        else:
            language = TREE_SITTER_LANGUAGES.get(path.suffix.lower())
            symbols = _tree_sitter_symbols(path.read_bytes(), language) if language else []
    except (SyntaxError, ValueError, OSError, LookupError):
        return []
    with _symbol_cache_lock:
        _symbol_cache[path] = (stat.st_mtime, symbols)
        _symbol_cache.move_to_end(path)
        while len(_symbol_cache) > SYMBOL_CACHE_FILES:
            _symbol_cache.popitem(last=False)
    return symbols


def format_symbols(symbols: list[Symbol], with_lines: bool = True) -> str:
    return "\n".join(f"{'    ' * (s.depth + 1)}{s.signature}" + (f"  [line {s.line}]" if with_lines else "") for s in symbols)


# --------------------------------------------------------------------------- #
# Project map
# --------------------------------------------------------------------------- #

_map_cache: dict[str, tuple[float, list[Path], dict[Path, int]]] = {}
MAP_CACHE_S = 60


def source_files(root: Path) -> list[Path]:
    """
    Source files of the project (at most MAX_FILES_SCANNED). Ignored and hidden folders are pruned while walking: a
    node_modules or .git is never listed at all (rglob walked every file inside them before filtering).
    """
    files: list[Path] = []
    for folder, dirnames, filenames in foreign_dirs.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if Path(name).suffix.lower() in SOURCE_SUFFIXES:
                path = Path(folder) / name
                if path.is_file():
                    files.append(path)
                    if len(files) >= MAX_FILES_SCANNED:
                        return files
    return files


def _import_counts(root: Path, files: list[Path]) -> dict[Path, int]:
    """How many times each file is imported by the others (an estimate of its centrality)."""
    stems = {}
    for path in files:
        stems.setdefault(path.stem, []).append(path)
    counts: dict[Path, int] = {path: 0 for path in files}
    pattern = re.compile(r"(?:from|import)\s+([\w.]+)|require\(['\"]([^'\"]+)['\"]\)|from\s+['\"]([^'\"]+)['\"]")
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:60_000]
        except OSError:
            continue
        for match in pattern.finditer(text):
            target = next(g for g in match.groups() if g)
            for stem in {target.split(".")[-1], Path(target).stem}:
                for candidate in stems.get(stem, []):
                    if candidate != path:
                        counts[candidate] += 1
    return counts


def _relative_focus(root: Path, focus_files: list[str] | None) -> set[str]:
    """Files of the turn as project-relative posix paths (absolute paths outside the project dropped)."""
    relative = set()
    for raw in focus_files or []:
        path = Path(str(raw))
        if path.is_absolute():
            try:
                path = path.resolve().relative_to(root.resolve())
            except (ValueError, OSError):
                continue
        text = path.as_posix()
        relative.add(text[2:] if text.startswith("./") else text)
    return relative


def _indexed_repo_map(root: Path, request: str, budget_chars: int, focus_files: list[str] | None = None) -> str | None:
    """Repo map ranked with the repository index; None when the index is not available (legacy map then)."""
    try:
        from engine.coding.repo_index import ready_index, related
        index = ready_index(root, wait_s=INDEX_WAIT_S)
        if index is None:
            return None
        files = index.query("SELECT id, path, mtime, is_test, churn FROM files")
        if not files:
            return None
        centrality = {row[0]: row[1] for row in index.query(
            "SELECT target_file_id, COUNT(DISTINCT file_id) FROM imports WHERE target_file_id IS NOT NULL "
            "AND target_file_id != file_id GROUP BY target_file_id")}
        impact = related(index, query=request, hops=1, limit=80).file_scores() if request.strip() else {}
    except Exception as exc:                                   # the map is a help: never break the turn
        logger.debug("Indexed repo map not available: %s", exc)
        return None
    focus = _relative_focus(root, focus_files)
    try:                                                       # personalized PageRank over the symbol graph
        from engine.coding.repo_index.pagerank import file_ranks
        ranks, symbol_ranks = file_ranks(index, request, sorted(focus))
    except Exception as exc:
        logger.debug("PageRank of the repo map not computed (importer counts used): %s", exc)
        ranks, symbol_ranks = {}, {}
    words = {w.lower() for w in re.findall(r"[A-Za-z_][\w]{2,}", request)}
    compact_words = {w.replace("_", "") for w in words}
    lowered = request.lower()
    now = time.time()

    def score(row) -> float:
        path = row["path"]
        name = path.rsplit("/", 1)[-1].lower()
        stem = name.rsplit(".", 1)[0]
        mentioned = 10 if name in lowered or stem in words or stem.replace("_", "") in compact_words else 0
        recent = 3 if now - (row["mtime"] or 0) < 7 * 86400 else 0
        central = (PAGERANK_POINTS * ranks.get(path, 0.0) ** 0.5 if ranks
                   else min(centrality.get(row["id"], 0), 10) * 0.5)
        return (mentioned + (FOCUS_POINTS if path in focus else 0) + min(impact.get(path, 0.0), 12.0) + recent + central
                + min(row["churn"] or 0, 20) * 0.05 - (2 if row["is_test"] else 0) - path.count("/") * 0.2)

    lines, used = [], 0
    for row in sorted(files, key=lambda r: (-score(r), r["path"])):
        symbols = []
        for symbol in index.query("SELECT id, name, kind, container, signature, line FROM symbols WHERE file_id = ? "
                                  "ORDER BY line", (row["id"],)):
            container = symbol["container"] or ""
            if container and symbol["kind"] not in ("method",):
                continue                                       # nested helpers stay out of the map
            if words and container and symbol["name"].lower() not in words:
                continue                                       # members only when the request names them
            symbols.append((symbol, f"{'    ' * (2 if container else 1)}{symbol['signature'] or symbol['name']}"))
        if len(symbols) > MAP_SYMBOLS and symbol_ranks:        # a big file: its most referenced symbols, in line order
            kept = sorted(symbols, key=lambda item: -symbol_ranks.get(item[0]["id"], 0.0))[:MAP_SYMBOLS]
            symbols = sorted(kept, key=lambda item: item[0]["line"] or 0)
        symbols = [text for _, text in symbols]
        block = f"{row['path']}\n" + "\n".join(symbols[:MAP_SYMBOLS]) if symbols else row["path"]
        if used + len(block) > budget_chars:
            lines.append(f"... and more files ({len(files)} in total): use find_related / find_files / search_code")
            break
        lines.append(block)
        used += len(block) + 1
    return "## Project map (main files and symbols; the most relevant first)\n" + "\n".join(lines)


def repo_map(root: Path, request: str = "", budget_chars: int = REPO_MAP_CHARS,
             focus_files: list[str] | None = None) -> str:
    """
    Compact map of the project, with the most relevant files first. focus_files: files of the turn (edited earlier in
    the chat, open in the editor...) the ranking is personalized towards.
    """
    indexed = _indexed_repo_map(Path(root), request, budget_chars, focus_files)
    if indexed is not None:
        return indexed
    key = str(root)
    cached = _map_cache.get(key)
    if cached and time.time() - cached[0] < MAP_CACHE_S:
        files, counts = cached[1], cached[2]
    else:
        files = source_files(root)
        counts = _import_counts(root, files)
        _map_cache[key] = (time.time(), files, counts)
    if not files:
        return ""
    words = {w.lower() for w in re.findall(r"[A-Za-z_][\w]{2,}", request)}
    compact_words = {w.replace("_", "") for w in words}
    focus = _relative_focus(Path(root), focus_files)

    def score(path: Path) -> float:
        relative = str(path.relative_to(root)).lower()
        stem = path.stem.lower()
        mentioned = 10 if path.name.lower() in request.lower() or stem in words or stem.replace("_", "") in compact_words else 0
        if not mentioned and any(s.name.lower() in words for s in file_symbols(path)):
            mentioned = 8                                     # the request mentions a class/function of the file
        try:
            recent = 3 if time.time() - path.stat().st_mtime < 7 * 86400 else 0
        except OSError:                                       # deleted since the cached listing (up to MAP_CACHE_S)
            recent = 0
        is_test = -2 if "test" in path.name.lower() else 0
        focused = FOCUS_POINTS if path.relative_to(root).as_posix() in focus else 0
        return mentioned + focused + recent + min(counts.get(path, 0), 10) * 0.5 + is_test - relative.count("/") * 0.2

    lines, used = [], 0
    for path in sorted(files, key=score, reverse=True):
        symbols = file_symbols(path)
        if words:   # symbols mentioned in the request: always visible; the others only at file level
            symbols = [s for s in symbols if s.depth == 0 or s.name.lower() in words]
        block = f"{path.relative_to(root)}\n{format_symbols(symbols[:25], with_lines=False)}" if symbols else str(path.relative_to(root))
        if used + len(block) > budget_chars:
            lines.append(f"... and more files ({len(files)} in total): use find_files / search_code")
            break
        lines.append(block)
        used += len(block) + 1
    return "## Project map (main files and symbols; the most relevant first)\n" + "\n".join(lines)


def turn_focus_files(services: EditorWork, conversation_id: str, user_id: str | None = None, restricted: bool = False) -> list[str]:
    """
    Files the repo map is personalized towards at the start of a turn: the files changed earlier in the chat (the
    automatic "Code state" of the working memory) and, for the owner, the active / open files of the editor and the
    files of its diagnostics. Never raises.
    """
    files: list[str] = []
    try:
        from engine.coding.turn.work_state import split_code_state
        _, state = split_code_state(services.working_memory.get(conversation_id) or "")
        files += re.findall(r"^- file: (.+)$", state, re.MULTILINE)
    except Exception as exc:
        logger.debug("Code state not read for the repo map: %s", exc)
    if not restricted:
        try:
            editor = services.editor.current(user_id)
            if editor is not None:
                files += [editor.file] if editor.file else []
                files += list(editor.open_files or [])[:8]
                files += [str(d.get("file")) for d in (editor.diagnostics or [])[:8]
                          if isinstance(d, dict) and d.get("file")]
        except Exception as exc:
            logger.debug("Editor context not read for the repo map: %s", exc)
    return list(dict.fromkeys(f.strip() for f in files if f and f.strip()))[:MAX_FOCUS_FILES]
