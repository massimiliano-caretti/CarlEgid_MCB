"""Other languages through tree-sitter grammars when installed."""

from __future__ import annotations

import bisect
import re

from engine.coding.repo_index.extractors.facts import (
    FileFacts,
    ImportFact,
    MAX_REFS_PER_FILE,
    RefFact,
    SIGNATURE_CHARS,
    SymbolFact,
)
from engine.coding.repo_index.extractors.tree_sitter_js import _descendants, _string_value
from engine.coding.repo_index.extractors.regex import _doc_before, _exported


# --------------------------------------------------------------------------- #
# Go, Rust, Java, Kotlin, C#, C, C++, PHP, Ruby with tree-sitter
# --------------------------------------------------------------------------- #

TREE_SITTER_LANGUAGES = {"go", "rust", "java", "kotlin", "csharp", "c", "cpp", "php", "ruby"}
# Definition node -> symbol kind ("?" = decided by _ts_definition from the node)
TS_DEFINITIONS: dict[str, dict[str, str]] = {
    "go": {"function_declaration": "function", "method_declaration": "method", "type_spec": "?", "type_alias": "type"},
    "rust": {"function_item": "function", "function_signature_item": "function", "struct_item": "struct",
             "enum_item": "enum", "union_item": "struct", "trait_item": "trait", "impl_item": "impl", "mod_item": "?",
             "macro_definition": "function", "type_item": "type", "const_item": "const", "static_item": "const"},
    "java": {"class_declaration": "class", "interface_declaration": "interface", "enum_declaration": "enum",
             "record_declaration": "class", "annotation_type_declaration": "interface", "method_declaration": "method",
             "constructor_declaration": "method"},
    "kotlin": {"class_declaration": "?", "object_declaration": "class", "function_declaration": "function"},
    "csharp": {"class_declaration": "class", "interface_declaration": "interface", "struct_declaration": "struct",
               "enum_declaration": "enum", "record_declaration": "class", "method_declaration": "method",
               "constructor_declaration": "method", "local_function_statement": "function"},
    "c": {"function_definition": "function", "struct_specifier": "struct", "union_specifier": "struct",
          "enum_specifier": "enum", "type_definition": "type", "preproc_function_def": "function"},
    "php": {"class_declaration": "class", "interface_declaration": "interface", "trait_declaration": "trait",
            "enum_declaration": "enum", "method_declaration": "method", "function_definition": "function"},
    "ruby": {"class": "class", "module": "module", "method": "method", "singleton_method": "method"},
}
TS_CALLS = {
    "go": {"call_expression"}, "rust": {"call_expression", "macro_invocation"},
    "java": {"method_invocation"}, "kotlin": {"call_expression"}, "csharp": {"invocation_expression"},
    "c": {"call_expression"}, "cpp": {"call_expression"},
    "php": {"function_call_expression", "member_call_expression", "scoped_call_expression",
            "nullsafe_member_call_expression"},
    "ruby": {"call"},
}
TS_INSTANTIATIONS = {"go": {"composite_literal"}, "rust": {"struct_expression"}, "java": {"object_creation_expression"},
                     "csharp": {"object_creation_expression"}, "cpp": {"new_expression"},
                     "php": {"object_creation_expression"}}
TS_INHERITANCE = {"java": {"superclass", "super_interfaces", "extends_interfaces"}, "kotlin": {"delegation_specifier"},
                  "csharp": {"base_list"}, "cpp": {"base_class_clause"}, "php": {"base_clause", "class_interface_clause"},
                  "ruby": {"superclass"}}
TS_NAME_TYPES = {"identifier", "type_identifier", "field_identifier", "simple_identifier", "constant", "name",
                 "namespace_identifier", "property_identifier"}
TS_CONTAINERS = {"class", "interface", "struct", "enum", "trait", "impl", "module"}
RUBY_IMPORTS = {"require", "require_relative", "load"}
PHP_INCLUDES = {"include_expression", "include_once_expression", "require_expression", "require_once_expression"}


class _TsSource:
    """Text and line numbers of a parsed file (lines from byte offsets: no Node.start_point on huge trees)."""

    def __init__(self, text: str):
        self.text = text
        self.data = text.encode("utf-8", errors="replace")
        self.lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
        self.starts = [0] + [m.end() for m in re.finditer(b"\n", self.data)]

    def line(self, node) -> int:
        return bisect.bisect_right(self.starts, node.start_byte)

    def end_line(self, node) -> int:
        end = max(node.end_byte - 1, node.start_byte)
        return bisect.bisect_right(self.starts, end)

    def of(self, node) -> str:
        return self.data[node.start_byte:node.end_byte].decode("utf-8", errors="replace") if node is not None else ""

    def line_text(self, number: int) -> str:
        return self.lines[number - 1] if 0 < number <= len(self.lines) else ""


def _first_named(node, types: set[str] | tuple[str, ...]):
    return next((child for child in node.named_children if child.type in types), None)


def _last_name(source: _TsSource, node) -> str:
    """Bare name of a (possibly qualified / generic) name node: 'a::b::C<T>' -> 'C'."""
    if node is None:
        return ""
    if node.type in TS_NAME_TYPES:
        return source.of(node)
    for field_name in ("name", "field", "type"):
        child = node.child_by_field_name(field_name)
        if child is not None and child is not node:
            found = _last_name(source, child)
            if found:
                return found
    names = [child for child in node.named_children if child.type in TS_NAME_TYPES]
    if names:
        return source.of(names[-1])
    for child in reversed(node.named_children):
        if child.type not in ("type_arguments", "template_argument_list", "argument_list", "arguments",
                              "value_arguments", "call_suffix"):
            found = _last_name(source, child)
            if found:
                return found
    return ""


def _c_declarator_name(source: _TsSource, node) -> tuple[str, str]:
    """(name, qualifier) of a C/C++ function declarator chain (pointer / reference declarators, Class::name)."""
    current = node
    for _ in range(12):
        if current is None:
            return "", ""
        if current.type in ("identifier", "field_identifier", "destructor_name", "operator_name"):
            return source.of(current), ""
        if current.type == "qualified_identifier":
            scope = current.child_by_field_name("scope")
            name_node = current.child_by_field_name("name")
            if name_node is not None and name_node.type == "qualified_identifier":
                inner, inner_scope = _c_declarator_name(source, name_node)
                return inner, ".".join(p for p in (source.of(scope) if scope is not None else "", inner_scope) if p)
            return (source.of(name_node) if name_node is not None else ""), (source.of(scope) if scope is not None else "")
        current = current.child_by_field_name("declarator") or _first_named(
            current, ("function_declarator", "pointer_declarator", "reference_declarator", "identifier",
                      "qualified_identifier", "field_identifier"))
    return "", ""


def _ts_definition(source: _TsSource, node, language: str, kind: str) -> tuple[str, str, str] | None:
    """(name, kind, explicit container) of a definition node, None when it is not one (prototype, anonymous...)."""
    name_node = node.child_by_field_name("name")
    container = ""
    if language == "go":
        if node.type == "type_spec":
            body = node.child_by_field_name("type")
            kind = {"struct_type": "struct", "interface_type": "interface"}.get(body.type if body is not None else "", "type")
        elif node.type == "method_declaration":
            receiver = node.child_by_field_name("receiver")
            names = [source.of(n) for n in _descendants(receiver, ("type_identifier",))] if receiver is not None else []
            container = names[0] if names else ""
    elif language == "rust":
        if node.type == "impl_item":
            name_node = node.child_by_field_name("type")
            return (_last_name(source, name_node), "impl", "") if name_node is not None else None
        if node.type == "mod_item":
            if node.child_by_field_name("body") is None:
                return None                                   # `mod x;` is an import
            kind = "module"
    elif language == "kotlin":
        name_node = _first_named(node, ("type_identifier", "simple_identifier"))
        if node.type == "class_declaration":
            kind = "interface" if any(child.type == "interface" for child in node.children) else "class"
    elif language in ("c", "cpp"):
        if node.type == "function_definition":
            name, qualifier = _c_declarator_name(source, node.child_by_field_name("declarator"))
            if not name:
                return None
            return name, ("method" if qualifier else "function"), qualifier.replace("::", ".")
        if node.type == "type_definition":
            declarator = node.child_by_field_name("declarator")
            return (_last_name(source, declarator), "type", "") if declarator is not None else None
        if node.type in ("struct_specifier", "union_specifier", "enum_specifier", "class_specifier"):
            if node.child_by_field_name("body") is None:
                return None                                   # a use of the type, not its definition
    elif language == "ruby":
        if node.type in ("class", "module") and name_node is not None:
            return source.of(name_node).replace("::", "."), kind, ""
    if name_node is None:
        return None
    name = source.of(name_node) if name_node.type in TS_NAME_TYPES else _last_name(source, name_node)
    if not name:
        return None
    return name, kind, container


def _ts_generic_callee(source: _TsSource, node, language: str) -> tuple[str, str]:
    """(callee, qualifier) of a call node."""
    def qualifier_of(target) -> str:
        if target is None:
            return ""
        if target.type in TS_NAME_TYPES or target.type in ("self", "this", "variable_name"):
            text = source.of(target)
            return text.lstrip("$")
        last = _last_name(source, target)
        return last
    if language == "go":
        function = node.child_by_field_name("function")
        if function is None:
            return "", ""
        if function.type == "selector_expression":
            return source.of(function.child_by_field_name("field")), qualifier_of(function.child_by_field_name("operand"))
        return (source.of(function), "") if function.type == "identifier" else (_last_name(source, function), "")
    if language == "rust":
        if node.type == "macro_invocation":
            return _last_name(source, node.child_by_field_name("macro")), ""
        function = node.child_by_field_name("function")
        if function is None:
            return "", ""
        if function.type == "field_expression":
            return source.of(function.child_by_field_name("field")), qualifier_of(function.child_by_field_name("value"))
        if function.type == "scoped_identifier":
            path = function.child_by_field_name("path")
            return source.of(function.child_by_field_name("name")), _last_name(source, path) if path is not None else ""
        if function.type == "generic_function":
            return _ts_callee_inner(source, function.child_by_field_name("function"))
        return (source.of(function), "") if function.type == "identifier" else ("", "")
    if language == "java":
        return source.of(node.child_by_field_name("name")), qualifier_of(node.child_by_field_name("object"))
    if language == "kotlin":
        target = node.named_children[0] if node.named_children else None
        if target is None:
            return "", ""
        if target.type == "simple_identifier":
            return source.of(target), ""
        if target.type == "navigation_expression":
            suffix = target.named_children[-1] if target.named_children else None
            name = _last_name(source, suffix) if suffix is not None else ""
            head = target.named_children[0] if target.named_children else None
            return name, (source.of(head) if head is not None and head.type == "simple_identifier" else "")
        return "", ""
    if language == "csharp":
        function = node.child_by_field_name("function")
        if function is None:
            return "", ""
        if function.type == "member_access_expression":
            return _last_name(source, function.child_by_field_name("name")), qualifier_of(function.child_by_field_name("expression"))
        return _last_name(source, function), ""
    if language in ("c", "cpp"):
        function = node.child_by_field_name("function")
        if function is None:
            return "", ""
        if function.type == "field_expression":
            return source.of(function.child_by_field_name("field")), qualifier_of(function.child_by_field_name("argument"))
        if function.type == "qualified_identifier":
            scope = function.child_by_field_name("scope")
            return _last_name(source, function.child_by_field_name("name")), source.of(scope) if scope is not None else ""
        if function.type in ("identifier", "template_function"):
            return _last_name(source, function), ""
        return "", ""
    if language == "php":
        if node.type == "function_call_expression":
            return _last_name(source, node.child_by_field_name("function")), ""
        scope = node.child_by_field_name("scope") or node.child_by_field_name("object")
        return _last_name(source, node.child_by_field_name("name")), qualifier_of(scope)
    if language == "ruby":
        method = node.child_by_field_name("method")
        if method is None:
            return "", ""
        return source.of(method), qualifier_of(node.child_by_field_name("receiver"))
    return "", ""


def _ts_callee_inner(source: _TsSource, function) -> tuple[str, str]:
    if function is None:
        return "", ""
    if function.type == "scoped_identifier":
        path = function.child_by_field_name("path")
        return source.of(function.child_by_field_name("name")), _last_name(source, path) if path is not None else ""
    return _last_name(source, function), ""


def _string_content(source: _TsSource, node) -> str:
    for child in _descendants(node, ("string_content", "interpreted_string_literal_content", "raw_string_literal_content",
                                     "string_fragment", "system_lib_string")):
        return source.of(child).strip("<>")
    return _string_value(source.of(node))


def _ts_imports(source: _TsSource, node, language: str) -> list[ImportFact] | None:
    """Imports of an import node (None: not an import node)."""
    line = source.line(node)
    kind = node.type
    if language == "go" and kind == "import_spec":
        path = node.child_by_field_name("path")
        return [ImportFact(_string_content(source, path), [], line)] if path is not None else []
    if language == "rust":
        if kind == "mod_item" and node.child_by_field_name("body") is None:
            name = node.child_by_field_name("name")
            return [ImportFact(f"self::{source.of(name)}", [], line)] if name is not None else []
        if kind == "use_declaration":
            argument = node.child_by_field_name("argument")
            if argument is None:
                return []
            if argument.type == "use_as_clause":
                argument = argument.child_by_field_name("path") or argument
            if argument.type == "scoped_use_list":
                path = argument.child_by_field_name("path")
                listing = argument.child_by_field_name("list")
                names = []
                for item in (listing.named_children if listing is not None else []):
                    target = item.child_by_field_name("path") if item.type == "use_as_clause" else item
                    name = _last_name(source, target) if target is not None and target.type != "self" else ""
                    if name:
                        names.append(name)
                return [ImportFact(source.of(path) if path is not None else "", names, line)]
            if argument.type == "use_wildcard":
                text = source.of(argument)
                return [ImportFact(text[:-3] if text.endswith("::*") else text, ["*"], line)]
            if argument.type == "scoped_identifier":
                path = argument.child_by_field_name("path")
                return [ImportFact(source.of(path) if path is not None else "",
                                   [source.of(argument.child_by_field_name("name"))], line)]
            return [ImportFact(source.of(argument), [], line)]
    if language in ("java", "kotlin") and kind in ("import_declaration", "import_header"):
        target = _first_named(node, ("scoped_identifier", "identifier"))
        if target is None:
            return []
        text = re.sub(r"\s+", "", source.of(target))
        if any(child.type in ("asterisk", "wildcard_import") or source.of(child).endswith("*") for child in node.children
               if child is not target):
            return [ImportFact(text, ["*"], line)]
        module, _, last = text.rpartition(".")
        return [ImportFact(module, [last], line)] if module else [ImportFact(text, [], line)]
    if language == "csharp" and kind == "using_directive":
        names = [child for child in node.named_children if child.type in ("identifier", "qualified_name")]
        return [ImportFact(source.of(names[-1]), [], line)] if names else []
    if language in ("c", "cpp") and kind == "preproc_include":
        path = node.child_by_field_name("path")
        if path is None:
            return []
        if path.type == "system_lib_string":
            return [ImportFact(source.of(path).strip("<>"), [], line, system=True)]
        return [ImportFact(_string_content(source, path), [], line)]
    if language == "php":
        if kind == "namespace_use_declaration":
            facts = []
            for clause in (c for c in node.named_children if c.type == "namespace_use_clause"):
                target = _first_named(clause, ("qualified_name", "name"))
                text = source.of(target).lstrip("\\") if target is not None else ""
                module, _, last = text.rpartition("\\")
                facts.append(ImportFact(module or text, [last] if module and last else [], line))
            return facts
        if kind in PHP_INCLUDES:
            strings = list(_descendants(node, ("string", "encapsed_string")))
            return [ImportFact(_string_content(source, strings[0]), [], line)] if strings else []
    if language == "ruby" and kind == "call":
        method = node.child_by_field_name("method")
        name = source.of(method) if method is not None else ""
        if name in RUBY_IMPORTS and node.child_by_field_name("receiver") is None:
            strings = list(_descendants(node, ("string",)))
            if not strings:
                return []
            module = _string_content(source, strings[0])
            if name == "require_relative":
                module = module if module.startswith(".") else f"./{module}"
            return [ImportFact(module, [], line)]
    return None


def _ts_inherited(source: _TsSource, node) -> list[str]:
    names = []
    for child in node.named_children:
        if child.type in ("type_arguments", "template_argument_list", "value_arguments", "argument_list"):
            continue
        if child.type in ("type_identifier", "identifier", "constant", "name", "qualified_name", "scope_resolution",
                          "qualified_identifier", "generic_name", "generic_type", "user_type", "scoped_type_identifier"):
            name = _last_name(source, child)
            if name:
                names.append(name)
        else:
            names += _ts_inherited(source, child)
    return names


def _ts_exported(language: str, source: _TsSource, node, name_node, name: str) -> bool:
    if language == "rust":
        return any(child.type == "visibility_modifier" for child in node.children)
    if language == "ruby":
        return not name.startswith("_")
    if name_node is not None and name_node is not node and name_node.end_byte > node.start_byte:
        header = source.data[node.start_byte:name_node.end_byte].decode("utf-8", errors="replace")   # modifiers + name
    else:
        header = source.of(node).split("\n", 1)[0]
    return _exported(language, name, header, {})


def _tree_sitter_generic(text: str, language: str) -> FileFacts:
    from engine.coding.analysis import tree_sitter_grammars

    source = _TsSource(text)
    tree = tree_sitter_grammars.parse(language, source.data)
    if tree is None:
        raise RuntimeError(f"no tree-sitter grammar for {language}")
    facts = FileFacts(language, source="treesitter")
    definitions = TS_DEFINITIONS[language]
    calls = TS_CALLS.get(language, set())
    instantiations = TS_INSTANTIATIONS.get(language, set())
    inheritance = TS_INHERITANCE.get(language, set())

    def add_ref(caller: str, callee: str, line: int, qualifier: str = "", kind: str = "call") -> None:
        if callee and len(facts.refs) < MAX_REFS_PER_FILE:
            facts.refs.append(RefFact(caller, callee, line, qualifier, kind))

    # stack entries: (qualname, kind, exported)
    def visit(node, stack: list[tuple[str, str, bool]]) -> None:
        for child in node.named_children:
            kind = child.type
            imports = _ts_imports(source, child, language)
            if imports is not None:
                facts.imports.extend(imports)
                continue
            symbol_kind = definitions.get(kind)
            definition = _ts_definition(source, child, language, symbol_kind) if symbol_kind else None
            if definition is not None:
                name, symbol_kind, explicit = definition
                parent = stack[-1] if stack else None
                container = explicit or (parent[0] if parent else "")
                if symbol_kind == "function" and (explicit or (parent is not None and parent[1] in TS_CONTAINERS - {"module"})):
                    symbol_kind = "method"
                elif symbol_kind == "method" and not container:
                    symbol_kind = "function"
                if symbol_kind == "const" and parent is not None:
                    visit(child, stack)
                    continue
                name_node = child.child_by_field_name("name") or (
                    _first_named(child, ("type_identifier", "simple_identifier")) if language == "kotlin" else None) or child
                line = source.line(name_node) if name_node is not child else source.line(child)
                end_line = max(source.end_line(child), line)
                header = source.line_text(line).strip()
                signature = (header.split("{")[0].strip() or header)[:SIGNATURE_CHARS]
                exported = _ts_exported(language, source, child, name_node, name) and (
                    parent[2] if parent and parent[1] != "impl" else True)          # impls have no visibility
                symbol = SymbolFact(name, symbol_kind, line, end_line, container, signature,
                                    _doc_before(source.lines, source.line(child) - 1), exported)
                facts.symbols.append(symbol)
                for part in child.named_children:
                    if part.type in inheritance:
                        for base in _ts_inherited(source, part):
                            add_ref(symbol.qualname, base, source.line(part), "", "inherit")
                if language == "rust" and kind == "impl_item":
                    trait = child.child_by_field_name("trait")
                    if trait is not None:
                        add_ref(symbol.qualname, _last_name(source, trait), line, "", "inherit")
                visit(child, [*stack, (symbol.qualname, symbol_kind, exported)])
                continue
            caller = stack[-1][0] if stack else ""
            if kind in calls:
                callee, qualifier = _ts_generic_callee(source, child, language)
                if callee and callee not in ("super", "this", "self"):
                    add_ref(caller, callee, source.line(child), qualifier)
            elif kind in instantiations:
                target = child.child_by_field_name("type") or child.child_by_field_name("name") or _first_named(
                    child, ("name", "qualified_name", "type_identifier", "generic_type", "scoped_type_identifier"))
                callee = _last_name(source, target) if target is not None else ""
                if callee and (language not in ("go", "rust") or callee[:1].isupper()):
                    add_ref(caller, callee, source.line(child))
            if child.named_child_count:
                visit(child, stack)

    visit(tree.root_node, [])
    return facts
