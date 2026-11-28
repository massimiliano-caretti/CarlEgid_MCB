"""
Shared pieces of the refactor tool (refactor.py): the refusal, the engine record, file helpers, jedi's rename and
references for Python without a language server, the post-check of leftovers and the Python move through the AST
(import statements rewritten without a language server).
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

from engine.coding.analysis.code_map import source_files
from engine.coding.lsp.edits import EditPlan, plan_from_texts
from engine.coding.lsp.navigation import Target, code_occurrences
from engine.coding.lsp.protocol import offset_of
from engine.coding.lsp.servers import LANGUAGES, language_for_path

PYTHON_SUFFIXES = {".py", ".pyi", ".pyw"}
MAX_LEFTOVERS = 15
MAX_CALL_SITES_SHOWN = 25
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
TYPE_FIRST_LANGUAGES = {"c", "java", "csharp"}       # "int count" (the name is the LAST identifier)
PARAM_MODIFIERS = {"public", "private", "protected", "readonly", "override", "final", "const", "mut", "ref", "out", "in",
                   "var", "val", "let"}


class RefactorRefused(Exception):
    """The refactor is not safe as asked: the message says why and what to give instead."""


@dataclass
class Engine:
    kind: str                     # lsp | jedi
    client: object | None = None
    label: str = ""


def _suffix_set(language: str | None) -> set[str]:
    return set(LANGUAGES.get(language or "", ()))


def _is_python(path: Path) -> bool:
    return path.suffix.lower() in PYTHON_SUFFIXES


def _rel(path: Path, root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _source(path: Path) -> str:
    """File text exactly as on disk (line ends kept: offsets and rewrites must not turn CRLF into LF)."""
    return path.read_bytes().decode("utf-8")


def _int(value) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _text_at(location) -> str:
    try:
        lines = location.path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    if location.line != location.end_line or not (0 < location.line <= len(lines)):
        return ""
    return lines[location.line - 1][location.column - 1:location.end_column - 1]


def _line_column(text: str, offset: int) -> tuple[int, int]:
    line = text.count("\n", 0, offset) + 1
    start = text.rfind("\n", 0, offset) + 1
    return line, offset - start + 1


def _jedi_rename_plan(target: Target, new_name: str, root: Path) -> EditPlan:
    import jedi
    from jedi.api.exceptions import RefactoringError

    project = jedi.Project(str(root))
    script = jedi.Script(path=str(target.path), project=project)
    names = script.goto(target.line, target.column - 1)
    if not names:
        raise RefactorRefused(f"jedi cannot resolve '{target.name}' at {target.where(root)}: give the exact line and column")
    for name in names:
        if name.in_builtin_module() or (name.module_path and not Path(name.module_path).resolve().is_relative_to(root.resolve())):
            raise RefactorRefused(f"'{target.name}' is defined outside the project ({name.module_path or name.module_name}): "
                                  "renaming it would break the code that uses the library")
    try:
        refactoring = script.rename(target.line, target.column - 1, new_name=new_name)
    except RefactoringError as exc:
        raise RefactorRefused(f"jedi cannot rename it: {exc}") from exc
    texts = {Path(path): changed.get_new_code() for path, changed in refactoring.get_changed_files().items()}
    renames = [(Path(a), Path(b)) for a, b in refactoring.get_renames()]
    if renames:                                                   # module renames: the texts are keyed by the old path
        moved = {Path(a).resolve(): Path(b) for a, b in renames}
        texts = {moved.get(p.resolve(), p): t for p, t in texts.items()}
    return plan_from_texts(texts, renames)


def _jedi_references(target: Target, root: Path) -> list[Target]:
    import jedi

    project = jedi.Project(str(root))
    script = jedi.Script(path=str(target.path), project=project)
    found = []
    for reference in script.get_references(target.line, target.column - 1, include_builtins=False):
        if not reference.module_path:
            continue
        if reference.is_definition() and reference.line == target.line and \
                Path(reference.module_path).resolve() == target.path.resolve():
            continue
        found.append(Target(Path(reference.module_path), reference.line, reference.column + 1, reference.name,
                            source="jedi"))
    return found


def leftover_report(root: Path, old_name: str, origin: Path, keyword_only: bool = False) -> str:
    """Post-check: code-only whole-word occurrences of the old name left in the project's files of the same language."""
    language = language_for_path(origin)
    suffixes = _suffix_set(language) or {origin.suffix.lower()}
    files = [p for p in source_files(root) if p.suffix.lower() in suffixes]
    found = code_occurrences(root, old_name, files)
    if keyword_only:
        pattern = re.compile(rf"(?<![\w$]){re.escape(old_name)}\s*=(?!=)")
        found = [item for item in found if pattern.search(item[2])]
    if not found:
        return f"Post-check: no occurrence of '{old_name}' left in the code ({len(files)} files searched)."
    rows = "\n".join(f"  {_rel(path, root)}:{line}: {text[:120]}" for path, line, text in found[:MAX_LEFTOVERS])
    more = f"\n  ... {len(found) - MAX_LEFTOVERS} more" if len(found) > MAX_LEFTOVERS else ""
    return (f"Post-check: {len(found)} possible leftover(s) of '{old_name}' in the code (they may be other symbols that "
            f"share the name, e.g. locals or attributes of other classes; check each):\n{rows}{more}")


# --------------------------------------------------------------------------- #
# Python move without a language server: import statements through the AST
# --------------------------------------------------------------------------- #

def _module_name(root: Path, path: Path) -> str:
    parts = list(path.resolve().relative_to(root.resolve()).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_move_plan(root: Path, old: Path, new: Path) -> tuple[EditPlan, list[str]]:
    from engine.coding.verification.symbol_check import _absolute_module

    root = root.resolve()
    old, new = old.resolve(), new.resolve()
    if not new.is_relative_to(root):
        raise RefactorRefused("the destination must be inside the project")
    old_module, new_module = _module_name(root, old), _module_name(root, new)
    new_parent, _, new_last = new_module.rpartition(".")
    texts: dict[Path, str] = {}
    blockers: list[str] = []
    for path in [p for p in source_files(root) if p.suffix == ".py"]:
        try:
            text = _source(path)
            tree = ast.parse(text)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        relative = str(path.resolve().relative_to(root))
        moved_file = path.resolve() == old
        replacements: list[tuple[int, int, str]] = []
        lines = text.split("\n")
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                absolute = _absolute_module(node, relative)
                if absolute is None:
                    continue
                statement = None
                if absolute == old_module or absolute.startswith(old_module + "."):
                    statement = ast.ImportFrom(module=new_module + absolute[len(old_module):], names=node.names, level=0)
                    statement = ast.unparse(statement)
                elif any(f"{absolute}.{alias.name}" == old_module for alias in node.names):
                    moved = [a for a in node.names if f"{absolute}.{a.name}" == old_module]
                    kept = [a for a in node.names if a not in moved]
                    pieces = [ast.unparse(ast.ImportFrom(module=node.module, names=kept, level=node.level))] if kept else []
                    for alias in moved:
                        bound = alias.asname or alias.name
                        suffix = "" if bound == new_last else f" as {bound}"
                        pieces.append(f"from {new_parent} import {new_last}{suffix}" if new_parent
                                      else f"import {new_last}{suffix}")
                    indent = lines[node.lineno - 1][:node.col_offset]
                    statement = f"\n{indent}".join(pieces)
                elif moved_file and node.level and old.parent != new.parent:
                    # a relative import of the moved file itself: absolute, so it keeps working from the new place
                    statement = ast.unparse(ast.ImportFrom(module=absolute, names=node.names, level=0))
                if statement is not None:
                    replacements.append((offset_of(text, node.lineno, node.col_offset + 1),
                                         offset_of(text, node.end_lineno, node.end_col_offset + 1), statement))
            elif isinstance(node, ast.Import):
                aliases = []
                changed = False
                for alias in node.names:
                    if alias.name == old_module or alias.name.startswith(old_module + "."):
                        if alias.asname:
                            aliases.append(ast.alias(name=new_module + alias.name[len(old_module):], asname=alias.asname))
                            changed = True
                        elif "." not in old_module and alias.name == old_module:
                            aliases.append(ast.alias(name=new_module, asname=old_module if new_module != old_module else None))
                            changed = True
                        else:
                            blockers.append(f"{relative}:{node.lineno}: {lines[node.lineno - 1].strip()}")
                            aliases.append(alias)
                    else:
                        aliases.append(alias)
                if changed:
                    replacements.append((offset_of(text, node.lineno, node.col_offset + 1),
                                         offset_of(text, node.end_lineno, node.end_col_offset + 1),
                                         ast.unparse(ast.Import(names=aliases))))
        if replacements:
            for begin, end, statement in sorted(replacements, reverse=True):
                text = text[:begin] + statement + text[end:]
            texts[new if moved_file else path.resolve()] = text
    return plan_from_texts(texts, [(old, new)]), blockers


def _module_leftovers(root: Path, old_module: str, new: Path) -> str:
    """Post-check of a Python move: the old dotted module name anywhere in the project's Python files (strings too)."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(old_module)}(?![\w])")
    found = []
    for path in [p for p in source_files(root) if p.suffix == ".py"]:
        try:
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if pattern.search(line):
                    found.append(f"  {_rel(path, root)}:{number}: {line.strip()[:120]}")
        except OSError:
            continue
    if not found:
        return f"Post-check: the old module name '{old_module}' no longer appears in the project."
    return (f"Post-check: '{old_module}' still appears {len(found)} time(s) (strings such as mock.patch targets, "
            f"docs or dynamic imports are not updated automatically):\n" + "\n".join(found[:MAX_LEFTOVERS]))
