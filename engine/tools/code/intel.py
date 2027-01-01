"""
Tools to understand code without reading all of it.

  file_outline     structure of a file or a folder: classes, functions, methods
                   with signature and line number (then read_file only on the useful lines);
                   ast / tree-sitter, language server document symbols for the other languages
  code_navigation  definition, references, hover (type / signature), workspace symbols, callers /
                   callees (call hierarchy) and diagnostics of a file. Precision chain: language
                   server (engine/coding/lsp) when installed -> jedi (Python) -> whole-word text
                   search; every answer says its source ("lsp (server)", "jedi", "ast", "text") and a
                   fallback also says why no server answered (missing, off, failing: lsp_note.py)
  lookup_api       REAL signature and documentation of a function/class of an installed
                   Python library (avoids inventing parameters and methods)
"""

from __future__ import annotations

import asyncio
import logging
import re
import textwrap
from pathlib import Path

from engine.coding.analysis.code_map import file_symbols, format_symbols, source_files
from engine.coding.analysis.diagnostics import diagnose_file, nothing_found
from engine.coding.workspace.paths import display_path, resolve_code_path
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.code.lsp_note import manager_of, server_note
from engine.tools.code.intel_schemas import CODE_NAVIGATION, EDITOR_CONTEXT, FILE_OUTLINE, LOOKUP_API, NAV_ACTIONS
from engine.core.service_views import EditorAccess, SettingsView

logger = logging.getLogger(__name__)

MAX_OUTLINE_FILES = 40
MAX_REFERENCES = 60
LOOKUP_TIMEOUT_S = 60

# Script run in the agent's Python environment (where the libraries it uses are installed), through the shared
# runner of the API cards (engine/coding/assist/api_cards.run_json_script: the chat's sandbox, or restricted to the
# standard library and packages installed outside the project). stdin: {"name": dotted}; one JSON object out.
LOOKUP_SCRIPT = textwrap.dedent('''
    import importlib, inspect, json, os, sys
    OUT = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def emit(record):
        OUT.write(json.dumps(record) + "\\n")
        OUT.flush()

    def blocked(exc):
        while exc is not None:
            if type(exc).__name__ == "ImportBlocked":
                return True
            exc = exc.__cause__ or exc.__context__
        return False

    def main():
        name = str(json.loads(sys.stdin.read() or "{}").get("name", ""))
        parts = name.split(".")
        obj, module = None, None
        for i in range(len(parts), 0, -1):
            try:
                module = importlib.import_module(".".join(parts[:i]))
            except Exception as exc:
                if blocked(exc):
                    return {"error": f"{name}: not imported (no isolated sandbox available: only the standard "
                                     "library and packages installed outside the project can be inspected)"}
                continue
            obj = module
            try:
                for attr in parts[i:]:
                    obj = getattr(obj, attr)
            except AttributeError as exc:
                return {"error": f"{exc}"}
            break
        if obj is None:
            return {"error": f"module not found: {parts[0]} (install it with install_package)"}
        info = {"name": name, "type": type(obj).__name__}
        try:
            info["signature"] = str(inspect.signature(obj))
        except (TypeError, ValueError):
            pass
        info["doc"] = (inspect.getdoc(obj) or "")[:3500]
        try:
            info["file"] = inspect.getsourcefile(obj)
        except TypeError:
            pass
        version = getattr(sys.modules.get(parts[0]), "__version__", None)
        if version:
            info["version"] = str(version)
        if inspect.ismodule(obj) or inspect.isclass(obj):
            members = [m for m in dir(obj) if not m.startswith("_")]
            info["members"] = members[:80]
        return info

    try:
        emit(main())
    except BaseException as exc:
        emit({"error": f"{type(exc).__name__}: {exc}"[:400]})
''')


class FileOutlineTool(Tool):
    name = "file_outline"
    read_only = True
    path_scope = "file_read"
    default_path = "."
    group = "files"
    description, input_schema, annotations = FILE_OUTLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        target = resolve_code_path(str(arguments.get("path") or "."), context)
        if target.is_file():
            symbols = await asyncio.to_thread(file_symbols, target)
            lines = target.read_text(encoding="utf-8", errors="replace").count("\n") + 1
            if symbols:
                source = "ast" if target.suffix == ".py" else "tree-sitter"
                return ToolResult(f"{display_path(target, context)} ({lines} lines) [source: {source}]\n{format_symbols(symbols)}")
            outline = await _lsp_outline(target, context)        # languages the parsers do not cover
            if outline:
                return ToolResult(f"{display_path(target, context)} ({lines} lines) {outline}")
            return ToolResult(f"{display_path(target, context)}: no symbols found (unsupported language or file "
                              "without functions/classes). Use read_file.")
        if not target.is_dir():
            return ToolResult.failure(f"path not found: {target}")
        files = await asyncio.to_thread(source_files, target)
        blocks = []
        for path in sorted(files)[:MAX_OUTLINE_FILES]:
            symbols = [s for s in await asyncio.to_thread(file_symbols, path) if s.depth == 0]
            blocks.append(f"{path.relative_to(target)}\n{format_symbols(symbols)}" if symbols else str(path.relative_to(target)))
        more = f"\n... and {len(files) - MAX_OUTLINE_FILES} more files" if len(files) > MAX_OUTLINE_FILES else ""
        text = "\n".join(blocks) + more if blocks else "No code files in the folder."
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


def lsp_allowed(context: ToolContext) -> bool:
    """Language servers are local programs that read (and sometimes build) the project: owner with computer access only."""
    return bool(context.computer_access and not context.restricted)


def project_root_for(path: Path, context: ToolContext) -> Path:
    """Root the language server is started on: the open project (or chat folder) containing the path, else its folder."""
    base = context.code_root.resolve()
    resolved = path.resolve()
    if resolved == base or resolved.is_relative_to(base):
        return base
    return resolved if resolved.is_dir() else resolved.parent


async def client_for(path_or_root: Path, context: ToolContext, language: str | None = None):
    """(client, language) for a file or a project (dominant language with an installed server), or (None, language)."""
    if not lsp_allowed(context):
        return None, language
    from engine.coding.lsp import lsp_for

    manager = manager_of(context)
    root = project_root_for(path_or_root, context)
    if language is None and path_or_root.is_file():
        language = lsp_language_for_path(path_or_root)
    if language is None:
        from engine.coding.lsp.servers import detect_languages
        counts = await asyncio.to_thread(detect_languages, root, manager.custom)
        for candidate, _ in sorted(counts.items(), key=lambda item: -item[1]):
            if manager.available(root, candidate):
                language = candidate
                break
    if not language:
        return None, None
    await _trust_project_server(root, language, context, manager)
    services: SettingsView = context.services
    return await lsp_for(root, language, settings=services.settings), language


async def _trust_project_server(root: Path, language: str, context: ToolContext, manager) -> None:
    """
    A server that would come from inside a cloned/downloaded project asks the user once (see
    engine/coding/workspace/project_trust.py); the manager then uses it only when allowed (else PATH or none).
    """
    from engine.coding.workspace import project_trust
    from engine.coding.lsp.servers import find_server

    services: SettingsView = context.services
    if manager.running(root, language) is not None or project_trust.local_tools_allowed(root, services.settings):
        return
    found = await asyncio.to_thread(find_server, language, root, manager.custom)
    if found is not None and project_trust.is_project_local(found[1][0], root):
        await project_trust.ensure_local_tools(context, root, found[1][0])


def lsp_language_for_path(path: Path) -> str | None:
    from engine.coding.lsp import language_for_path
    return language_for_path(path)


async def _lsp_outline(path: Path, context: ToolContext) -> str:
    from engine.coding.lsp import LspError

    client, _ = await client_for(path, context)
    if client is None or not client.supports("documentSymbol"):
        return ""
    try:
        symbols = await client.document_symbols(path)
    except LspError:
        return ""
    if not symbols:
        return ""
    lines = [f"{'    ' * (min(s.depth, 3) + 1)}{s.kind} {s.name}{(' ' + s.detail) if s.detail else ''}  [line {s.line}]"
             for s in symbols[:300]]
    return f"[source: lsp ({client.name})]\n" + "\n".join(lines)


SOURCE_NOTES = {"lsp": "precise", "jedi": "precise for Python", "ast": "precise, this file only",
                "text": "whole-word text search: may include unrelated names", "linter": "linter"}


class CodeNavigationTool(Tool):
    name = "code_navigation"
    read_only = True
    path_scope = "file_read"
    default_path = "."
    group = "files"
    description, input_schema, annotations = CODE_NAVIGATION

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "definition")
        if action not in NAV_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: use one of {', '.join(NAV_ACTIONS)}")
        symbol = str(arguments.get("symbol") or "").strip()
        if symbol and not re.fullmatch(r"[A-Za-z_$][\w$.]*", symbol):
            return ToolResult.failure("invalid symbol: give a name like 'load_data' or 'Class.method'")
        target = resolve_code_path(str(arguments.get("path") or "."), context)
        if not target.exists():
            return ToolResult.failure(f"path not found: {target}")
        line = _int(arguments.get("line"))
        column = _int(arguments.get("column"))
        file = target if target.is_file() else None
        root = project_root_for(target, context) if file else target
        if action == "diagnostics":
            if file is None:
                return ToolResult.failure("diagnostics needs the path of a file")
            return await _diagnostics(file, context)
        if not symbol and not (file and line):
            return ToolResult.failure("give a symbol name, or the path of a file and a line")
        if file is not None and line and not (1 <= line <= file.read_text(encoding="utf-8", errors="replace").count("\n") + 1):
            return ToolResult.failure(f"line {line} is outside {display_path(file, context)}")
        result = await _lsp_navigation(action, symbol, root, file, line, column, context)
        if result is None and _is_python(file, root):
            result = await asyncio.to_thread(_jedi_navigation, action, symbol, root, file, line, column)
        if result is None:
            result = await asyncio.to_thread(_text_navigation, action, symbol, root, file, line)
        source, title, lines = result
        name = symbol or (title.split(" of ")[-1] if " of " in title else "")
        missing = "" if source.startswith("lsp") else await asyncio.to_thread(server_note, target, root, context)
        missing = f"; {missing}" if missing else ""                  # a fallback answer says why (F106)
        if not lines:
            return ToolResult(f"No results for {name or 'that position'} in {display_path(root, context)} "
                              f"[source: {source}{missing}].")
        shown = lines[:MAX_REFERENCES]
        more = f"\n... and {len(lines) - MAX_REFERENCES} more" if len(lines) > MAX_REFERENCES else ""
        kind = source.split(" ")[0]
        note = SOURCE_NOTES.get(kind, "")
        text = f"{title} [source: {source}{' - ' + note if note else ''}{missing}]:\n" + "\n".join(shown) + more
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


def _int(value) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _is_python(file: Path | None, root: Path) -> bool:
    if file is not None:
        return file.suffix.lower() in (".py", ".pyi", ".pyw")
    return any(root.glob("*.py")) or any(root.glob("*/*.py")) or any(root.glob("*/*/*.py"))


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _code_line(path: Path, line: int, cache: dict) -> str:
    if path not in cache:
        try:
            cache[path] = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            cache[path] = []
    lines = cache[path]
    return lines[line - 1].strip()[:160] if 0 < line <= len(lines) else ""


def _location_lines(locations, root: Path) -> list[str]:
    cache: dict = {}
    seen, lines = set(), []
    for location in locations:
        key = (str(location.path), location.line, location.column)
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"{_rel(location.path, root)}:{location.line}:{location.column}: {_code_line(location.path, location.line, cache)}")
    return lines


async def _lsp_navigation(action: str, symbol: str, root: Path, file: Path | None, line: int | None,
                          column: int | None, context: ToolContext):
    """(source, title, lines) through the language server; None when no server could answer."""
    from engine.coding.lsp import LspError
    from engine.coding.lsp.navigation import lsp_definitions, position_target

    client, _ = await client_for(file or root, context)
    if client is None:
        return None
    source = f"lsp ({client.name})"
    try:
        if action == "symbols":
            found = await client.workspace_symbols(symbol.split(".")[-1])
            rows = [f"{_rel(s.path, root)}:{s.line}: {s.kind} {(s.container + '.') if s.container else ''}{s.name}"
                    for s in found if s.path.resolve().is_relative_to(root.resolve())]
            return source, f"Symbols matching {symbol}", rows
        if file is not None and line:
            target = position_target(file, line, column, symbol)
            if target is None:
                return source, f"{symbol or 'symbol'} not found on line {line}", []
            targets = [target]
            explicit = True
        else:
            targets = await lsp_definitions(client, root, symbol)
            explicit = False
            if not targets:
                return None                                       # the server does not know it: try jedi / text
        name = symbol or targets[0].name
        if action == "definition":
            if explicit:
                found = await client.definition(target.path, target.line, target.column)
                return source, f"Definitions of {name}", _location_lines(found, root)
            return source, f"Definitions of {name}", [f"{t.where(root)}: {t.kind} {t.code}" for t in targets]
        if action == "references":
            found = []
            for item in targets[:3]:
                found += await client.references(item.path, item.line, item.column)
            title = f"Uses of {name}" + (f" ({len(targets)} definitions with this name: first 3)" if len(targets) > 3 else "")
            return source, title, _location_lines(found, root)
        if action == "hover":
            parts = []
            for item in targets[:3]:
                info = await client.hover(item.path, item.line, item.column)
                if info:
                    parts.append(f"{item.where(root)}:\n{info[:1500]}")
            return source, f"Type / signature of {name}", parts
        direction = "incoming" if action == "callers" else "outgoing"
        if not client.supports("callHierarchy"):
            return None
        rows = []
        for item in targets[:3]:
            for call in await client.call_hierarchy(item.path, item.line, item.column, direction):
                at = ", ".join(str(n) for n in call.call_lines[:8])
                where = f"{_rel(call.path, root)}:{call.line}"
                rows.append(f"{where}: {call.kind} {call.name}" + (f"  (call at line {at})" if at else ""))
        return source, f"{'Callers' if action == 'callers' else 'Functions called by'} {name}", rows
    except LspError as exc:
        logger.info("Language server navigation failed (%s): falling back", exc)
        return None


def _jedi_navigation(action: str, symbol: str, root: Path, file: Path | None, line: int | None, column: int | None):
    """(source, title, lines) with jedi (Python); None when jedi is missing or fails."""
    try:
        import jedi
    except ImportError:
        return None
    from engine.coding.lsp.navigation import jedi_definitions, position_target
    try:
        project = jedi.Project(str(root))
        if action == "symbols":
            name = symbol.split(".")[-1]
            rows = [f"{_rel(Path(d.module_path), root)}:{d.line}: {d.type} {d.full_name}"
                    for d in project.search(name, all_scopes=True) if d.module_path and name in (d.name or "")]
            return "jedi", f"Symbols matching {symbol}", rows
        if file is not None and line:
            target = position_target(file, line, column, symbol)
            if target is None:
                return "jedi", f"{symbol or 'symbol'} not found on line {line}", []
            script = jedi.Script(path=str(target.path), project=project)
            names = script.goto(target.line, target.column - 1, follow_imports=True)
            if action == "definition":
                return "jedi", f"Definitions of {target.name}", [
                    f"{_rel(Path(d.module_path), root) if d.module_path else d.module_name}:{d.line}: {d.type} "
                    f"{d.full_name}  {d.get_line_code().strip() if d.module_path else ''}" for d in names]
            targets = [position_target(Path(d.module_path), d.line, d.column + 1, d.name) for d in names if d.module_path]
            targets = [t for t in targets if t is not None] or [target]
        else:
            targets = jedi_definitions(root, symbol)
            if not targets:
                return None
            if action == "definition":
                return "jedi", f"Definitions of {symbol}", [f"{t.where(root)}: {t.kind} {t.container + '.' if t.container else ''}"
                                                            f"{t.name}  {t.code}" for t in targets]
        name = symbol or targets[0].name
        if action == "hover":
            parts = []
            for item in targets[:3]:
                for found in jedi.Script(path=str(item.path), project=project).infer(item.line, item.column - 1):
                    doc = found.docstring()
                    parts.append(f"{item.where(root)}: {found.type} {found.full_name}\n{doc[:1500]}" if doc
                                 else f"{item.where(root)}: {found.type} {found.full_name}")
            return "jedi", f"Type / signature of {name}", parts
        if action == "callees":
            rows = []
            for item in targets[:3]:
                rows += _python_callees(item.path, item.line, root)
            return "ast", f"Functions called by {name}", rows
        rows, seen, cache, trees = [], set(), {}, {}
        for item in targets[:3]:
            script = jedi.Script(path=str(item.path), project=project)
            for reference in script.get_references(item.line, item.column - 1):
                if not reference.module_path:
                    continue
                key = (str(reference.module_path), reference.line, reference.column)
                if key in seen:
                    continue
                seen.add(key)
                path = Path(reference.module_path)
                code = _code_line(path, reference.line, cache)
                if action == "callers":
                    full_line = cache[path][reference.line - 1] if 0 < reference.line <= len(cache[path]) else ""
                    after = full_line[reference.column + len(reference.name):].lstrip()
                    if not after.startswith("(") or reference.is_definition():
                        continue
                    caller = _enclosing_function(path, reference.line, trees)
                    rows.append(f"{_rel(path, root)}:{reference.line}: in {caller or '<module>'}: {code}")
                else:
                    rows.append(f"{_rel(path, root)}:{reference.line}:{reference.column + 1}: {code}")
        title = f"Callers of {name}" if action == "callers" else f"Uses of {name}"
        return "jedi", title, rows
    except Exception as exc:                                     # jedi analysis error: text search
        logger.info("jedi navigation failed: %s", exc)
        return None


def _enclosing_function(path: Path, line: int, trees: dict | None = None) -> str:
    """Innermost function around `line`; `trees` caches the parsed files (one parse per file, not per reference)."""
    import ast

    trees = {} if trees is None else trees
    if path not in trees:
        try:
            trees[path] = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, ValueError, OSError):
            trees[path] = None
    tree = trees[path]
    if tree is None:
        return ""
    best = ""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= line <= (node.end_lineno or node.lineno):
            best = node.name
    return best


def _python_callees(path: Path, line: int, root: Path) -> list[str]:
    import ast
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return []
    function = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.lineno == line), None)
    if function is None:
        return []
    rows, seen = [], set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if (name, node.lineno) not in seen:
                seen.add((name, node.lineno))
                rows.append(f"{_rel(path, root)}:{node.lineno}: {name}()")
    return sorted(rows, key=lambda row: int(row.split(":")[1]))


def _text_navigation(action: str, symbol: str, root: Path, file: Path | None, line: int | None):
    from engine.coding.lsp.navigation import position_target

    if not symbol and file is not None and line:
        target = position_target(file, line, None, "")
        symbol = target.name if target else ""
    if not symbol:
        return "text", "No symbol at that position", []
    word = symbol.split(".")[-1]
    if action in ("definition", "symbols", "hover"):
        rows = _word_search(root, word, "definition")
        return "text", ("Definitions of " if action != "symbols" else "Symbols matching ") + symbol, rows
    if action == "callees":
        return "text", (f"Functions called by {symbol} (not available without a language server or jedi: read the "
                        "function with read_file)"), []
    rows = _word_search(root, word, "references")
    if action == "callers":
        call = re.compile(rf"\b{re.escape(word)}\s*\(")
        definition = re.compile(rf"(def|function|fn|func)\s+{re.escape(word)}\b")
        rows = [row for row in rows if call.search(row) and not definition.search(row)]
        return "text", f"Callers of {symbol}", rows
    return "text", f"Uses of {symbol}", rows


async def _diagnostics(file: Path, context: ToolContext) -> ToolResult:
    from engine.coding.lsp import LspError

    name = display_path(file, context)
    client, _ = await client_for(file, context)
    if client is not None:
        try:
            found = await client.diagnostics(file, wait_s=5.0)
            rows = [f"{name}:{d.line}:{d.column}: {d.severity}: {d.message}" + (f" [{d.source} {d.code}]".rstrip() if d.source or d.code else "")
                    for d in found]
            header = f"Diagnostics of {name} [source: lsp ({client.name}) - precise]"
            return ToolResult(f"{header}:\n" + "\n".join(rows[:MAX_REFERENCES]) if rows else f"{header}: no problems.")
        except LspError as exc:
            logger.info("Language server diagnostics failed (%s): falling back", exc)
    problems = list(await diagnose_file(file))
    if file.suffix.lower() == ".py":
        from engine.coding.verification.static_checks import symbol_problems
        root = project_root_for(file, context)
        try:
            text = file.read_text(encoding="utf-8")
            relative = str(file.resolve().relative_to(root))
        except (OSError, UnicodeDecodeError, ValueError):
            text, relative = "", ""
        if text:
            problems += [p.text() for p in await asyncio.to_thread(symbol_problems, root, relative, text)]
    missing = await asyncio.to_thread(server_note, file, project_root_for(file, context), context)
    header = f"Diagnostics of {name} [source: linter - critical errors and unknown symbols only{'; ' + missing if missing else ''}]"
    return ToolResult(f"{header}:\n" + "\n".join(f"  {p}" for p in problems) if problems else f"{header}: {await asyncio.to_thread(nothing_found, file)}")


def _word_search(root: Path, word: str, action: str) -> list[str]:
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    definition = re.compile(rf"(def|class|function|const|let|var|fn|func|struct|interface|type)\s+{re.escape(word)}\b")
    results = []
    for path in source_files(root):
        try:
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if pattern.search(line) and (action == "references" or definition.search(line)):
                    results.append(f"{path.relative_to(root)}:{number}: {line.strip()[:160]}")
        except OSError:
            continue
    return results


class LookupApiTool(Tool):
    name = "lookup_api"
    read_only = True
    group = "code"            # imports modules (running their code): only with access to the computer
    description, input_schema, annotations = LOOKUP_API

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = str(arguments.get("name", "")).strip()
        if not re.fullmatch(r"[A-Za-z_][\w.]*", name):
            return ToolResult.failure("invalid name: use the form module.Class.method")
        from engine.coding.assist.api_cards import run_json_script

        services: SettingsView = context.services
        python = str(services.settings.agent.python_executable)
        records = await asyncio.to_thread(run_json_script, python, LOOKUP_SCRIPT, {"name": name}, context.code_root,
                                          LOOKUP_TIMEOUT_S, context=context, label=f"lookup_api {name}")
        if not records:
            return ToolResult.failure(f"documentation not available for {name} (the lookup produced no result)")
        info = records[-1]
        if "error" in info:
            return ToolResult.failure(info["error"])
        parts = [f"{info['name']} ({info['type']}{', version ' + info['version'] if info.get('version') else ''})"]
        if info.get("signature"):
            parts.append(f"Signature: {info['name'].split('.')[-1]}{info['signature']}")
        if info.get("file"):
            parts.append(f"Source: {info['file']}")
        if info.get("doc"):
            parts.append(f"Documentation:\n{info['doc']}")
        if info.get("members"):
            parts.append("Public members: " + ", ".join(info["members"]))
        return ToolResult("\n".join(parts))


class EditorContextTool(Tool):
    name = "editor_context"
    read_only = True
    group = "files"
    description, input_schema, annotations = EDITOR_CONTEXT

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: EditorAccess = context.services
        editor = services.editor.current(context.user_id)
        if not editor:
            return ToolResult("No recent context from VS Code (extension not installed or editor idle for more "
                              "than 15 minutes). Ask the user which file they mean.")
        return ToolResult(editor.describe())
