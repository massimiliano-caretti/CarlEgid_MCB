"""The regex fallback for every language (comments and strings blanked first)."""

from __future__ import annotations

import bisect
import re
import time
from dataclasses import dataclass

from engine.coding.repo_index.extractors.facts import (
    CALL_KEYWORDS,
    FileFacts,
    ImportFact,
    JS_FAMILY,
    MAX_REFS_PER_FILE,
    REGEX_FILE_BUDGET_S,
    RefFact,
    SIGNATURE_CHARS,
    SymbolFact,
)
from engine.coding.repo_index.extractors.tree_sitter_js import _comment_text


# --------------------------------------------------------------------------- #
# Regex extractors
# --------------------------------------------------------------------------- #

def blank_comments_and_strings(text: str, language: str) -> str:
    """Same text with comments and string contents replaced by spaces (newlines kept, offsets unchanged)."""
    out = list(text)
    i, n = 0, len(text)
    hash_comments = language in ("python", "ruby", "php")
    slash_comments = language not in ("python", "ruby")
    char_quotes = language not in ("rust",)               # Rust lifetimes ('a) are not character literals
    while i < n:
        c = text[i]
        if slash_comments and c == "/" and i + 1 < n and text[i + 1] == "/" or hash_comments and c == "#" and not (
                language == "php" and i + 1 < n and text[i + 1] == "["):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if slash_comments and c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if text[k] != "\n":
                    out[k] = " "
            i = j
            continue
        if c == '"' or c == "`" and language in JS_FAMILY | {"go"} or c == "'" and char_quotes:
            if language == "python" and text.startswith(c * 3, i):
                end = text.find(c * 3, i + 3)
                end = n if end < 0 else end + 3
                for k in range(i + 3, max(i + 3, end - 3)):
                    if text[k] != "\n":
                        out[k] = " "
                i = end
                continue
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\\":
                    j += 1
                elif text[j] == "\n" and c != "`":
                    break
                j += 1
            for k in range(i + 1, min(j, n)):
                if text[k] != "\n":
                    out[k] = " "
            i = j + 1
            continue
        i += 1
    return "".join(out)


def _brace_pairs(clean: str) -> dict[int, int]:
    pairs: dict[int, int] = {}
    stack: list[int] = []
    for index, char in enumerate(clean):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            pairs[stack.pop()] = index
    return pairs


@dataclass
class _Decl:
    pattern: re.Pattern
    kind: str                       # fixed kind, or "" when the group "kind" gives it
    name_group: str = "name"


def _decls(*items: tuple[str, str]) -> list[_Decl]:
    return [_Decl(re.compile(pattern, re.MULTILINE), kind) for pattern, kind in items]


MODIFIERS_JAVA = r"(?:(?:public|private|protected|internal|static|final|abstract|synchronized|native|override|virtual|async|sealed|extern|unsafe|new|default|partial|readonly|transient|volatile|strictfp)\s+)*"
REGEX_DECLS: dict[str, list[_Decl]] = {
    "python": _decls(
        (r"^[ \t]*(?:async[ \t]+)?def[ \t]+(?P<name>\w+)[ \t]*\(", "function"),
        (r"^[ \t]*class[ \t]+(?P<name>\w+)", "class")),
    "javascript": _decls(
        (r"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:async[ \t]+)?function[ \t]*\*?[ \t]*(?P<name>[A-Za-z_$][\w$]*)[ \t]*\(", "function"),
        (r"^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:abstract[ \t]+)?class[ \t]+(?P<name>[A-Za-z_$][\w$]*)", "class"),
        (r"^[ \t]*(?:export[ \t]+)?(?:const|let|var)[ \t]+(?P<name>[A-Za-z_$][\w$]*)[ \t]*(?::[^=\n]+)?=[ \t]*(?:async[ \t]+)?(?:function\b|\([^)\n]*\)[ \t]*(?::[^=\n]+)?=>|[A-Za-z_$][\w$]*[ \t]*=>)", "function"),
        (r"^[ \t]*(?:export[ \t]+)?(?:declare[ \t]+)?interface[ \t]+(?P<name>[A-Za-z_$][\w$]*)", "interface"),
        (r"^[ \t]*(?:export[ \t]+)?(?:declare[ \t]+)?type[ \t]+(?P<name>[A-Za-z_$][\w$]*)[ \t]*(?:<[^>\n]*>)?[ \t]*=", "type"),
        (r"^[ \t]*(?:export[ \t]+)?(?:const[ \t]+)?enum[ \t]+(?P<name>[A-Za-z_$][\w$]*)", "enum"),
        (r"^[ \t]+(?:(?:public|private|protected|static|async|readonly|override|abstract|get|set)[ \t]+)*(?P<name>#?[A-Za-z_$][\w$]*)[ \t]*(?:<[^>\n]*>)?\([^)\n]*\)[ \t]*(?::[^{\n;]+)?\{", "method"),
    ),
    "go": _decls(
        (r"^func[ \t]+\((?P<recv>[^)]*)\)[ \t]*(?P<name>\w+)[ \t]*(?:\[[^\]\n]*\])?\(", "method"),
        (r"^func[ \t]+(?P<name>\w+)[ \t]*(?:\[[^\]\n]*\])?\(", "function"),
        (r"^type[ \t]+(?P<name>\w+)(?:\[[^\]\n]*\])?[ \t]+(?P<kind>struct|interface)\b", ""),
        (r"^type[ \t]+(?P<name>\w+)[ \t]+(?!struct|interface)\w", "type"),
    ),
    "rust": _decls(
        (r"^[ \t]*(?P<pub>pub(?:\([^)\n]*\))?[ \t]+)?(?:(?:const|async|unsafe|extern[ \t]+\"[^\"\n]*\")[ \t]+)*fn[ \t]+(?P<name>\w+)", "function"),
        (r"^[ \t]*(?P<pub>pub(?:\([^)\n]*\))?[ \t]+)?(?P<kind>struct|enum|trait|union|type|mod)[ \t]+(?P<name>\w+)", ""),
        (r"^[ \t]*impl(?:[ \t]*<[^\n{]*?>)?[ \t]+(?:[\w:]+(?:<[^\n{]*?>)?[ \t]+for[ \t]+)?(?P<name>\w+)", "impl"),
        (r"^[ \t]*macro_rules![ \t]*(?P<name>\w+)", "function"),
    ),
    "java": _decls(
        (r"^[ \t]*" + MODIFIERS_JAVA + r"(?:@\w+[ \t]+)*(?P<kind>class|interface|enum|record|@interface)[ \t]+(?P<name>\w+)", ""),
        (r"^[ \t]*" + MODIFIERS_JAVA + r"(?:<[^>\n]+>[ \t]*)?(?P<type>[\w$][\w$<>\[\],.?]*(?:[ \t]*<[^>\n]*>)?)[ \t]+(?P<name>[A-Za-z_$][\w$]*)[ \t]*\([^;{]*?\)[ \t]*(?:throws[^{;]*)?\{", "method"),
    ),
    "kotlin": _decls(
        (r"^[ \t]*(?:(?:public|private|protected|internal|open|abstract|sealed|data|enum|inner|annotation|value)[ \t]+)*(?P<kind>class|interface|object)[ \t]+(?P<name>\w+)", ""),
        (r"^[ \t]*(?:(?:public|private|protected|internal|open|abstract|override|suspend|inline|operator|infix|tailrec)[ \t]+)*fun[ \t]+(?:<[^>\n]*>[ \t]*)?(?:[\w.]+\.)?(?P<name>\w+)[ \t]*\(", "function"),
    ),
    "csharp": _decls(
        (r"^[ \t]*" + MODIFIERS_JAVA + r"(?P<kind>class|interface|enum|record|struct)[ \t]+(?P<name>\w+)", ""),
        (r"^[ \t]*" + MODIFIERS_JAVA + r"(?P<type>[\w<>\[\],.?]+(?:[ \t]*<[^>\n]*>)?)[ \t]+(?P<name>[A-Za-z_]\w*)[ \t]*(?:<[^>\n]*>)?\([^;{]*?\)[ \t]*(?:where[^{;]*)?\{", "method"),
    ),
    "c": _decls(
        (r"^(?:typedef[ \t]+)?(?P<kind>struct|enum|union)[ \t]+(?P<name>\w+)[ \t]*\{", ""),
        # word and separator classes are disjoint ('*' only between words): no catastrophic backtracking
        (r"^(?P<type>(?:\w+[ \t*]+)+?)(?P<name>[A-Za-z_]\w*)[ \t]*\([^;{]*?\)[ \t]*\{", "function"),
        (r"^#[ \t]*define[ \t]+(?P<name>[A-Za-z_]\w*)\(", "function"),
    ),
    "cpp": _decls(
        (r"^[ \t]*(?:template[ \t]*<[^\n]*>[ \t]*)?(?:typedef[ \t]+)?(?P<kind>class|struct|enum(?:[ \t]+class)?|union|namespace)[ \t]+(?P<name>\w+)[^;{\n]*\{", ""),
        (r"^[ \t]*(?:template[ \t]*<[^\n]*>[ \t\n]*)?(?P<type>(?:[\w:<>,~]+[ \t*&]+)+?)(?P<name>[A-Za-z_~][\w:~]*)[ \t]*\([^;{]*?\)[ \t]*(?:const[ \t]*)?(?:noexcept[ \t]*)?(?:override[ \t]*)?(?:final[ \t]*)?(?::[^{;]*)?\{", "function"),
        (r"^#[ \t]*define[ \t]+(?P<name>[A-Za-z_]\w*)\(", "function"),
    ),
    "php": _decls(
        (r"^[ \t]*(?:(?:abstract|final|readonly)[ \t]+)*(?P<kind>class|interface|trait|enum)[ \t]+(?P<name>\w+)", ""),
        (r"^[ \t]*(?:(?:public|private|protected|static|abstract|final)[ \t]+)*function[ \t]+&?(?P<name>\w+)[ \t]*\(", "function"),
    ),
    "ruby": _decls(
        (r"^[ \t]*def[ \t]+(?:self\.)?(?P<name>[\w?!=]+)", "method"),
        (r"^[ \t]*(?P<kind>class|module)[ \t]+(?P<name>[\w:]+)", ""),
    ),
    "swift": _decls(
        (r"^[ \t]*(?:(?:public|private|fileprivate|internal|open|final|static|class|override|mutating|@\w+)[ \t]+)*func[ \t]+(?P<name>\w+)", "function"),
        (r"^[ \t]*(?:(?:public|private|fileprivate|internal|open|final|@\w+)[ \t]+)*(?P<kind>class|struct|enum|protocol|extension)[ \t]+(?P<name>\w+)", ""),
    ),
}
CONTAINER_KINDS = {"class", "interface", "struct", "enum", "trait", "impl", "module", "namespace", "object", "record",
                   "extension", "protocol", "union"}
KIND_ALIASES = {"@interface": "interface", "enum class": "enum", "mod": "module", "object": "class", "record": "class",
                "protocol": "interface", "extension": "impl", "namespace": "module", "union": "struct"}
NOT_A_FUNCTION = {"if", "for", "while", "switch", "return", "catch", "else", "do", "case", "throw", "sizeof", "typeof",
                  "delete", "goto", "await", "yield", "elif", "elseif", "foreach", "using", "lock", "until", "unless"}
NOT_A_TYPE = NOT_A_FUNCTION | {"new", "public", "private", "protected", "static"}

REGEX_IMPORTS: dict[str, list[re.Pattern]] = {
    "javascript": [re.compile(r"""^[ \t]*import[ \t]+(?:type[ \t]+)?(?P<names>[\w$*{}\s,]+?)[ \t]+from[ \t]*['"](?P<module>[^'"\n]+)['"]""", re.MULTILINE),
                   re.compile(r"""^[ \t]*import[ \t]*['"](?P<module>[^'"\n]+)['"]""", re.MULTILINE),
                   re.compile(r"""^[ \t]*export[ \t]+(?:\*|\{[^}]*\})[ \t]*(?:as[ \t]+\w+[ \t]*)?from[ \t]*['"](?P<module>[^'"\n]+)['"]""", re.MULTILINE),
                   re.compile(r"""\b(?:require|import)\(\s*['"](?P<module>[^'"\n]+)['"]\s*\)""")],
    "go": [re.compile(r"""^[ \t]*import[ \t]+(?:[\w.]+[ \t]+)?"(?P<module>[^"\n]+)\"""", re.MULTILINE)],
    "rust": [re.compile(r"^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?use[ \t]+(?P<module>[\w:]+?)(?:::\{(?P<names>[^}]*)\}|::(?P<last>\w+|\*))?[ \t]*(?:as[ \t]+\w+)?;", re.MULTILINE),
             re.compile(r"^[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?mod[ \t]+(?P<mod>\w+)[ \t]*;", re.MULTILINE)],
    "java": [re.compile(r"^[ \t]*import[ \t]+(?:static[ \t]+)?(?P<module>[\w.]+?)(?:\.(?P<last>\w+|\*))?[ \t]*;", re.MULTILINE)],
    "kotlin": [re.compile(r"^[ \t]*import[ \t]+(?P<module>[\w.]+?)(?:\.(?P<last>\w+|\*))?[ \t]*(?:as[ \t]+\w+)?[ \t]*$", re.MULTILINE)],
    "csharp": [re.compile(r"^[ \t]*(?:global[ \t]+)?using[ \t]+(?:static[ \t]+)?(?:\w+[ \t]*=[ \t]*)?(?P<module>[\w.]+)[ \t]*;", re.MULTILINE)],
    "c": [re.compile(r"""^[ \t]*#[ \t]*include[ \t]*(?:"(?P<module>[^"\n]+)"|<(?P<system>[^>\n]+)>)""", re.MULTILINE)],
    "php": [re.compile(r"^[ \t]*use[ \t]+(?:function[ \t]+|const[ \t]+)?(?P<module>[\w\\]+?)(?:\\(?P<last>\w+))?[ \t]*(?:as[ \t]+\w+)?[ \t]*;", re.MULTILINE),
            re.compile(r"""\b(?:require|include)(?:_once)?[ \t]*\(?[ \t]*(?:__DIR__[ \t]*\.[ \t]*)?['"](?P<module>[^'"\n]+)['"]""")],
    "ruby": [re.compile(r"""^[ \t]*(?P<rel>require_relative|require|load)[ \t(]+['"](?P<module>[^'"\n]+)['"]""", re.MULTILINE)],
    "swift": [re.compile(r"^[ \t]*import[ \t]+(?:\w+[ \t]+)?(?P<module>[\w.]+)", re.MULTILINE)],
    "python": [re.compile(r"^[ \t]*from[ \t]+(?P<module>\.*[\w.]*)[ \t]+import[ \t]+(?P<names>[\w, \t*()]+)", re.MULTILINE),
               re.compile(r"^[ \t]*import[ \t]+(?P<module>[\w.]+)", re.MULTILINE)],
}
GO_IMPORT_BLOCK = re.compile(r"^import[ \t]*\((?P<body>.*?)^\)", re.MULTILINE | re.DOTALL)
GO_IMPORT_LINE = re.compile(r"""^[ \t]*(?:[\w.]+[ \t]+)?"(?P<module>[^"\n]+)\"""", re.MULTILINE)
CALL = re.compile(r"(?:(?P<qual>[A-Za-z_$][\w$]*)[ \t]*(?:\.|::|->|\\)[ \t]*)?(?P<name>[A-Za-z_$][\w$]*)[ \t]*(?:<[\w, :<>]*>)?(?:!)?\(")
NEW_OR_TYPE = re.compile(r"\bnew[ \t]+(?:[\w.\\]+\.)?(?P<name>[A-Z]\w*)")
INHERIT = re.compile(r"\b(?:extends|implements)[ \t]+(?P<names>[\w$.,\s<>]+?)(?:\{|$)", re.MULTILINE)


class _Lines:
    def __init__(self, text: str):
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)


def _exported(language: str, name: str, header: str, groups: dict) -> bool:
    if language == "go":
        return name[:1].isupper()
    if language == "rust":
        return bool(groups.get("pub"))
    if language in ("java", "csharp"):
        return "public" in header.split("(")[0] or "internal" in header.split("(")[0]
    if language in ("kotlin", "php", "swift"):
        return not re.search(r"\b(private|fileprivate)\b", header.split("(")[0])
    if language in JS_FAMILY:
        return header.lstrip().startswith("export") or False
    if language in ("c", "cpp"):
        return not header.lstrip().startswith("static")
    return not name.startswith("_")


def _end_by_indentation(lines: list[str], index: int, language: str) -> int:
    """End line (1-based) of a block opened on lines[index] for indentation languages (Python, Ruby)."""
    first = lines[index]
    indent = len(first) - len(first.lstrip())
    end = index
    for j in range(index + 1, len(lines)):
        line = lines[j]
        if not line.strip():
            continue
        current = len(line) - len(line.lstrip())
        if current <= indent:
            if language == "ruby" and line.strip().startswith("end") and current == indent:
                return j + 1
            break
        end = j
    return end + 1


def _doc_before(lines: list[str], index: int) -> str:
    """First line of the comment block right above a declaration (JSDoc, ///, //, #)."""
    j = index - 1
    while j >= 0 and lines[j].strip().startswith("@"):     # decorators / annotations
        j -= 1
    block: list[str] = []
    while j >= 0:
        stripped = lines[j].strip()
        if stripped.startswith(("//", "#", "*", "/*", "--")) or stripped.endswith("*/"):
            block.insert(0, stripped)
            j -= 1
            continue
        break
    for line in block:
        text = _comment_text(line)
        if text and not text.startswith(("!", "include", "define", "pragma")):
            return text
    return ""


def _regex(text: str, language: str) -> FileFacts:
    facts = FileFacts(language, source="regex")
    clean = blank_comments_and_strings(text, language)
    lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
    positions = _Lines(text)
    braces = _brace_pairs(clean) if language not in ("python", "ruby") else {}
    found: list[tuple[int, int, SymbolFact]] = []           # (start offset, end offset, symbol)
    seen: set[tuple[int, str]] = set()
    deadline = time.monotonic() + REGEX_FILE_BUDGET_S
    for decl in REGEX_DECLS.get(language, []):
        if time.monotonic() > deadline:
            facts.error = f"declarations partially extracted (over {REGEX_FILE_BUDGET_S:.0f} s)"
            break
        for match in decl.pattern.finditer(clean):
            if time.monotonic() > deadline:
                facts.error = f"declarations partially extracted (over {REGEX_FILE_BUDGET_S:.0f} s)"
                break
            name = match.group("name")
            groups = match.groupdict()
            kind = decl.kind or (groups.get("kind") or "").strip()
            kind = KIND_ALIASES.get(re.sub(r"\s+", " ", kind), kind)
            if not name or name in NOT_A_FUNCTION or (groups.get("type") or "").strip() in NOT_A_TYPE:
                continue
            line = positions.line(match.start("name"))
            if (line, name) in seen:
                continue
            seen.add((line, name))
            start_offset = match.start()
            if language in ("python", "ruby"):
                end_line = _end_by_indentation(lines, line - 1, language) if line - 1 < len(lines) else line
                end_offset = positions.starts[min(end_line, len(positions.starts) - 1)] - 1 if end_line < len(positions.starts) else len(text)
            else:
                end_offset = _block_end(clean, match.end(), braces)
                end_line = positions.line(end_offset) if end_offset >= 0 else line
                if end_offset < 0:
                    end_offset = match.end()
            container_name = ""
            if language == "go" and groups.get("recv"):
                receiver = re.findall(r"[A-Za-z_]\w*", groups["recv"])
                container_name = receiver[-1] if receiver else ""
            if language in ("cpp",) and "::" in name:
                container_name, _, name = name.rpartition("::")
                kind = "method"
            header = lines[line - 1] if line - 1 < len(lines) else ""
            signature = header.strip().split("{")[0].strip()[:SIGNATURE_CHARS]
            symbol = SymbolFact(name, kind, line, max(end_line, line), container_name, signature,
                                _doc_before(lines, line - 1), _exported(language, name, header, groups))
            found.append((start_offset, end_offset, symbol))
    found.sort(key=lambda item: (item[0], -item[1]))
    # Containers from the ranges (methods inside classes / impls / modules)
    open_containers: list[tuple[int, SymbolFact]] = []
    for start, end, symbol in found:
        while open_containers and open_containers[-1][0] < start:
            open_containers.pop()
        if open_containers and not symbol.container:
            parent = open_containers[-1][1]
            symbol.container = parent.qualname
            if symbol.kind == "function" and parent.kind in CONTAINER_KINDS:
                symbol.kind = "method"
        elif symbol.kind == "method" and not symbol.container and language in JS_FAMILY:
            continue                                          # a "method" pattern outside any class: not a method
        if symbol.kind in CONTAINER_KINDS:
            open_containers.append((end, symbol))
        facts.symbols.append(symbol)
    _regex_imports(text, language, facts, positions)
    _regex_refs(clean, language, facts, positions)
    return facts


def _block_end(clean: str, after: int, braces: dict[int, int]) -> int:
    """Offset of the closing brace of the block opened right after a declaration (-1: a prototype / no block)."""
    brace = clean.find("{", max(after - 1, 0))
    if brace < 0:
        return -1
    semicolon = clean.find(";", max(after - 1, 0), brace)
    if semicolon >= 0:
        return -1
    return braces.get(brace, -1)


def _regex_imports(text: str, language: str, facts: FileFacts, positions: _Lines) -> None:
    for pattern in REGEX_IMPORTS.get(language, []):
        for match in pattern.finditer(text):
            groups = match.groupdict()
            line = positions.line(match.start())
            if groups.get("mod"):
                facts.imports.append(ImportFact(f"self::{groups['mod']}", [], line))
                continue
            if groups.get("system"):
                facts.imports.append(ImportFact(groups["system"], [], line, system=True))
                continue
            module = groups.get("module") or ""
            names: list[str] = []
            if groups.get("names"):
                names = [n.split(" as ")[-1].strip() for n in re.split(r"[,{}()\s]+(?:as\s+\w+)?", groups["names"])
                         if n.strip() and n.strip() not in ("*", "type", "self")]
                names = [re.sub(r"\W", "", n) for n in names if re.sub(r"\W", "", n)]
            if groups.get("last"):
                names.append(groups["last"])
            level = 0
            if language == "python" and module.startswith("."):
                level = len(module) - len(module.lstrip("."))
                module = module.lstrip(".")
            if language == "ruby" and groups.get("rel") == "require_relative":
                module = module if module.startswith(".") else f"./{module}"
            facts.imports.append(ImportFact(module, names, line, level=level))
    if language == "go":
        for block in GO_IMPORT_BLOCK.finditer(text):
            for match in GO_IMPORT_LINE.finditer(block.group("body")):
                facts.imports.append(ImportFact(match.group("module"), [], positions.line(block.start("body") + match.start())))


def _regex_refs(clean: str, language: str, facts: FileFacts, positions: _Lines) -> None:
    by_line = sorted(facts.symbols, key=lambda s: (s.line, -s.end_line))
    declaration_lines = {(s.line, s.name) for s in facts.symbols}

    def caller_at(line: int) -> str:
        best = ""
        best_span = None
        for symbol in by_line:
            if symbol.line > line:
                break
            if symbol.line <= line <= symbol.end_line and symbol.kind not in ("const", "type"):
                span = symbol.end_line - symbol.line
                if best_span is None or span <= best_span:
                    best, best_span = symbol.qualname, span
        return best

    cache: dict[int, str] = {}
    for match in CALL.finditer(clean):
        if len(facts.refs) >= MAX_REFS_PER_FILE:
            break
        name = match.group("name")
        if name in CALL_KEYWORDS:
            continue
        line = positions.line(match.start("name"))
        if (line, name) in declaration_lines:
            continue
        if line not in cache:
            cache[line] = caller_at(line)
        facts.refs.append(RefFact(cache[line], name, line, match.group("qual") or ""))
    for match in NEW_OR_TYPE.finditer(clean):
        if len(facts.refs) >= MAX_REFS_PER_FILE:          # the bound holds for every kind of reference
            break
        line = positions.line(match.start("name"))
        if line not in cache:
            cache[line] = caller_at(line)
        facts.refs.append(RefFact(cache[line], match.group("name"), line))
    for match in INHERIT.finditer(clean):
        if len(facts.refs) >= MAX_REFS_PER_FILE:
            break
        line = positions.line(match.start())
        holder = next((s for s in facts.symbols if s.line == line and s.kind in CONTAINER_KINDS), None)
        for name in re.findall(r"[A-Za-z_$][\w$]*", re.sub(r"<[^>]*>", "", match.group("names"))):
            if name not in ("extends", "implements"):
                facts.refs.append(RefFact(holder.qualname if holder else caller_at(line), name.split(".")[-1], line, "",
                                          "inherit"))
