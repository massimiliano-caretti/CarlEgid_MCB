"""
Edits addressed by symbol name instead of by exact text (gap item 17, edit format).

  replace_symbol   replaces the whole definition of a function / class / method (`Class.method` allowed) with
                   new_code, or inserts new_code right after it (action "insert_after")

Small models fail edit_file mostly by not reproducing old_text exactly (indentation, a changed line they misremember,
a long body). Here the model names the symbol and gives the complete new definition; the machine finds the line range:

  Python           ast: from the first decorator to end_lineno (nested classes / methods by qualified name)
  other languages  the repository index extractors (tree-sitter for JS / TS, brace / indentation matching for the
                   others) with their line ranges, plus the attribute lines just above (`@Override`, `#[test]`)
  ambiguous name   refused, listing the candidates with their lines (use the qualified name)

new_code given dedented (or with only the header dedented) is re-indented to the original indentation. The write goes
through the same pipeline as edit_file (edit_tools.write_and_report): read-before-edit and stale-file checks, restore
point, edit-time syntax guard, atomic write, file version, diff + numbered excerpt, diagnostics and the index note.
"""

from __future__ import annotations

import ast
import textwrap
from dataclasses import dataclass
from pathlib import Path

from engine.coding.repo_index import extractors
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.files.edit import EditError, _EditToolBase, write_and_report

ACTIONS = ("replace", "insert_after")
DEFINITION_KINDS = {"function", "method", "class", "interface", "struct", "enum", "trait", "impl", "type", "module"}
MAX_LISTED = 20


@dataclass
class Definition:
    qualname: str
    kind: str
    start: int                    # 1-based, first decorator / attribute line included
    end: int                      # 1-based, inclusive
    line: int                     # the def / class line

    def label(self) -> str:
        return f"{self.qualname} ({self.kind}, line {self.line})"


# --------------------------------------------------------------------------- #
# Locating the symbol
# --------------------------------------------------------------------------- #

def python_definitions(text: str) -> list[Definition]:
    """Functions, classes and methods with their full line range. Raises EditError when the file does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        raise EditError(f"the file does not parse ({exc.__class__.__name__}: {exc}): fix it with edit_file first") from exc
    found: list[Definition] = []

    def visit(node, prefix: str, in_class: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qualname = f"{prefix}{child.name}"
                kind = "class" if isinstance(child, ast.ClassDef) else ("method" if in_class else "function")
                start = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                found.append(Definition(qualname, kind, start, child.end_lineno or child.lineno, child.lineno))
                visit(child, f"{qualname}.", isinstance(child, ast.ClassDef))
            elif not isinstance(child, (ast.Lambda, ast.expr)):
                visit(child, prefix, in_class)          # definitions under if / try blocks

    visit(tree, "", False)
    return found


def other_definitions(path: Path, text: str) -> list[Definition]:
    facts = extractors.extract(path.name, text)
    if not facts.language:
        raise EditError(f"replace_symbol does not know the language of {path.name}: use edit_file")
    lines = text.splitlines()
    found = []
    for symbol in facts.symbols:
        if symbol.kind not in DEFINITION_KINDS or symbol.end_line < symbol.line:
            continue
        start = symbol.line
        while start > 1 and lines[start - 2].strip().startswith(("@", "#[")):
            start -= 1                                  # annotations / attributes belong to the definition
        found.append(Definition(symbol.qualname, symbol.kind, start, symbol.end_line, symbol.line))
    if not found:
        raise EditError(f"no definitions with a known line range found in {path.name}: use edit_file")
    return found


def find_definition(path: Path, text: str, symbol: str) -> Definition:
    """The unique definition named `symbol` ("name" or "Container.name"); EditError otherwise."""
    symbol = symbol.strip().strip("`'\"").replace("::", ".").removesuffix("()")
    if not symbol:
        raise EditError("symbol is empty: give a function, class or method name (Class.method for a method)")
    definitions = python_definitions(text) if path.suffix.lower() in (".py", ".pyi") else other_definitions(path, text)
    if "." in symbol:
        matches = [d for d in definitions if d.qualname == symbol or d.qualname.endswith("." + symbol)]
    else:
        matches = [d for d in definitions if d.qualname.rsplit(".", 1)[-1] == symbol]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        names = ", ".join(d.qualname for d in definitions[:MAX_LISTED])
        more = f" (+{len(definitions) - MAX_LISTED} more)" if len(definitions) > MAX_LISTED else ""
        raise EditError(f"symbol {symbol!r} not found in {path.name}. Definitions in the file: {names}{more}")
    listing = ", ".join(d.label() for d in matches[:MAX_LISTED])
    raise EditError(f"symbol {symbol!r} is ambiguous in {path.name}: {listing}. "
                    f"Use the qualified name (e.g. {matches[0].qualname!r})")


# --------------------------------------------------------------------------- #
# Building the new text
# --------------------------------------------------------------------------- #

def python_lines(text: str, keepends: bool = False) -> list[str]:
    """The lines of a Python source as ast numbers them (split on "\n" only)."""
    parts = text.split("\n")
    tail = parts.pop()
    lines = [part + "\n" for part in parts] if keepends else parts
    return lines + [tail] if tail else lines


def _indent_of(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def reindent(code: str, indent: str, original_body_indent: str | None = None) -> str:
    """
    new_code at the definition's indentation. Handles code given fully dedented, and code whose header lines
    (decorators, def) are dedented while the body already has its absolute indentation.
    """
    lines = code.strip("\n").splitlines()
    dedented = textwrap.dedent("\n".join(lines)).splitlines()
    if not indent:
        return "\n".join(dedented) + "\n"
    body = [line for line in dedented[1:] if line.strip()]
    if (original_body_indent is not None and body and not _indent_of(dedented[0])
            and min(len(_indent_of(line)) for line in body) == len(original_body_indent)
            and len(original_body_indent) > len(indent)):
        # header dedented, body already absolute: indent only the lines at column 0
        return "\n".join(indent + line if line.strip() and not _indent_of(line) else line for line in dedented) + "\n"
    return "\n".join(indent + line if line.strip() else "" for line in dedented) + "\n"


def _body_indent(lines: list[str], definition: Definition) -> str | None:
    for line in lines[definition.line:definition.end]:
        if line.strip():
            return _indent_of(line)
    return None


def _check_python_code(code: str) -> None:
    """new_code must be complete definitions: a body alone would delete the def line."""
    try:
        tree = ast.parse(textwrap.dedent(code.strip("\n")))
    except (SyntaxError, ValueError):
        return                                          # the syntax guard reports it with the file context
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for node in tree.body):
        raise EditError("new_code must be the complete definition (decorators, def/class line and body); "
                        "to change only some lines use edit_file")


def build_after(path: Path, before: str, symbol: str, new_code: str, action: str) -> tuple[str, Definition]:
    """(new file text, the definition located). Raises EditError."""
    if action not in ACTIONS:
        raise EditError(f"unknown action {action!r}: use one of {', '.join(ACTIONS)}")
    if not new_code.strip():
        raise EditError("new_code is empty (replace_symbol does not delete: use edit_file)")
    definition = find_definition(path, before, symbol)
    python = path.suffix.lower() in (".py", ".pyi")
    if python:
        _check_python_code(new_code)
    # ast numbers lines by "\n" only: str.splitlines would also split on \x0c, \x1c, \u2028... and shift the range
    lines = python_lines(before, keepends=True) if python else before.splitlines(keepends=True)
    plain = [line.rstrip("\r\n") for line in lines]
    indent = _indent_of(plain[definition.start - 1])
    block = reindent(new_code, indent, _body_indent(plain, definition) if action == "replace" else None)
    if action == "replace":
        head, tail = lines[:definition.start - 1], lines[definition.end:]
        after = "".join(head) + block + "".join(tail)
    else:
        head, tail = lines[:definition.end], lines[definition.end:]
        if head and not head[-1].endswith("\n"):
            head[-1] += "\n"
        gap = "\n\n" if python and not indent else "\n"
        after = "".join(head) + gap + block + (gap if tail and tail[0].strip() else "") + "".join(tail)
    if after == before:
        raise EditError("new_code is identical to the current definition: no change")
    return after, definition


# --------------------------------------------------------------------------- #
# Tool
# --------------------------------------------------------------------------- #

class ReplaceSymbolTool(_EditToolBase):
    name = "replace_symbol"
    # Kept under 300 characters (tests/unit/coding/assist/test_assist_structure.py): detail in the properties
    description = (
        "Replaces a whole function/class/method found by name with new_code (no exact old text needed), or inserts "
        "new_code after it. Read the file first; a syntax error is refused; undo_changes restores. A few lines: "
        "edit_file."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File"},
            "symbol": {"type": "string", "description": "Name, or Class.method (ambiguous: refused)"},
            "new_code": {"type": "string", "description": "Whole definition, decorators included"},
            "action": {"type": "string", "enum": list(ACTIONS), "default": "replace", "description": "Action"},
        },
        "required": ["path", "symbol", "new_code"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Edit {path}:\n\n--- before ---\n{old}\n--- after ---\n{new}", path=arguments.get("path"),
                   old=str(arguments.get("symbol", ""))[:200], new=str(arguments.get("new_code", ""))[:1500])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = self._target(arguments, context)
        action = str(arguments.get("action") or "replace").strip().lower()
        try:
            before = self._load(path, context)
            lazy = await self._lazy_sketch(path, before, arguments, action, context)
            if lazy is not None:
                return lazy
            after, definition = build_after(path, before, str(arguments.get("symbol", "")),
                                            str(arguments.get("new_code", "")), action)
        except EditError as exc:
            return ToolResult.failure(str(exc))
        if action == "replace":
            label = f"Replaced {definition.qualname} (was lines {definition.start}-{definition.end})"
        else:
            label = f"Inserted after {definition.qualname} (line {definition.end})"
        return await write_and_report(path, before, after, context, label)

    async def _lazy_sketch(self, path: Path, before: str, arguments: dict, action: str,
                           context: ToolContext) -> ToolResult | None:
        """
        new_code with "# ... existing code ..." placeholders (engine/coding/strategies/fast_apply.py): the apply model merges it
        into the definition (only lines of that definition may disappear), or the call is refused. None = not lazy.
        agent.edit_matching exact: always refused (the apply model could place the sketch's lines in the wrong spot).
        """
        from engine.coding.strategies.fast_apply import ApplyRequest, find_lazy_markers, lazy_refusal, sketch_request
        from engine.tools.files.edit import fast_apply_fallback
        from engine.tools.files.edit_match import tolerant

        new_code = str(arguments.get("new_code", ""))
        markers = find_lazy_markers(new_code, before, path)
        if not markers:
            return None
        refusal = lazy_refusal(markers, self.name)
        if action != "replace" or not tolerant(context):
            return ToolResult.failure(refusal)
        symbol = str(arguments.get("symbol", ""))
        definition = find_definition(path, before, symbol)
        source = python_lines(before) if path.suffix.lower() in (".py", ".pyi") else before.splitlines()
        old_block = "\n".join(source[definition.start - 1:definition.end])
        sketch = sketch_request(new_code, definition.qualname)
        request = ApplyRequest(sketch.edit, new_code, old_block, "sketch")
        return await fast_apply_fallback(path, before, request, context,
                                         f"Replaced {definition.qualname} (was lines {definition.start}-{definition.end})",
                                         refusal)
