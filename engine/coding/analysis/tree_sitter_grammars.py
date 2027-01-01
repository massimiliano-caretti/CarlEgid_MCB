"""
Tree-sitter grammars already installed on this machine, from whichever provider is present (never a download).

Providers, in order:
  1. tree_sitter_language_pack   recent versions download grammars on demand into a cache: only the languages
                                 listed by downloaded_languages() are used; older versions bundle every grammar
  2. tree_sitter_languages       older bundle of compiled grammars (no downloads)
  3. tree_sitter_<lang> packages one package per grammar (tree_sitter_go, tree_sitter_rust...), with the
                                 tree_sitter binding

Used by the repository index extractors (engine/coding/repo_index/extractors/) and the edit syntax guard
(engine/coding/workspace/edit_guard.py). Detection is cached for a few minutes (a grammar installed while CarlEgid runs is
picked up); parsers are cached per thread (a Parser is not thread-safe).
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import threading
import time

logger = logging.getLogger(__name__)

TTL_S = 300.0
# Grammar name -> (module of the individual package, function returning the language pointer)
INDIVIDUAL_PACKAGES = {
    "python": ("tree_sitter_python", "language"), "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"), "tsx": ("tree_sitter_typescript", "language_tsx"),
    "go": ("tree_sitter_go", "language"), "rust": ("tree_sitter_rust", "language"), "java": ("tree_sitter_java", "language"),
    "kotlin": ("tree_sitter_kotlin", "language"), "csharp": ("tree_sitter_c_sharp", "language"),
    "c": ("tree_sitter_c", "language"), "cpp": ("tree_sitter_cpp", "language"), "php": ("tree_sitter_php", "language_php"),
    "ruby": ("tree_sitter_ruby", "language"), "swift": ("tree_sitter_swift", "language"),
    "bash": ("tree_sitter_bash", "language"), "lua": ("tree_sitter_lua", "language"),
    "scala": ("tree_sitter_scala", "language"), "css": ("tree_sitter_css", "language"),
}
# tree_sitter_languages names differ for a few grammars
LEGACY_NAMES = {"csharp": "c_sharp"}
WILDCARD = "*"                                             # a bundle: any grammar it ships (tried on first use)

_lock = threading.Lock()
_detected: tuple[float, dict[str, list[str]]] | None = None   # (time, language -> providers)
_generation = 0                                            # bumped at every detection: the per-thread parsers follow it
_local = threading.local()


def _pack_languages() -> dict[str, str]:
    try:
        pack = importlib.import_module("tree_sitter_language_pack")
    except Exception:
        return {}
    listing = getattr(pack, "downloaded_languages", None)
    if callable(listing):                                   # downloads on demand: only what is already here
        try:
            return {str(name): "pack" for name in listing()}
        except Exception as exc:
            logger.debug("tree_sitter_language_pack listing failed: %s", exc)
            return {}
    return {WILDCARD: "pack"}                              # bundled versions: every grammar is local


def _legacy_languages() -> dict[str, str]:
    if importlib.util.find_spec("tree_sitter_languages") is None:
        return {}
    return {WILDCARD: "legacy"}                            # a bundle: every grammar it knows is local


def _individual_languages() -> dict[str, str]:
    if importlib.util.find_spec("tree_sitter") is None:
        return {}
    found = {}
    for language, (module, _) in INDIVIDUAL_PACKAGES.items():
        try:
            if importlib.util.find_spec(module) is not None:
                found[language] = "package"
        except (ImportError, ValueError):
            continue
    return found


def providers() -> dict[str, list[str]]:
    """language (or "*" for a bundle) -> providers ("pack" | "package" | "legacy") in order of preference (cached)."""
    global _detected, _generation
    with _lock:
        if _detected is not None and time.monotonic() - _detected[0] < TTL_S:
            return _detected[1]
        _generation += 1                                   # new detection: every thread rebuilds its parsers
        found: dict[str, list[str]] = {}
        for source in (_pack_languages, _individual_languages, _legacy_languages):   # earlier = preferred
            try:
                for language, provider in source().items():
                    found.setdefault(language, []).append(provider)
            except Exception as exc:
                logger.debug("Grammar provider failed: %s", exc)
        _detected = (time.monotonic(), found)
        return found


def _providers_for(language: str) -> list[str]:
    detected = providers()
    return [*detected.get(language, []), *(p for p in detected.get(WILDCARD, []) if p not in detected.get(language, []))]


def available_languages() -> frozenset[str]:
    """Grammars usable here (with a bundle: the usual ones, each confirmed when first loaded)."""
    detected = providers()
    names = {name for name in detected if name != WILDCARD}
    if WILDCARD in detected:
        names |= set(INDIVIDUAL_PACKAGES)
    return frozenset(names)


def available(language: str) -> bool:
    return bool(_providers_for(language))


def reset() -> None:
    """Forget the detection and the parsers (tests; a grammar installed meanwhile)."""
    global _detected, _generation
    with _lock:
        _detected = None
        _generation += 1                                   # the parsers of every thread, not only this one's


def _make_parser(language: str, provider: str):
    if provider == "pack":
        from tree_sitter_language_pack import get_parser
        return get_parser(language)
    if provider == "legacy":
        from tree_sitter_languages import get_parser
        return get_parser(LEGACY_NAMES.get(language, language))
    import tree_sitter
    module_name, function = INDIVIDUAL_PACKAGES[language]
    pointer = getattr(importlib.import_module(module_name), function)()
    grammar = tree_sitter.Language(pointer)
    try:
        return tree_sitter.Parser(grammar)
    except TypeError:                                      # older bindings: Parser() then set_language
        parser = tree_sitter.Parser()
        parser.set_language(grammar)
        return parser


def parser(language: str):
    """A parser for the language (cached per thread), or None when no local grammar can be loaded."""
    providers_now = _providers_for(language)               # first: a detection due now bumps the generation
    cache = getattr(_local, "cache", None)
    if cache is None or getattr(_local, "generation", None) != _generation:
        cache = _local.cache = {}                          # a grammar missing before may be installed now
        _local.generation = _generation
    if language in cache:
        return cache[language]
    made = None
    for provider in providers_now:
        try:
            made = _make_parser(language, provider)
            break
        except Exception as exc:
            logger.debug("tree-sitter grammar %s (%s) not loadable: %s", language, provider, exc)
    cache[language] = made
    return made


def parse(language: str, source: bytes):
    """The tree of `source`, or None without a usable grammar."""
    current = parser(language)
    if current is None:
        return None
    return current.parse(source)
