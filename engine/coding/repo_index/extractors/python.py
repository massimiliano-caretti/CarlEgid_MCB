"""Python files through the ast module.

One pass over the tree with a dispatch table by node type (PERF-5): each node type maps to what the pass does with
it (a definition, an import, a call, a module-level assignment, or nothing) and to the fields that can hold nodes,
so leaves (names, constants, contexts, operators) are never entered and no generic NodeVisitor / iter_child_nodes
runs. The order of the facts is the order of the former generic visit: a pre-order walk of the fields in their
declared order, decorators and the defaults of a definition counted once in the enclosing scope.
"""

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


# What the pass does with a node met as a child
_PLAIN, _DEF, _IMPORT, _IMPORT_FROM, _CALL, _ASSIGN = range(6)
_KINDS = {
    ast.FunctionDef: _DEF, ast.AsyncFunctionDef: _DEF, ast.ClassDef: _DEF,
    ast.Import: _IMPORT, ast.ImportFrom: _IMPORT_FROM, ast.Call: _CALL, ast.Assign: _ASSIGN, ast.AnnAssign: _ASSIGN,
}
# Fields that never hold a node that can contain a fact (identifiers, numbers, contexts, operators)
_SCALAR_FIELDS = frozenset({
    "arg", "asname", "attr", "conversion", "ctx", "id", "is_async", "kind", "kwd_attrs", "level", "lineno", "module",
    "n", "s", "name", "names", "op", "ops", "rest", "simple", "tag", "type_comment",
})
_LEAF_TYPES = (ast.Constant, ast.MatchSingleton)            # their "value" is a Python constant, not a node
# A definition's own children, in field order, without the decorators and the defaults (counted in the enclosing
# scope); the arguments node of a function is entered without its defaults.
_CLASS_FIELDS = ("bases", "keywords", "body", "type_params")
_FUNCTION_FIELDS = ("body", "returns", "type_params")
_ARGUMENT_FIELDS = ("posonlyargs", "args", "vararg", "kwonlyargs", "kwarg")
_INFO: dict[type, tuple[int, tuple[str, ...]]] = {}


def _info(node_type: type) -> tuple[int, tuple[str, ...]]:
    """(what to do, fields holding nodes) of a node type; empty fields: a leaf, never entered."""
    found = _INFO.get(node_type)
    if found is None:
        if issubclass(node_type, ast.AST) and not issubclass(node_type, _LEAF_TYPES):
            fields = tuple(f for f in node_type._fields if f not in _SCALAR_FIELDS)
        else:
            fields = ()
        found = _INFO[node_type] = (_KINDS.get(node_type, _PLAIN), fields)
    return found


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

    symbols, imports, refs = facts.symbols, facts.imports, facts.refs
    info_of = _INFO.get
    name_type, attribute_type = ast.Name, ast.Attribute

    def walk(node, fields: tuple[str, ...], scope: tuple[str, bool, str] | None) -> None:
        """The children of node in `fields`; scope: (qualname, exported, kind) of the enclosing definition."""
        container = scope[0] if scope is not None else ""
        for field in fields:
            value = getattr(node, field, None)
            for child in (value if type(value) is list else (value,)):
                if child is None:
                    continue
                info = info_of(type(child)) or _info(type(child))
                kind = info[0]
                if kind == _PLAIN:
                    if info[1]:
                        walk(child, info[1], scope)
                elif kind == _CALL:
                    func = child.func
                    if type(func) is name_type:
                        name, qualifier = func.id, ""
                    elif type(func) is attribute_type:
                        base = func.value
                        name = func.attr
                        qualifier = base.id if type(base) is name_type else (
                            base.attr if type(base) is attribute_type else "")
                    else:
                        name, qualifier = _callee_name(func)
                    if name and len(refs) < MAX_REFS_PER_FILE:
                        refs.append(RefFact(container, name, child.lineno, qualifier))
                    walk(child, info[1], scope)
                elif kind == _DEF:
                    _definition(child, scope, container)
                elif kind == _IMPORT:
                    for alias in child.names:
                        imports.append(ImportFact(alias.name, [alias.asname or alias.name.split(".")[0]], child.lineno))
                elif kind == _IMPORT_FROM:
                    imports.append(ImportFact(child.module or "", [a.name for a in child.names], child.lineno,
                                              level=child.level or 0))
                else:                                                   # an assignment: a constant at module level
                    if scope is None:
                        _constants(child)
                    walk(child, info[1], scope)

    def _definition(child, scope, container: str) -> None:
        is_class = type(child) is ast.ClassDef
        kind = "class" if is_class else ("method" if scope is not None and scope[2] == "class" else "function")
        parent_exported = scope[1] if scope is not None else True
        exported = parent_exported and public(child.name, container) and not (scope is not None and scope[2] != "class")
        symbol = SymbolFact(child.name, kind, child.lineno, getattr(child, "end_lineno", child.lineno) or child.lineno,
                            container, _py_signature(child), _first_doc_line(child), exported)
        symbols.append(symbol)
        for decorator in child.decorator_list:
            _python_calls(decorator, container, facts)
        inner = (symbol.qualname, exported, kind)
        if is_class:
            for base in child.bases:
                name, qualifier = _callee_name(base)
                if name:
                    refs.append(RefFact(symbol.qualname, name, child.lineno, qualifier, "inherit"))
            walk(child, _CLASS_FIELDS, inner)
        else:
            for default in [*child.args.defaults, *child.args.kw_defaults]:
                if default is not None:
                    _python_calls(default, container, facts)
            walk(child.args, _ARGUMENT_FIELDS, inner)
            walk(child, _FUNCTION_FIELDS, inner)

    def _constants(child) -> None:
        targets = child.targets if isinstance(child, ast.Assign) else [child.target]
        for target in targets:
            if isinstance(target, ast.Name) and target.id.isupper() and len(target.id) > 1:
                value = ast.unparse(child.value) if child.value is not None else ""
                symbols.append(SymbolFact(
                    target.id, "const", child.lineno, getattr(child, "end_lineno", child.lineno) or child.lineno,
                    "", f"{target.id} = {value[:60]}{'...' if len(value) > 60 else ''}", "",
                    public(target.id, "")))

    walk(tree, _info(type(tree))[1], None)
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
