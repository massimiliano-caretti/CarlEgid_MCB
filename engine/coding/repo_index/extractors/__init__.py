"""
Per-file extraction of the repository index: symbols, imports and references (calls).

  python                 ast (precise: line ranges, signatures, docstrings, calls attributed to their caller)
  javascript/typescript  tree-sitter when a grammar is available, else regex
  go, rust, java, kotlin, c#, c, c++, php, ruby
                         tree-sitter when a grammar is installed (any provider: tree_sitter_language_pack,
                         tree_sitter_languages, tree_sitter_<lang> packages; engine/coding/analysis/tree_sitter_grammars.py,
                         never a download): definitions with exact line ranges, calls / instantiations attributed to
                         their caller, imports, inheritance; else (and for swift) the regex extractors
  regex                  declarations (with line ranges from brace / indentation matching), imports and call sites
                         (comments and strings blanked first)

Every extractor returns a FileFacts and never raises: a file that cannot be parsed yields empty facts with `error`.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: facts, python, tree_sitter_js, regex, tree_sitter_generic, extract. Every name of
# the old module stays importable from here: its imports, then its definitions (re-exports).
import ast
import bisect
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from engine.coding.repo_index.extractors.facts import (
    CALL_KEYWORDS,
    DOC_CHARS,
    FileFacts,
    ImportFact,
    JS_FAMILY,
    LANGUAGES,
    MAX_REFS_PER_FILE,
    REGEX_FILE_BUDGET_S,
    RefFact,
    SIGNATURE_CHARS,
    SymbolFact,
    language_of,
    logger,
)
from engine.coding.repo_index.extractors.python import (
    _callee_name,
    _first_doc_line,
    _py_signature,
    _python,
    _python_call,
    _python_calls,
)
from engine.coding.repo_index.extractors.tree_sitter_js import (
    _comment_text,
    _descendants,
    _leading_comment,
    _string_value,
    _tree_sitter_js,
    _ts_callee,
    _ts_text,
    tree_sitter_available,
)
from engine.coding.repo_index.extractors.regex import (
    CALL,
    CONTAINER_KINDS,
    GO_IMPORT_BLOCK,
    GO_IMPORT_LINE,
    INHERIT,
    KIND_ALIASES,
    MODIFIERS_JAVA,
    NEW_OR_TYPE,
    NOT_A_FUNCTION,
    NOT_A_TYPE,
    REGEX_DECLS,
    REGEX_IMPORTS,
    _Decl,
    _Lines,
    _block_end,
    _brace_pairs,
    _decls,
    _doc_before,
    _end_by_indentation,
    _exported,
    _regex,
    _regex_imports,
    _regex_refs,
    blank_comments_and_strings,
)
from engine.coding.repo_index.extractors.tree_sitter_generic import (
    PHP_INCLUDES,
    RUBY_IMPORTS,
    TREE_SITTER_LANGUAGES,
    TS_CALLS,
    TS_CONTAINERS,
    TS_DEFINITIONS,
    TS_INHERITANCE,
    TS_INSTANTIATIONS,
    TS_NAME_TYPES,
    _TsSource,
    _c_declarator_name,
    _first_named,
    _last_name,
    _string_content,
    _ts_callee_inner,
    _ts_definition,
    _ts_exported,
    _ts_generic_callee,
    _ts_imports,
    _ts_inherited,
)
from engine.coding.repo_index.extractors.extract import (
    extract,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "_tree_sitter_generic": "tree_sitter_generic",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
