"""The entry point: the best extractor available for a file."""

from __future__ import annotations


from engine.coding.repo_index.extractors.facts import FileFacts, JS_FAMILY, language_of, logger
from engine.coding.repo_index.extractors.python import _python
from engine.coding.repo_index.extractors.tree_sitter_js import _tree_sitter_js, tree_sitter_available
from engine.coding.repo_index.extractors.regex import REGEX_DECLS, REGEX_IMPORTS, _regex
from engine.coding.repo_index.extractors.tree_sitter_generic import TREE_SITTER_LANGUAGES, TS_DEFINITIONS
from engine.coding.repo_index.extractors import tree_sitter_generic as _tree_sitter_generic_module   # patched names: read at call time


def extract(path: str, text: str, use_tree_sitter: bool = True) -> FileFacts:
    """Facts of one file (path is only used for the language and the module name)."""
    language = language_of(path)
    if not language:
        return FileFacts("")
    try:
        if language == "python":
            try:
                return _python(text)
            except (SyntaxError, ValueError, RecursionError) as exc:
                facts = _regex(text, "python")
                facts.error = f"syntax error: {exc}"
                return facts
        if language in JS_FAMILY and use_tree_sitter and tree_sitter_available(language):
            try:
                return _tree_sitter_js(text, language)
            except Exception as exc:                              # grammar mismatch: fall back to the regex extractor
                logger.debug("tree-sitter JS extraction failed, using the regex extractor: %s", exc)
        if language in TREE_SITTER_LANGUAGES and use_tree_sitter and tree_sitter_available(language):
            try:
                return _tree_sitter_generic_module._tree_sitter_generic(text, language)
            except RecursionError:
                raise
            except Exception as exc:                              # grammar mismatch / node API change: regex instead
                logger.debug("tree-sitter extraction failed, using the regex extractor: %s", exc)
        return _regex(text, language)
    except RecursionError:
        return FileFacts(language, error="too deeply nested")
TS_DEFINITIONS["cpp"] = {**TS_DEFINITIONS["c"], "class_specifier": "class", "namespace_definition": "module"}
REGEX_DECLS["typescript"] = REGEX_DECLS["tsx"] = REGEX_DECLS["javascript"]
REGEX_IMPORTS["typescript"] = REGEX_IMPORTS["tsx"] = REGEX_IMPORTS["javascript"]
REGEX_IMPORTS["cpp"] = REGEX_IMPORTS["c"]
