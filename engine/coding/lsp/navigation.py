"""
Locating symbols for navigation and refactors, with the precision of the source that found them.

  Target                       a symbol position (1-based line / column) + where it came from: "lsp", "jedi", "text"
  position_target(...)         explicit file:line[:col] (the column is found from the name when not given)
  lsp_definitions(client, ...) definitions through workspace/symbol (exact name, optional Class.method container)
  jedi_definitions(root, ...)  Python definitions through jedi's project search
  text_definitions(root, ...)  whole-word "def/class/function/fn/func ... NAME" lines (imprecise)
  code_occurrences(...)        whole-word occurrences of a name in CODE only (comments and strings skipped):
                               Python through tokenize, other languages through a small lexer; used by the
                               post-rename leftover check
  call_arguments(text, open)   argument spans of a call / parameter list (strings, comments and brackets aware)
"""

from __future__ import annotations

import io
import re
import tokenize
from dataclasses import dataclass
from pathlib import Path

from engine.coding.analysis.code_map import source_files
from engine.coding.lsp.protocol import SymbolInfo

IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
DEFINITION_LINE = r"(def|class|function|const|let|var|fn|func|struct|interface|type|enum|trait|impl|module|sub)\s+{name}\b"
DEFINED_NAME = re.compile(r"\b(def|class|function|fn|func|struct|interface|type|enum|trait|const|let|var|module)\s+"
                          r"(\([^)]*\)\s*)?(?P<name>[A-Za-z_$][\w$]*)")
ASSIGNED_NAME = re.compile(r"^\s*(?P<name>[A-Za-z_$][\w$]*)\s*(:[^=]+)?=(?!=)")
HASH_COMMENT_SUFFIXES ={".py", ".pyi", ".pyw", ".rb", ".sh", ".bash", ".pl", ".r", ".ex", ".exs", ".toml", ".yaml", ".yml"}
DASH_COMMENT_SUFFIXES = {".lua", ".hs", ".sql"}
MAX_OCCURRENCES = 400
RUST_CHAR_LITERAL = re.compile(r"'(?:\\(?:u\{[0-9A-Fa-f]{1,6}\}|x[0-9A-Fa-f]{2}|.)|[^\\'\n])'")


@dataclass
class Target:
    path: Path
    line: int
    column: int
    name: str
    kind: str = ""
    container: str = ""
    source: str = "text"          # lsp | jedi | text
    code: str = ""                # the line, for messages

    def where(self, root: Path | None = None) -> str:
        shown = self.path
        if root is not None:
            try:
                shown = self.path.resolve().relative_to(Path(root).resolve())
            except ValueError:
                pass
        return f"{shown}:{self.line}:{self.column}"


def _line(path: Path, line: int) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[line - 1] if 0 < line <= len(lines) else ""


def column_of(line_text: str, name: str, near: int | None = None) -> int | None:
    """1-based column of the whole word `name` in the line (the occurrence nearest to `near` when several)."""
    matches = [m.start() + 1 for m in re.finditer(rf"(?<![\w$]){re.escape(name)}(?![\w$])", line_text)]
    if not matches:
        return None
    if near is None:
        definition = re.search(DEFINITION_LINE.format(name=re.escape(name)), line_text)
        if definition:
            return definition.end() - len(name) + 1
        return matches[0]
    return min(matches, key=lambda column: abs(column - near))


def position_target(path: Path, line: int, column: int | None, symbol: str = "") -> Target | None:
    """Explicit position. Without a column the symbol's name is searched in the line (None when not there)."""
    text = _line(path, line)
    if not text and line != 1:
        return None
    name = symbol.split(".")[-1] if symbol else ""
    if not name and (column is None or column <= 0):
        # only a line: the symbol it defines ("def f", "class C", "function f", "NAME = ...")
        match = DEFINED_NAME.search(text) or ASSIGNED_NAME.match(text)
        if match is None:
            return None
        name = match.group("name")
    if column is None or column <= 0:
        column = column_of(text, name)
        if column is None:
            return None
    elif name and column_of(text, name, column) is not None and text[column - 1:column - 1 + len(name)] != name:
        column = column_of(text, name, column)                   # column slightly off: snap to the name
    if not name:
        match = next((m for m in IDENTIFIER.finditer(text) if m.start() <= column - 1 <= m.end()), None)
        name = match.group(0) if match else ""
    return Target(path, line, column, name, code=text.strip())


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _matches(symbol: SymbolInfo, wanted: str) -> bool:
    parts = wanted.split(".")
    if symbol.name != parts[-1] and not symbol.name.endswith(f".{parts[-1]}"):
        # some servers name methods "Class.method" or add a signature ("f(x)")
        if symbol.name.split("(")[0] != parts[-1]:
            return False
    if len(parts) > 1:
        container = symbol.container or ""
        return container.split(".")[-1] == parts[-2] or symbol.name.startswith(f"{parts[-2]}.")
    return True


async def lsp_definitions(client, root: Path, symbol: str) -> list[Target]:
    name = symbol.split(".")[-1]
    found = await client.workspace_symbols(name)
    targets = []
    seen = set()
    for item in found:
        if not _matches(item, symbol) or not _within(item.path, root):
            continue
        line, column = item.selection_line or item.line, item.selection_column or item.column
        text = _line(item.path, line)
        if text and text[column - 1:column - 1 + len(name)] != name:
            column = column_of(text, name) or column
        key = (str(item.path), line)
        if key in seen:
            continue
        seen.add(key)
        targets.append(Target(item.path, line, column, name, item.kind, item.container, "lsp", text.strip()))
    return targets


def jedi_definitions(root: Path, symbol: str) -> list[Target]:
    import jedi

    project = jedi.Project(str(root))
    name = symbol.split(".")[-1]
    targets = []
    for definition in project.search(name, all_scopes=True):
        if not definition.module_path or definition.type == "module" or definition.name != name:
            continue
        full = definition.full_name or name
        if "." in symbol and not full.endswith(symbol):
            continue
        path = Path(definition.module_path)
        if not _within(path, root):
            continue
        container = full.rsplit(".", 2)[-2] if full.count(".") >= 1 else ""
        targets.append(Target(path, definition.line, definition.column + 1, name, definition.type, container, "jedi",
                              definition.get_line_code().strip()))
    return targets


def text_definitions(root: Path, symbol: str, suffixes: set[str] | None = None) -> list[Target]:
    name = symbol.split(".")[-1]
    pattern = re.compile(DEFINITION_LINE.format(name=re.escape(name)))
    targets = []
    for path in source_files(root):
        if suffixes and path.suffix.lower() not in suffixes:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, text in enumerate(lines, 1):
            if pattern.search(text):
                column = column_of(text, name) or 1
                targets.append(Target(path, number, column, name, "", "", "text", text.strip()))
    return targets


# --------------------------------------------------------------------------- #
# Code-only occurrences (post-rename leftover check)
# --------------------------------------------------------------------------- #

def _python_names(text: str, word: str) -> list[tuple[int, int]] | None:
    try:
        return [(tok.start[0], tok.start[1] + 1) for tok in tokenize.generate_tokens(io.StringIO(text).readline)
                if tok.type == tokenize.NAME and tok.string == word]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None


def strip_comments_and_strings(text: str, suffix: str) -> str:
    """Same length text where comments and string literals are blanked (newlines kept)."""
    hash_comments = suffix in HASH_COMMENT_SUFFIXES
    dash_comments = suffix in DASH_COMMENT_SUFFIXES
    c_comments = not hash_comments and not dash_comments
    out = list(text)
    i, n = 0, len(text)

    def blank(start: int, end: int) -> None:
        for k in range(start, min(end, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        char = text[i]
        two = text[i:i + 2]
        if (c_comments and two == "//") or (hash_comments and char == "#") or (dash_comments and two == "--"):
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            i = end
        elif c_comments and two == "/*":
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(i, end)
            i = end
        elif char == "'" and suffix == ".rs" and not RUST_CHAR_LITERAL.match(text, i):
            i += 1                                               # a Rust lifetime ('a, 'static), not a character
        elif char in "\"'`":
            triple = text[i:i + 3] if text[i:i + 3] in ('"""', "'''") else ""
            quote = triple or char
            j = i + len(quote)
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text.startswith(quote, j):
                    j += len(quote)
                    break
                if not triple and char != "`" and text[j] == "\n":
                    break
                j += 1
            blank(i, j)
            i = j
        else:
            i += 1
    return "".join(out)


def code_occurrences(root: Path, word: str, files: list[Path] | None = None,
                     limit: int = MAX_OCCURRENCES) -> list[tuple[Path, int, str]]:
    """(path, line, line text) of the whole-word occurrences of `word` in code (not in comments or strings)."""
    results: list[tuple[Path, int, str]] = []
    pattern = re.compile(rf"(?<![\w$]){re.escape(word)}(?![\w$])")
    for path in files if files is not None else source_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if word not in text:
            continue
        lines = text.splitlines()
        positions = _python_names(text, word) if path.suffix.lower() in (".py", ".pyi", ".pyw") else None
        if positions is None:
            stripped = strip_comments_and_strings(text, path.suffix.lower()).splitlines()
            positions = [(number, m.start() + 1) for number, line in enumerate(stripped, 1) for m in pattern.finditer(line)]
        for line, _ in sorted(set(positions)):
            if 0 < line <= len(lines):
                results.append((path, line, lines[line - 1].strip()))
                if len(results) >= limit:
                    return results
    return results


# --------------------------------------------------------------------------- #
# Argument lists
# --------------------------------------------------------------------------- #

CLOSERS = {"(": ")", "[": "]", "{": "}"}


def call_arguments(text: str, open_index: int, suffix: str = ".py") -> tuple[list[tuple[int, int]], int] | None:
    """
    Arguments of the parenthesised list opening at text[open_index] == "(": ([(start, end) of each argument, stripped
    of surrounding whitespace, empty ones dropped], index of the closing ")"). None when the list is not closed.
    """
    if open_index >= len(text) or text[open_index] != "(":
        return None
    stripped = strip_comments_and_strings(text[open_index:], suffix)
    depth = 0
    args: list[tuple[int, int]] = []
    start = 1
    stack: list[str] = []
    for index, char in enumerate(stripped):
        if char in CLOSERS:
            stack.append(CLOSERS[char])
            depth += 1
            continue
        if stack and char == stack[-1]:
            stack.pop()
            depth -= 1
            if depth == 0:
                args.append((start, index))
                spans = []
                for begin, end in args:
                    piece = text[open_index + begin:open_index + end]
                    if piece.strip():
                        left = len(piece) - len(piece.lstrip())
                        right = len(piece.rstrip())
                        spans.append((open_index + begin + left, open_index + begin + right))
                return spans, open_index + index
            continue
        if char == "," and depth == 1:
            args.append((start, index))
            start = index + 1
    return None
