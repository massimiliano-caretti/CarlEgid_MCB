"""Python files through the ast module."""

from __future__ import annotations

import ast

from engine.coding.repo_index.extractors.facts import (
    DOC_CHARS,
    FileFacts,
    ImportFact,
    MAX_REFS_PER_FILE,
    RefFact,
    SIGNATURE_CHARS,
    SymbolFact,
)


# --------------------------------------------------------------------------- #
# Python (ast)
# --------------------------------------------------------------------------- #

def _py_signature(node) -> str:
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    arguments = ast.unparse(node.args)
    returns = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({arguments}){returns}"[:SIGNATURE_CHARS * 2]


def _first_doc_line(node) -> str:
    try:
        doc = ast.get_docstring(node, clean=True) or ""
    except Exception:
        doc = ""
    for line in doc.splitlines():
        if line.strip():
            return line.strip()[:DOC_CHARS]
    return ""


def _python(text: str) -> FileFacts:
    tree = ast.parse(text)
    facts = FileFacts("python", source="ast")
    exported_names: set[str] | None = None
    for node in tree.body:                                   # __all__ restricts what is public
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                exported_names = {e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}

    def public(name: str, container: str) -> bool:
        if name.startswith("_") and not (name.startswith("__") and name.endswith("__")):
            return False
        if not container and exported_names is not None:
            return name in exported_names
        return True

    handled: set[int] = set()        # decorators and defaults, counted once in the enclosing scope (review 2026-10-29)

    def visit(node, stack: list[tuple[str, bool, str]]) -> None:
        """stack: (qualname, exported, kind) of the enclosing definitions."""
        container = stack[-1][0] if stack else ""
        for child in ast.iter_child_nodes(node):
            if id(child) in handled:
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                is_class = isinstance(child, ast.ClassDef)
                kind = "class" if is_class else ("method" if stack and stack[-1][2] == "class" else "function")
                parent_exported = stack[-1][1] if stack else True
                exported = parent_exported and public(child.name, container) and not (stack and stack[-1][2] != "class")
                symbol = SymbolFact(child.name, kind, child.lineno, getattr(child, "end_lineno", child.lineno) or child.lineno,
                                    container, _py_signature(child), _first_doc_line(child), exported)
                facts.symbols.append(symbol)
                for decorator in child.decorator_list:
                    _python_calls(decorator, container, facts)
                    handled.add(id(decorator))
                if is_class:
                    for base in child.bases:
                        name, qualifier = _callee_name(base)
                        if name:
                            facts.refs.append(RefFact(symbol.qualname, name, child.lineno, qualifier, "inherit"))
                else:
                    for default in [*child.args.defaults, *child.args.kw_defaults]:
                        if default is not None:
                            _python_calls(default, container, facts)
                            handled.add(id(default))
                stack.append((symbol.qualname, exported, kind))
                visit(child, stack)
                stack.pop()
            elif isinstance(child, ast.Import):
                for alias in child.names:
                    facts.imports.append(ImportFact(alias.name, [alias.asname or alias.name.split(".")[0]], child.lineno))
            elif isinstance(child, ast.ImportFrom):
                facts.imports.append(ImportFact(child.module or "", [a.name for a in child.names], child.lineno,
                                                level=child.level or 0))
            elif isinstance(child, ast.Call):
                _python_call(child, container, facts)
                visit(child, stack)
            else:
                if not stack and isinstance(child, (ast.Assign, ast.AnnAssign)):
                    targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                    for target in targets:
                        if isinstance(target, ast.Name) and target.id.isupper() and len(target.id) > 1:
                            value = ast.unparse(child.value) if child.value is not None else ""
                            facts.symbols.append(SymbolFact(
                                target.id, "const", child.lineno, getattr(child, "end_lineno", child.lineno) or child.lineno,
                                "", f"{target.id} = {value[:60]}{'...' if len(value) > 60 else ''}", "",
                                public(target.id, "")))
                visit(child, stack)

    visit(tree, [])
    facts.refs = facts.refs[:MAX_REFS_PER_FILE]
    return facts


def _callee_name(func) -> tuple[str, str]:
    if isinstance(func, ast.Name):
        return func.id, ""
    if isinstance(func, ast.Attribute):
        base = func.value
        qualifier = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
        return func.attr, qualifier
    if isinstance(func, ast.Subscript):                     # Generic[T]
        return _callee_name(func.value)
    return "", ""


def _python_call(node: ast.Call, caller: str, facts: FileFacts) -> None:
    name, qualifier = _callee_name(node.func)
    if name and len(facts.refs) < MAX_REFS_PER_FILE:
        facts.refs.append(RefFact(caller, name, node.lineno, qualifier))


def _python_calls(node, caller: str, facts: FileFacts) -> None:
    if isinstance(node, (ast.Name, ast.Attribute)):
        name, qualifier = _callee_name(node)
        if name:
            facts.refs.append(RefFact(caller, name, getattr(node, "lineno", 0), qualifier))
        return
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            _python_call(child, caller, facts)
