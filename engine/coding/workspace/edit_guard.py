"""
Edit-time syntax guard (SWE-agent ACI: the edit command lints the result and refuses a broken one).

Every edit tool (edit_file, multi_edit, write_file, refactor) computes the new content of a file and, just before the
atomic write, asks check_edit() whether the edit INTRODUCES a syntax error:

  - the new content is parsed with an in-process parser when one exists for the file type:
      Python      ast (with the project's Python version as feature_version when it is older than ours,
                  from engine/coding/workspace/environment.py cached facts); very large files are pre-checked by tree-sitter
      JSON        json (comments / trailing commas accepted only in JSONC files: tsconfig.json, .vscode/, .jsonc)
      YAML        yaml event parser (no construction: custom tags are fine; templated files are skipped)
      TOML        tomllib
      JS/TS/Go/Rust/C/C++/Java/C#/Ruby/PHP/Kotlin/Bash/...  tree-sitter, ERROR / MISSING nodes: the grammars of
                  any installed provider (tree_sitter_language_pack, tree_sitter_languages, tree_sitter_<lang>
                  packages; engine/coding/analysis/tree_sitter_grammars.py); only grammars already on this machine (no download)
  - without a tree-sitter grammar: `node --check` (.js/.mjs/.cjs), `gofmt -e` (.go), `bash -n` (.sh/.bash), with a
    short timeout; a tree-sitter error in Go / shell is also confirmed by gofmt / bash when they exist (the grammar
    can be stricter than the real tool; node --check is not trusted for that: it does not check ES modules)
  - no parser for the language: nothing is said, the edit goes through

The comparison is between error COUNTS: an edit is refused only when the original had no error and the new content
has some, or when the new content has more errors than the original (a file that was already broken can still be
edited, as long as the edit does not make it worse). The original is parsed only when the new content has errors,
so the common case costs one in-process parse.

A refusal returns the parser message and a numbered snippet of the would-be file around the error (5 lines before and
after, the line marked); nothing is written. The post-edit diagnostics (linters, type checkers) still run on accepted
edits: this guard only stops edits that cannot even be parsed.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

SNIPPET_CONTEXT = 5
MAX_REPORTED = 3
SUBPROCESS_TIMEOUT_S = 5.0
# Python files larger than this are pre-checked with tree-sitter (in C, ~3x faster than building the ast): the ast,
# authoritative, runs only when tree-sitter finds an error (it can also flag valid newer syntax)
PY_FAST_PATH_CHARS = 200_000
# Larger contents are checked off the event loop
INLINE_MAX_CHARS = 100_000
NOT_APPLIED = "The edit was not applied; fix it and try again."

PYTHON_SUFFIXES = {".py", ".pyw", ".pyi"}
JSON_SUFFIXES = {".json", ".jsonc", ".json5", ".geojson", ".webmanifest"}
YAML_SUFFIXES = {".yaml", ".yml"}
TOML_SUFFIXES = {".toml"}
# File suffix -> tree-sitter grammar name
TREE_SITTER_LANGUAGES = {
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".go": "go", ".rs": "rust", ".c": "c", ".h": "cpp", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".hh": "cpp", ".hxx": "cpp", ".java": "java", ".cs": "csharp", ".rb": "ruby", ".php": "php", ".kt": "kotlin",
    ".kts": "kotlin", ".swift": "swift", ".scala": "scala", ".lua": "lua", ".sh": "bash", ".bash": "bash",
    ".zig": "zig", ".dart": "dart", ".ex": "elixir", ".exs": "elixir", ".hs": "haskell", ".ml": "ocaml",
    ".r": "r", ".jl": "julia", ".css": "css", ".scss": "scss",
}
TEMPLATE_MARKERS = ("{{", "{%")
# Command-line checkers trusted to overrule a tree-sitter error (node --check is not: it skips ES modules)
CONFIRMING_SUFFIXES = {".go", ".sh", ".bash"}


@dataclass(frozen=True)
class SyntaxIssue:
    line: int                     # 1-based (0 = unknown)
    column: int                   # 1-based (0 = unknown)
    message: str


@dataclass
class SyntaxCheck:
    parser: str                   # "python", "json", "tree-sitter javascript", "node --check"...
    issues: list[SyntaxIssue]


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #

def _python_issues(text: str, feature_version: tuple[int, int] | None) -> list[SyntaxIssue]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                   # invalid escape sequences etc. are not syntax errors
        try:
            ast.parse(text)
        except SyntaxError as exc:
            return [SyntaxIssue(exc.lineno or 0, exc.offset or 0, exc.msg or "invalid syntax")]
        except (ValueError, RecursionError) as exc:        # null bytes / too deeply nested: not judged
            logger.debug("Python syntax not checked: %s", exc)
            return []
        if feature_version is None:
            return []
        try:
            ast.parse(text, feature_version=feature_version)
        except SyntaxError as exc:
            version = f"{feature_version[0]}.{feature_version[1]}"
            return [SyntaxIssue(exc.lineno or 0, exc.offset or 0,
                                f"{exc.msg or 'invalid syntax'} (not valid in Python {version}, the project's interpreter)")]
        except (ValueError, RecursionError):
            return []
    return []


_JSONC_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def _strip_jsonc(text: str) -> str:
    """Comments removed (strings kept, newlines kept so line numbers stay) and trailing commas dropped."""
    def replace(match: re.Match) -> str:
        token = match.group(0)
        return token if token.startswith('"') else "\n" * token.count("\n")
    return _TRAILING_COMMA.sub(r"\1", _JSONC_TOKENS.sub(replace, text))


JSONC_NAMES = re.compile(r"^(tsconfig.*|jsconfig.*|\.?eslintrc.*|\.babelrc.*|devcontainer|settings|launch|tasks|"
                         r"extensions|keybindings|\.swcrc|api-extractor|tslint|typedoc)\.json$", re.IGNORECASE)


def _jsonc_file(path: Path) -> bool:
    """Files whose tools accept comments and trailing commas (JSONC)."""
    return path.suffix.lower() in (".jsonc", ".json5") or bool(JSONC_NAMES.match(path.name)) or ".vscode" in path.parts


def _json_issues(text: str, tolerant: bool = False) -> list[SyntaxIssue]:
    try:
        json.loads(text)
        return []
    except json.JSONDecodeError as exc:
        first = SyntaxIssue(exc.lineno, exc.colno, exc.msg)
    except (ValueError, RecursionError):
        return []
    if not tolerant:
        return [first]
    try:
        json.loads(_strip_jsonc(text))                     # JSON with comments (tsconfig.json, VS Code settings)
        return []
    except (ValueError, RecursionError):
        return [first]


def _yaml_issues(text: str) -> list[SyntaxIssue] | None:
    if any(marker in text for marker in TEMPLATE_MARKERS):
        return None                                        # Helm / Jinja templates are not YAML until rendered
    try:
        import yaml
    except ImportError:
        return None
    loader = getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader
    try:
        for _ in yaml.parse(text, Loader=loader):
            pass
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        message = " ".join(part for part in (exc.context, exc.problem) if part) or "invalid YAML"
        return [SyntaxIssue(mark.line + 1 if mark else 0, mark.column + 1 if mark else 0, message)]
    except yaml.YAMLError as exc:
        return [SyntaxIssue(0, 0, str(exc).splitlines()[0] if str(exc) else "invalid YAML")]
    except RecursionError:
        return []
    return []


_TOML_POSITION = re.compile(r"\(at line (\d+), column (\d+)\)")


def _toml_issues(text: str) -> list[SyntaxIssue] | None:
    try:
        import tomllib
    except ImportError:                                    # Python < 3.11
        return None
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        message = str(exc)
        position = _TOML_POSITION.search(message)
        line, column = (int(position.group(1)), int(position.group(2))) if position else (0, 0)
        return [SyntaxIssue(line, column, _TOML_POSITION.sub("", message).strip() or "invalid TOML")]
    except RecursionError:
        return []
    return []


def available_grammars() -> frozenset[str]:
    """Tree-sitter grammars already on this machine, from any installed provider (never downloads; cached)."""
    from engine.coding.analysis import tree_sitter_grammars
    return tree_sitter_grammars.available_languages()


def _parser(language: str):
    """Per-thread parser of a local grammar (tree_sitter_language_pack, tree_sitter_languages or tree_sitter_<lang>)."""
    from engine.coding.analysis import tree_sitter_grammars
    return tree_sitter_grammars.parser(language)


def _line_column(source: bytes, offset: int) -> tuple[int, int]:
    """1-based line and column (in characters) of a byte offset."""
    offset = min(max(offset, 0), len(source))
    line_start = source.rfind(b"\n", 0, offset) + 1
    return source.count(b"\n", 0, offset) + 1, len(source[line_start:offset].decode("utf-8", errors="replace")) + 1


def _tree_sitter_issues(text: str, language: str) -> list[SyntaxIssue] | None:
    from engine.coding.analysis import tree_sitter_grammars
    if not tree_sitter_grammars.available(language):
        return None
    current = _parser(language)
    if current is None:
        return None
    source = text.encode("utf-8")                         # kept alive: nodes read their text from it
    try:
        tree = current.parse(source)
    except Exception as exc:
        logger.debug("tree-sitter %s parse failed: %s", language, exc)
        return None
    root = tree.root_node
    if not root.has_error:
        return []
    issues: list[SyntaxIssue] = []
    stack = [root]
    while stack:
        node = stack.pop()
        # Positions from start_byte: Node.start_point crashed the binding (1.21) on large trees
        if node.is_missing:
            issues.append(SyntaxIssue(*_line_column(source, node.start_byte), f"missing {node.type!r}"))
            continue
        if node.type == "ERROR":
            piece = source[node.start_byte:min(node.end_byte, node.start_byte + 40)].decode("utf-8", errors="replace")
            piece = piece.split("\n")[0].strip()
            issues.append(SyntaxIssue(*_line_column(source, node.start_byte),
                                      f"syntax error near {piece!r}" if piece else "syntax error"))
            continue                                       # errors nested in an ERROR node are the same error
        if node.has_error:
            stack.extend(reversed(node.children))
    return sorted(issues, key=lambda issue: (issue.line, issue.column))


_LINE_COLUMN = re.compile(r":(\d+):(?:(\d+):)?|\bline (\d+)")


_FILE_LINE = re.compile(r"<file>:(\d+)\b")


_C_LOCALE = {**os.environ, "LC_ALL": "C", "LANG": "C"}        # English messages, parseable positions


def _subprocess_issues(command: list[str], text: str, suffix: str, use_file: bool) -> list[SyntaxIssue] | None:
    """A command-line checker (exit status != 0 = error); None when it cannot run."""
    if shutil.which(command[0]) is None:
        return None
    path = None
    try:
        if use_file:
            handle, path = tempfile.mkstemp(suffix=suffix, prefix="carlegid_guard_")
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
            completed = subprocess.run([*command, path], capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S,
                                       env=_C_LOCALE)
        else:
            completed = subprocess.run(command, input=text, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_S,
                                       env=_C_LOCALE)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        logger.debug("Syntax checker %s not usable: %s", command[0], exc)
        return None
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    if completed.returncode == 0:
        return []
    output = (completed.stderr or completed.stdout or "").strip()
    if path:
        output = output.replace(path, "<file>")
    lines = [line for line in output.splitlines() if line.strip()]
    named = _FILE_LINE.search(output) if path else None      # node: "<file>:398", then the line and "SyntaxError: ..."
    if named:
        lines = [line for line in lines if not line.lstrip().startswith("at ")]
    position = next((_LINE_COLUMN.search(line) for line in lines if _LINE_COLUMN.search(line)), None)
    line_number = int(named.group(1)) if named else int(position.group(1) or position.group(3)) if position else 0
    column = int(position.group(2)) if position and position.group(2) and not named else 0
    message = next((line for line in lines if "rror" in line), lines[0] if lines else "syntax error")
    return [SyntaxIssue(line_number, column, message.strip()[:300])]


def _command_check(suffix: str, text: str) -> SyntaxCheck | None:
    if suffix in (".js", ".mjs", ".cjs"):
        issues = _subprocess_issues(["node", "--check"], text, suffix, use_file=True)
        return None if issues is None else SyntaxCheck("node --check", issues)
    if suffix == ".go":
        issues = _subprocess_issues(["gofmt", "-e"], text, suffix, use_file=False)
        return None if issues is None else SyntaxCheck("gofmt -e", issues)
    if suffix in (".sh", ".bash"):
        issues = _subprocess_issues(["bash", "-n"], text, suffix, use_file=False)
        return None if issues is None else SyntaxCheck("bash -n", issues)
    return None


def check_syntax(path: Path | str, text: str, python_version: tuple[int, ...] | None = None) -> SyntaxCheck | None:
    """Syntax errors of `text` as the content of `path`; None when no parser exists for the file type."""
    suffix = Path(path).suffix.lower()
    if not text.strip():
        return SyntaxCheck("empty", [])
    if suffix in PYTHON_SUFFIXES:
        if len(text) > PY_FAST_PATH_CHARS and _tree_sitter_issues(text, "python") == []:
            return SyntaxCheck("python", [])
        return SyntaxCheck("python", _python_issues(text, _feature_version(python_version)))
    if suffix in JSON_SUFFIXES:
        return SyntaxCheck("json", _json_issues(text, tolerant=_jsonc_file(Path(path))))
    if suffix in YAML_SUFFIXES:
        issues = _yaml_issues(text)
        return None if issues is None else SyntaxCheck("yaml", issues)
    if suffix in TOML_SUFFIXES:
        issues = _toml_issues(text)
        return None if issues is None else SyntaxCheck("toml", issues)
    language = TREE_SITTER_LANGUAGES.get(suffix)
    if language:
        issues = _tree_sitter_issues(text, language)
        if issues is not None:
            return SyntaxCheck(f"tree-sitter {language}", issues)
    return _command_check(suffix, text)


def _feature_version(version: tuple[int, ...] | None) -> tuple[int, int] | None:
    """The project's Python as an ast feature_version, only when it is older than the running interpreter."""
    if not version or len(version) < 2 or version[0] != 3:
        return None
    target = (3, max(7, int(version[1])))
    return target if target < sys.version_info[:2] else None


# --------------------------------------------------------------------------- #
# The guard
# --------------------------------------------------------------------------- #

def numbered_snippet(text: str, line: int, context: int = SNIPPET_CONTEXT) -> str:
    """Numbered lines around `line` (1-based), the line marked with >>."""
    lines = text.splitlines()
    if not lines:
        return ""
    line = min(max(line, 1), len(lines))
    first, last = max(line - context, 1), min(line + context, len(lines))
    width = len(str(last))
    return "\n".join(f"{'>>' if number == line else '  '} {number:>{width}}  {lines[number - 1]}"
                     for number in range(first, last + 1))


def _signature(text: str, issue: SyntaxIssue) -> tuple[str, str]:
    """An issue independent of line shifts: its message and the text of its line."""
    lines = text.splitlines()
    content = lines[issue.line - 1].strip() if 0 < issue.line <= len(lines) else ""
    return re.sub(r"line \d+", "", issue.message), content


JS_MODULE = re.compile(r"^\s*(?:import\b(?!\s*\()|export\b)", re.MULTILINE)


def _brackets(text: str, suffix: str) -> list[tuple[str, int, int]]:
    """(bracket, line, column) of the file's code: the parser's tokens, so not those in strings and comments."""
    language = TREE_SITTER_LANGUAGES.get(suffix)
    parser = _parser(language) if language and language in available_grammars() else None
    if parser is None:
        return []
    source = text.encode("utf-8")
    tree = parser.parse(source)
    found, stack = [], [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type in _BRACKETS:
            if not node.is_missing:                            # a bracket the parser made up is not in the text
                found.append((_BRACKETS[node.type], *_line_column(source, node.start_byte)))
            continue
        stack.extend(reversed(node.children))
    return found


_BRACKETS = {**{bracket: bracket for bracket in "{}()[]"}, "${": "{", "#{": "{", "#[": "["}


def _located(path: Path, text: str, issue: SyntaxIssue) -> SyntaxIssue:
    """
    The issue where it can be corrected. One wrong bracket often makes the whole file an ERROR node of tree-sitter,
    which starts at line 1 (v2/14 read "line 1, column 1: syntax error near 'import ...'" for a `};` at line 398), or is
    only noticed at the end of the file: a bracket never closed is named when closing it
    makes the file correct (bracket_place.py), else the line where the
    JavaScript engine stops. Only the place and the message change, never the verdict.
    """
    from engine.coding.workspace.bracket_place import proven, proven_blocks

    suffix = path.suffix.lower()
    try:
        language = TREE_SITTER_LANGUAGES.get(suffix, "")
        tokens = _brackets(text, suffix)
        found = next((place for prove in (proven, proven_blocks) if (
            place := prove(text, tokens, lambda closed: _tree_sitter_issues(closed, language) == []))), None)
    except Exception as exc:                                   # a help for the message: the parser's place stays
        logger.debug("Bracket place not found: %s", exc)
        found = None
    if found is not None:
        return SyntaxIssue(*found)
    if suffix not in (".js", ".mjs", ".cjs"):
        return issue
    checked = _command_check(".mjs" if JS_MODULE.search(text) else suffix, text)      # .mjs: read as an ES module
    return checked.issues[0] if checked is not None and checked.issues and checked.issues[0].line else issue


def check_edit(path: Path | str, before: str | None, after: str,
               python_version: tuple[int, ...] | None = None) -> str | None:
    """
    The refusal message when the edit introduces syntax errors, else None (also when no parser exists).
    before: the original content (None for a new file).
    """
    path = Path(path)
    result = check_syntax(path, after, python_version)
    if result is not None and not result.issues and path.suffix.lower() in PYTHON_SUFFIXES:
        from engine.coding.workspace.redefinition_guard import check as redefinition   # a 2nd `class X:` (live 11/17)
        twice = redefinition(path.name, before, after)
        return f"{twice}\n{NOT_APPLIED}" if twice else None
    if result is None or not result.issues:
        return None
    if result.parser.startswith("tree-sitter") and path.suffix.lower() in CONFIRMING_SUFFIXES:
        confirmed = _command_check(path.suffix.lower(), after)
        if confirmed is not None and not confirmed.issues:
            return None                                    # the real toolchain accepts it: the grammar was stricter
    original = check_syntax(path, before, python_version) if before is not None else None
    if original is not None and original.parser == result.parser and len(result.issues) <= len(original.issues):
        return None                                        # already broken before, and not worse
    known = {_signature(before, issue) for issue in original.issues} if original is not None and before else set()
    new = [issue for issue in result.issues if _signature(after, issue) not in known] or result.issues
    first = _located(path, after, new[0])
    where = f"line {first.line}" + (f", column {first.column}" if first.column else "") if first.line else "unknown line"
    others = "".join(f"\n  also line {issue.line}: {issue.message}" for issue in new[1:MAX_REPORTED]
                     if issue.line != first.line)
    snippet = numbered_snippet(after, first.line) if first.line else ""
    name = path.name
    before_count = len(original.issues) if original is not None else 0
    worse = f" (the original had {before_count}, the edited file would have {len(result.issues)})" if before_count else ""
    return (f"Syntax error introduced in {name} ({result.parser}){worse}: {where}: {first.message}{others}\n"
            + (f"The file would look like this:\n{snippet}\n" if snippet else "") + NOT_APPLIED)


def guard_enabled(context) -> bool:
    try:
        services: SettingsView = context.services
        return bool(getattr(services.settings.agent, "edit_syntax_guard", True))
    except AttributeError:
        return True


def project_python_version(context) -> tuple[int, ...] | None:
    """The project's Python version from the environment facts already collected (never computed here)."""
    try:
        from engine.coding.workspace.environment import cached_facts
        facts = cached_facts(context.code_root)
    except Exception:
        return None
    return (facts.versions.get("python") or None) if facts is not None else None


def guard(path: Path, before: str | None, after: str, context) -> str | None:
    """check_edit with the settings and the project's Python version of the tool context (None = write it)."""
    if not guard_enabled(context):
        return None
    try:
        return check_edit(path, before, after, project_python_version(context))
    except Exception as exc:                               # the guard is a help: never a reason to fail an edit
        logger.warning("Edit syntax guard failed on %s: %s", path, exc)
        return None


async def guard_async(path: Path, before: str | None, after: str, context) -> str | None:
    """guard() off the event loop when a command-line checker may run (in-process parsers stay inline: fast)."""
    suffix = Path(path).suffix.lower()
    if suffix in PYTHON_SUFFIXES | JSON_SUFFIXES | YAML_SUFFIXES | TOML_SUFFIXES and len(after) <= INLINE_MAX_CHARS:
        return guard(path, before, after, context)
    import asyncio
    return await asyncio.to_thread(guard, path, before, after, context)
