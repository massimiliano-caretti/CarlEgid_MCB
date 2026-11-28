"""What an extractor returns (symbols, imports, references of a file) and the languages known."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import PurePosixPath


logger = logging.getLogger("engine.coding.repo_index.extractors")

LANGUAGES = {
    ".py": "python", ".pyi": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".cs": "csharp",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
    ".php": "php", ".rb": "ruby", ".swift": "swift",
}
JS_FAMILY = {"javascript", "typescript", "tsx"}
DOC_CHARS = 160
SIGNATURE_CHARS = 160
MAX_REFS_PER_FILE = 4000
REGEX_FILE_BUDGET_S = 5.0          # declaration patterns of one file: the rest is skipped beyond this

# Names that look like calls in regex extraction but are keywords / builtins of the syntax
CALL_KEYWORDS = {
    "if", "for", "while", "switch", "return", "catch", "function", "sizeof", "typeof", "new", "else", "elif", "do",
    "case", "throw", "await", "yield", "assert", "def", "class", "fn", "func", "match", "when", "loop", "foreach",
    "using", "lock", "fixed", "checked", "unchecked", "defined", "isset", "unset", "echo", "require", "include",
    "require_once", "include_once", "import", "export", "super", "this", "self", "elseif", "until", "unless", "not",
    "and", "or", "in", "is", "as", "with", "lambda", "try", "finally", "static_assert", "decltype", "alignof", "go",
    "defer", "select", "where", "impl", "struct", "enum", "trait", "union", "interface", "extends", "implements",
    "public", "private", "protected", "internal", "override", "virtual", "abstract", "final", "operator", "template",
    "typename", "noexcept", "macro_rules", "constructor", "delete", "goto",
}


@dataclass
class SymbolFact:
    name: str
    kind: str                     # function | method | class | interface | struct | enum | trait | type | const | impl | module
    line: int
    end_line: int
    container: str = ""           # enclosing class / struct / impl (qualified with dots)
    signature: str = ""
    doc: str = ""                 # first line of the docstring / leading comment
    exported: bool = True

    @property
    def qualname(self) -> str:
        return f"{self.container}.{self.name}" if self.container else self.name


@dataclass
class ImportFact:
    module: str                   # as written ("pkg.mod", "./util", "github.com/x/y", "crate::a::b", "stdio.h")
    names: list[str] = field(default_factory=list)
    line: int = 0
    level: int = 0                # Python relative import level
    system: bool = False          # C/C++ <angle> include


@dataclass
class RefFact:
    caller: str                   # qualified name of the enclosing symbol ("" = module level)
    callee: str                   # bare name called / instantiated / inherited
    line: int
    qualifier: str = ""           # "utils" in utils.slugify(...)
    kind: str = "call"            # call | inherit


@dataclass
class FileFacts:
    language: str
    symbols: list[SymbolFact] = field(default_factory=list)
    imports: list[ImportFact] = field(default_factory=list)
    refs: list[RefFact] = field(default_factory=list)
    source: str = ""              # extractor used: ast | treesitter | regex | lsp
    error: str = ""


def language_of(path: str) -> str:
    return LANGUAGES.get(PurePosixPath(path).suffix.lower(), "")
