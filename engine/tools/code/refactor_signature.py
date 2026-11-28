"""
Signatures and call sites of the refactor tool's change_signature action (refactor.py): the parameter list of a
definition, where a parameter goes in or comes out, the call sites found from the references and the edits on them.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from engine.coding.lsp.navigation import Target, call_arguments, column_of
from engine.coding.lsp.protocol import offset_of
from engine.tools.code.refactor_support import (IDENTIFIER, PARAM_MODIFIERS, TYPE_FIRST_LANGUAGES, RefactorRefused,
                                                _source)


@dataclass
class Signature:
    open_index: int
    close_index: int
    spans: list[tuple[int, int]]
    texts: list[str]
    names: list[str]
    name_offsets: list[int]           # offset of the name inside each parameter text


def _param_name(text: str, language: str) -> tuple[str, int]:
    """(name, offset in text) of a parameter declaration."""
    head = re.split(r"[=:](?!:)", text, maxsplit=1)[0] if language not in TYPE_FIRST_LANGUAGES else text.split("=")[0]
    identifiers = [m for m in IDENTIFIER.finditer(head) if m.group(0) not in PARAM_MODIFIERS]
    if not identifiers:
        return text.strip(), 0
    match = identifiers[-1] if language in TYPE_FIRST_LANGUAGES else identifiers[0]
    return match.group(0), match.start()


def _signature(text: str, target: Target, language: str) -> Signature:
    line_text = text.split("\n")[target.line - 1] if 0 < target.line <= text.count("\n") + 1 else ""
    if re.search(rf"\b(class|struct|interface|enum|type)\s+{re.escape(target.name)}\b", line_text):
        raise RefactorRefused(f"'{target.name}' is a type, not a function: point to its constructor / __init__")
    start = offset_of(text, target.line, target.column) + len(target.name)
    probe = text[start:start + 400]
    match = re.match(r"\s*(<[^()]*>)?\s*\(", probe)
    if not match:
        raise RefactorRefused(f"no parameter list after '{target.name}' at line {target.line}: point to the function "
                              "definition (path + line)")
    open_index = start + match.end() - 1
    parsed = call_arguments(text, open_index, target.path.suffix.lower())
    if parsed is None:
        raise RefactorRefused(f"the parameter list of {target.name}() could not be parsed")
    spans, close = parsed
    texts = [text[a:b] for a, b in spans]
    if language == "go" and any(IDENTIFIER.fullmatch(t.strip()) for t in texts):
        raise RefactorRefused("grouped Go parameters (a, b int) are not supported: change the signature by hand")
    names, offsets = [], []
    for piece in texts:
        name, offset = _param_name(piece, language)
        names.append(name.lstrip("*"))
        offsets.append(offset)
    return Signature(open_index, close, spans, texts, names, offsets)


def _insertion_point(signature: Signature, text: str, python: bool, has_default: bool) -> tuple[int, str, str]:
    """(offset, prefix, suffix) to insert a new parameter."""
    spans, texts = signature.spans, signature.texts
    if python:
        stop = next((i for i, t in enumerate(texts) if t.lstrip().startswith("*")), len(texts))
        if not has_default:
            first_default = next((i for i, t in enumerate(texts[:stop]) if "=" in t and not t.lstrip().startswith("*")), stop)
            stop = min(stop, first_default)
        if stop < len(texts):
            return spans[stop][0], "", ", "
    if not spans:
        return signature.open_index + 1, "", ""
    return spans[-1][1], ", ", ""


def _removal_span(spans: list[tuple[int, int]], index: int) -> tuple[int, int]:
    if len(spans) == 1:
        return spans[0]
    if index < len(spans) - 1:
        return spans[index][0], spans[index + 1][0]
    return spans[index - 1][1], spans[index][1]


@dataclass
class CallSite(Target):
    open_index: int | None = None
    attribute_call: bool = False
    text: str = ""

    @classmethod
    def at(cls, reference: Target, text: str, name: str) -> "CallSite | None":
        lines = text.split("\n")
        if not 0 < reference.line <= len(lines):
            return None
        line_text = lines[reference.line - 1]
        column = reference.column
        if line_text[column - 1:column - 1 + len(name)] != name:
            column = column_of(line_text, name, column)
            if column is None:
                return None
        start = offset_of(text, reference.line, column)
        after = start + len(name)
        rest = text[after:after + 200]
        match = re.match(r"\s*(<[^()]*>)?\s*\(", rest)
        before = line_text[:column - 1].rstrip()
        site = cls(reference.path, reference.line, column, name, source=reference.source, code=line_text.strip(),
                   text=text, attribute_call=before.endswith("."))
        if match and not re.search(r"\b(def|function|fn|func)\s*$", before):
            site.open_index = after + match.end() - 1
        return site


def _call_insertion(site: CallSite, argument: str) -> tuple[Path, int, int, str] | None:
    parsed = call_arguments(site.text, site.open_index, site.path.suffix.lower())
    if parsed is None:
        return None
    spans, close = parsed
    texts = [site.text[a:b] for a, b in spans]
    if any(t.lstrip().startswith("...") for t in texts):
        return None
    if not spans:
        return site.path, site.open_index + 1, site.open_index + 1, argument
    return site.path, spans[-1][1], spans[-1][1], f", {argument}"


def _call_removal(site: CallSite, name: str, index: int | None, python: bool):
    """Edit removing the argument for `name` (None: nothing passed, "unclear": cannot tell safely)."""
    parsed = call_arguments(site.text, site.open_index, site.path.suffix.lower())
    if parsed is None:
        return "unclear"
    spans, close = parsed
    texts = [site.text[a:b] for a, b in spans]
    keyword = re.compile(rf"^\s*{re.escape(name)}\s*[=:](?!=)") if python else None
    for position, piece in enumerate(texts):
        if keyword is not None and keyword.match(piece):
            begin, end = _removal_span(spans, position)
            return site.path, begin, end, ""
    positional = []
    for piece in texts:
        stripped = piece.lstrip()
        if stripped.startswith(("*", "...")):
            return "unclear"
        if python and re.match(r"^[A-Za-z_]\w*\s*=(?!=)", stripped):
            break
        positional.append(piece)
    if index is None or index < 0:
        return None
    if index < len(positional):
        begin, end = _removal_span(spans, index)
        return site.path, begin, end, ""
    return None


def _rename_keyword(text: str, site: CallSite, old: str, new: str) -> tuple[str, str]:
    """Renames the keyword argument old= of the call (positions re-found in the current text)."""
    lines = text.split("\n")
    if not 0 < site.line <= len(lines):
        return text, ""
    column = column_of(lines[site.line - 1], site.name, site.column)
    if column is None:
        return text, ""
    start = offset_of(text, site.line, column) + len(site.name)
    match = re.match(r"\s*\(", text[start:start + 100])
    if not match:
        return text, ""
    parsed = call_arguments(text, start + match.end() - 1, ".py")
    if parsed is None:
        return text, ""
    for begin, end in parsed[0]:
        found = re.match(rf"({re.escape(old)})(\s*=)(?!=)", text[begin:end])
        if found:
            return text[:begin] + new + text[begin + len(old):], f"  {site.path.name}:{site.line}"
    return text, ""


def _apply_edits(edits: list[tuple[Path, int, int, str]]) -> dict[Path, str]:
    by_file: dict[Path, list[tuple[int, int, str]]] = {}
    for path, begin, end, new_text in edits:
        items = by_file.setdefault(path.resolve(), [])
        if (begin, end, new_text) not in items:
            items.append((begin, end, new_text))
    result = {}
    for path, items in by_file.items():
        text = _source(path)
        items.sort()
        for previous, current in zip(items, items[1:]):
            if current[0] < previous[1]:
                raise RefactorRefused(f"overlapping changes in {path.name} (nested calls of the same function?): "
                                      "do this change by hand")
        for begin, end, new_text in reversed(items):
            text = text[:begin] + new_text + text[end:]
        result[path] = text
    return result


def _body_end_line(text: str, target: Target, python: bool) -> int:
    if python:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return target.line + 10_000
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == target.name and \
                    (node.lineno == target.line or any(d.lineno == target.line for d in node.decorator_list)):
                return node.end_lineno or node.lineno
        return target.line + 10_000
    # brace languages: the matching closing brace of the first "{" after the signature
    start = offset_of(text, target.line, target.column)
    brace = text.find("{", start)
    if brace < 0:
        return target.line
    depth = 0
    for index in range(brace, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text.count("\n", 0, index) + 1
    return target.line + 10_000
