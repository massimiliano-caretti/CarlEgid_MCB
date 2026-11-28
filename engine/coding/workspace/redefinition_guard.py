"""
A Python edit that defines a class or function a second time in the same scope (engine/coding/workspace/edit_guard.py
asks it once the new content parses).

Live 2026-11-17 (chat 00000000, FACE_TAG, qwen3.5:9b): "add _load_opencv_haar() and _detect_faces_opencv_haar()" was
written as a new `class FaceDetector:` holding the two methods, above the real one. The file parsed, the edit went
through, and Python kept only the second class: the new methods were silently lost.

The rule: an edit is refused when a name defined in one scope (the module, or one class's body) appears there MORE
times after the edit than before. A name already defined twice before stays editable. Not counted: definitions with
an attribute decorator (@x.setter, @f.register) or @overload, which repeat a name on purpose, and definitions inside
if / try / functions (alternative versions).
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict

NOTE = ("{kind} {name} would be defined {count} times in {file} (lines {lines}): Python keeps only the last one, so "
        "everything in the earlier ones is lost. {fix}")
FIX_CLASS = "Add the new code INSIDE the existing class (edit it where it is) instead of writing `class {name}` again."
FIX_DEF = "Edit the existing definition, or give the new one another name, instead of writing `def {name}` again."


def _repeatable(node: ast.AST) -> bool:
    return any(isinstance(d, ast.Attribute) or (isinstance(d, ast.Name) and d.id == "overload")
               or (isinstance(d, ast.Attribute) and d.attr == "overload") for d in getattr(node, "decorator_list", []))


def definitions(text: str) -> dict[tuple[str, str], list[int]]:
    """{(scope, name): [lines]} of the classes / functions of the module and of each top-level class."""
    found: dict[tuple[str, str], list[int]] = defaultdict(list)
    try:
        tree = ast.parse(text or "")
    except (SyntaxError, ValueError):
        return {}
    scopes = [("", tree.body)] + [(node.name, node.body) for node in tree.body if isinstance(node, ast.ClassDef)]
    for scope, body in scopes:
        for node in body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and not _repeatable(node):
                found[(scope, node.name)].append(node.lineno)
    return found


# The definition lines at the top level and one indent in, per scope: when no name repeats in its scope, nothing is
# parsed (a regex pass over the lines; the ast only for a candidate)
HEADER = re.compile(r"^([ \t]*)(?:async[ \t]+)?(class|def)[ \t]+(\w+)", re.MULTILINE)


def _repeats(text: str) -> bool:
    seen: set[tuple[str, str]] = set()
    scope = ""
    for indent, keyword, name in HEADER.findall(text or ""):
        if not indent:
            key = ("", name)
            scope = name if keyword == "class" else ""
        elif scope and len(indent.expandtabs(4)) <= 4:
            key = (scope, name)
        else:
            continue
        if key in seen:
            return True
        seen.add(key)
    return False


def check(file_name: str, before: str | None, after: str) -> str | None:
    """The refusal when the edit adds a second definition of a name in its scope (None = fine)."""
    if not _repeats(after):
        return None                                      # the common case: a regex pass, no ast (large files)
    new = definitions(after)
    old = definitions(before or "")
    for (scope, name), lines in new.items():
        if len(lines) > 1 and len(lines) > len(old.get((scope, name), [])):
            is_class = not scope and _is_class(after, name)
            kind = "Class" if is_class else ("Method" if scope else "Function")
            fix = (FIX_CLASS if is_class else FIX_DEF).format(name=name)
            return NOTE.format(kind=kind, name=f"{scope}.{name}" if scope else name, count=len(lines),
                               file=file_name, lines=", ".join(map(str, lines)), fix=fix)
    return None


def _is_class(text: str, name: str) -> bool:
    tree = ast.parse(text)
    return any(isinstance(node, ast.ClassDef) and node.name == name for node in tree.body)


__all__ = ["check", "definitions"]
