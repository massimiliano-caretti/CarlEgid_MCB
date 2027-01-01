"""JavaScript / TypeScript through tree-sitter when installed."""

from __future__ import annotations

import re

from engine.coding.repo_index.extractors.facts import (
    CALL_KEYWORDS,
    DOC_CHARS,
    FileFacts,
    ImportFact,
    MAX_REFS_PER_FILE,
    RefFact,
    SIGNATURE_CHARS,
    SymbolFact,
)


# --------------------------------------------------------------------------- #
# JS / TS with tree-sitter
# --------------------------------------------------------------------------- #

def tree_sitter_available(language: str) -> bool:
    """True when a local tree-sitter grammar for the language can be loaded (never downloads one)."""
    from engine.coding.analysis import tree_sitter_grammars
    return tree_sitter_grammars.available(language) and tree_sitter_grammars.parser(language) is not None


def _ts_text(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None and node.text is not None else ""


def _leading_comment(node) -> str:
    previous = node.prev_named_sibling
    if previous is not None and previous.type == "comment" and previous.end_point[0] >= node.start_point[0] - 1:
        return _comment_text(_ts_text(previous))
    return ""


def _comment_text(raw: str) -> str:
    for line in raw.splitlines():
        cleaned = re.sub(r"^\s*(/\*\*?|\*/|\*|///?|#)\s?", "", line).replace("*/", "").strip()
        if cleaned and not cleaned.startswith("@"):
            return cleaned[:DOC_CHARS]
    return ""


def _tree_sitter_js(text: str, language: str) -> FileFacts:
    from engine.coding.analysis import tree_sitter_grammars

    source = text.encode("utf-8", errors="replace")
    tree = tree_sitter_grammars.parse(language, source)
    if tree is None:
        raise RuntimeError(f"no tree-sitter grammar for {language}")
    lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
    facts = FileFacts(language, source="treesitter")
    function_values = {"arrow_function", "function", "function_expression", "generator_function"}

    def line_text(row: int) -> str:
        return lines[row].strip()[:SIGNATURE_CHARS] if row < len(lines) else ""

    def add(node, name_node, kind: str, container: str, exported: bool, doc_node=None) -> SymbolFact:
        row = node.start_point[0]
        symbol = SymbolFact(_ts_text(name_node), kind, row + 1, node.end_point[0] + 1, container,
                            line_text(row).split("{")[0].strip() or line_text(row), _leading_comment(doc_node or node),
                            exported)
        facts.symbols.append(symbol)
        return symbol

    def visit(node, container: str, caller: str, exported: bool, class_kind: bool) -> None:
        for child in node.children:
            kind = child.type
            if kind == "export_statement":
                visit(child, container, caller, True, class_kind)
                continue
            if kind in ("function_declaration", "generator_function_declaration", "class_declaration",
                        "abstract_class_declaration", "interface_declaration", "type_alias_declaration",
                        "enum_declaration") and child.child_by_field_name("name") is not None:
                symbol_kind = {"function_declaration": "function", "generator_function_declaration": "function",
                               "interface_declaration": "interface", "type_alias_declaration": "type",
                               "enum_declaration": "enum"}.get(kind, "class")
                doc_node = node if node.type == "export_statement" else child
                symbol = add(child, child.child_by_field_name("name"), symbol_kind, container, exported, doc_node)
                if symbol_kind == "class":
                    heritage = next((c for c in child.children if c.type == "class_heritage"), None)
                    if heritage is not None:
                        for ident in _descendants(heritage, ("identifier", "type_identifier")):
                            facts.refs.append(RefFact(symbol.qualname, _ts_text(ident), ident.start_point[0] + 1, "", "inherit"))
                visit(child, symbol.qualname, symbol.qualname, exported, symbol_kind == "class")
                continue
            if kind == "method_definition" and child.child_by_field_name("name") is not None:
                name = _ts_text(child.child_by_field_name("name"))
                symbol = add(child, child.child_by_field_name("name"), "method", container,
                             exported and not name.startswith(("#", "_")))
                visit(child, container, symbol.qualname, False, False)
                continue
            if kind in ("lexical_declaration", "variable_declaration"):
                for declarator in (c for c in child.children if c.type == "variable_declarator"):
                    value = declarator.child_by_field_name("value")
                    name_node = declarator.child_by_field_name("name")
                    if value is not None and value.type in function_values and name_node is not None \
                            and name_node.type == "identifier":
                        doc_node = node if node.type == "export_statement" else child
                        symbol = add(child, name_node, "function", container, exported, doc_node)
                        visit(value, container, symbol.qualname, False, False)
                    elif value is not None and value.type == "class" and name_node is not None:
                        symbol = add(child, name_node, "class", container, exported)
                        visit(value, symbol.qualname, symbol.qualname, False, True)
                    elif value is not None:
                        if not container and name_node is not None and name_node.type == "identifier" \
                                and _ts_text(name_node).isupper():
                            add(child, name_node, "const", "", exported)
                        visit(declarator, container, caller, False, False)
                continue
            if kind == "import_statement":
                source_node = child.child_by_field_name("source") or next((c for c in child.children if c.type == "string"), None)
                names = [_ts_text(n) for n in _descendants(child, ("identifier",)) if n.parent is not None
                         and n.parent.type in ("import_clause", "import_specifier", "namespace_import")]
                if source_node is not None:
                    facts.imports.append(ImportFact(_string_value(_ts_text(source_node)), names, child.start_point[0] + 1))
                continue
            if kind == "call_expression":
                function = child.child_by_field_name("function")
                arguments = child.child_by_field_name("arguments")
                if function is not None:
                    if function.type == "identifier" and _ts_text(function) == "require" and arguments is not None:
                        string = next((c for c in arguments.children if c.type in ("string", "template_string")), None)
                        if string is not None:
                            facts.imports.append(ImportFact(_string_value(_ts_text(string)), [], child.start_point[0] + 1))
                    elif function.type == "import" and arguments is not None:
                        string = next((c for c in arguments.children if c.type == "string"), None)
                        if string is not None:
                            facts.imports.append(ImportFact(_string_value(_ts_text(string)), [], child.start_point[0] + 1))
                    else:
                        name, qualifier = _ts_callee(function)
                        if name and name not in CALL_KEYWORDS and len(facts.refs) < MAX_REFS_PER_FILE:
                            facts.refs.append(RefFact(caller, name, child.start_point[0] + 1, qualifier))
            elif kind == "new_expression":
                constructor = child.child_by_field_name("constructor")
                if constructor is not None:
                    name, qualifier = _ts_callee(constructor)
                    if name and len(facts.refs) < MAX_REFS_PER_FILE:
                        facts.refs.append(RefFact(caller, name, child.start_point[0] + 1, qualifier))
            if kind in ("export_clause",):
                continue
            if child.type == "string" and node.type == "export_statement":      # export { x } from './y'
                facts.imports.append(ImportFact(_string_value(_ts_text(child)), [], child.start_point[0] + 1))
                continue
            if child.child_count:
                visit(child, container, caller, False if kind not in ("program",) else exported, class_kind)

    visit(tree.root_node, "", "", False, False)
    return facts


def _descendants(node, types: tuple[str, ...]):
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in types:
            yield current
        stack.extend(reversed(current.children))


def _ts_callee(function) -> tuple[str, str]:
    if function.type in ("identifier", "type_identifier"):
        return _ts_text(function), ""
    if function.type == "member_expression":
        prop = function.child_by_field_name("property")
        obj = function.child_by_field_name("object")
        qualifier = _ts_text(obj) if obj is not None and obj.type == "identifier" else (
            _ts_text(obj.child_by_field_name("property")) if obj is not None and obj.type == "member_expression"
            and obj.child_by_field_name("property") is not None else "")
        return (_ts_text(prop) if prop is not None else ""), qualifier
    return "", ""


def _string_value(raw: str) -> str:
    return raw.strip().strip("'\"`")
