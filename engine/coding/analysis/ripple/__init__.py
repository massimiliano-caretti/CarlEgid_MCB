"""
Ripple checklist: after the edits of a coding turn, the artifacts that depend on the change and probably need
updating too, and whether the turn updated them.

Detection is deterministic and cheap: the before/after text of the files changed in the turn (from the restore
point of the turn, engine/coding/workspace/checkpoints.py) plus a bounded search of the repository. Only ambiguous
documentation mentions (a removed name that is also a plain word) are judged by the resident model, in ONE
batched side question, and only when a judge is given.

  tests          public functions added / with a changed signature / removed, whose tests do not follow
                 (new function nobody tests, tests still calling the old signature or a removed name, public
                 functions changed in a turn that touched no test at all while tests for them exist)
  docs           README / docs/ still mentioning a removed or renamed CLI flag, function, endpoint or setting;
                 docs listing the other options of a CLI but not the new one
  i18n           new user-visible strings (t(), _(), gettext(), msg(), mark()...) missing from the catalogs of
                 the project: JSON locale folders (key or source-text catalogs) and gettext .po files
  config         settings keys / environment variables added in code but missing from the sample configuration
  changelog      the project keeps a CHANGELOG and the turn changed its public surface without updating it
  schema         type stubs (.pyi / .d.ts) of changed modules, OpenAPI specs when routes changed, JSON schemas of
                 changed models
  dependencies   imports of new third-party packages missing from requirements*.txt / pyproject.toml / setup.* /
                 Pipfile / environment.yml / package.json

Items are non-blocking, except missing dependency declarations and missing i18n keys when the project has a
check for its catalogs (an i18n check script, a test of the catalogs or an i18n package script).
Disabled with agent.ripple_check: false, per project with agent.ripple_disabled_projects (folders, names or ids),
with "ripple: false" in the front matter of the project's CarlEgid.md, or with ripple_check = false on the project.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, items_dependencies, items_i18n_config, surface, items_tests_docs, turn. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
import ast
import asyncio
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from engine.core.i18n import localization_fields, msg

from engine.coding.analysis.ripple.model import (
    CHANGELOG,
    CHANGELOG_NAMES,
    CODE_SUFFIXES,
    CONFIG,
    CONFIG_SUFFIXES,
    DEPENDENCIES,
    DOCS,
    DOC_SUFFIXES,
    EXAMPLE_NAME,
    FileChange,
    I18N,
    IGNORED_DIRS,
    JS_SUFFIXES,
    Judge,
    KINDS,
    LANGUAGE_CODE,
    LOCALE_DIRS,
    MAX_AMBIGUOUS,
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_ITEMS_PER_KIND,
    Repo,
    RippleItem,
    RippleReport,
    SCHEMA,
    TESTS,
    TEXT_SUFFIXES,
    WORD,
    _mentions,
    _suffix,
    is_doc_path,
    is_test_path,
    logger,
)
from engine.coding.analysis.ripple.items_dependencies import (
    IMPORT_ALIASES,
    NODE_BUILTINS,
    STDLIB,
    _dependency_items,
    _imported_elsewhere,
    _local_python_module,
    _normalize,
    _python_declared,
    declared_js,
    declared_python,
)
from engine.coding.analysis.ripple.items_i18n_config import (
    I18N_CHECK_HINTS,
    KEY_STYLE,
    _changelog_items,
    _config_files,
    _config_items,
    _flatten,
    _i18n_items,
    _po_unquote,
    _schema_items,
    has_i18n_check,
    locale_catalogs,
    po_catalogs,
)
from engine.coding.analysis.ripple.surface import (
    ENV_VAR,
    FLAG,
    FLAG_CONTEXT,
    I18N_CALL,
    JS_EXPORT_ARROW,
    JS_EXPORT_FUNCTION,
    JS_IMPORT,
    JS_ROUTE,
    PY_ROUTE,
    SETTINGS_GET,
    Surface,
    TurnSurface,
    _bare,
    _catches_import_error,
    _js_surface,
    _python_surface,
    extract_surface,
    turn_surface,
)
from engine.coding.analysis.ripple.items_tests_docs import (
    _code_mention,
    _distinctive,
    _doc_files,
    _docs_items,
    _excerpt,
    _index_test_users,
    _tests_items,
)
from engine.coding.analysis.ripple.turn import (
    JUDGE_PROMPT,
    as_changes,
    judge_ambiguous,
    ripple_for_turn,
    ripple_note,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "changes_of_turn": "turn",
    "detect_ripple": "turn",
    "ripple_enabled": "turn",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
