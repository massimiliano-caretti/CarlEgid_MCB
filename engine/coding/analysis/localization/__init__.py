"""
Hierarchical fault localization for bug / feature coding turns (Agentless, FSE 2025; RepoGraph, ICLR 2025).

Before the agent edits anything, three narrowing steps say WHERE to start:

  1. files     deterministic ranking of the project files from several signals:
                 - stack traces in the request, the recent messages and the session archive (Python, JS/TS, Java/Kotlin,
                   Go, Rust/pytest-style "path:line"), mapped to project files and lines (innermost frame first);
                 - failing test ids (pytest, unittest, jest, go, cargo) -> the test file and the code its test calls;
                 - files and identifiers named in the request;
                 - the repository index (engine/coding/repo_index): definitions, CALLEES (bugs often live one call
                   below the function the user names), callers, imports and git co-change of the named files;
                 - farther than one call (reach.py): up to the callers and down again, the code that speaks of the
                   request's words, with the calls that lead there; the readers of a constant the request names;
                 - without an index: a bounded scan of the project with the same extractors (definitions / callees);
                 - spectrum-based localization (engine/coding/analysis/spectrum.py, Ochiai): when failing pytest tests are known,
                   one sandboxed, time-bounded run of their files with per-test line coverage scores the lines the
                   failing tests execute and the passing ones do not (skipped when not a pytest project / too slow).
  2. symbols   a compact skeleton (signatures + first docstring line, line ranges) of the top files is shown to the
               resident model, which picks the suspicious classes / functions (one side question, prefix-friendly:
               it extends the request of the turn like the requirements question);
  3. lines     the numbered bodies of the picked symbols: the model picks line ranges.

Every model step is optional and bounded (time and characters): without a model, or when it answers nothing usable,
the deterministic picks are used (frame lines, named symbols, callees). The result is a ranked note (file:line ranges
with reasons) appended to the turn and a "localization" card.

Glue (agents/agent_loop.py, one-line hooks):
    await prepare_turn(loop, request_text)     after the requirements checklist: note + card (+ reproduction note,
                                                + the intended-behaviour spec of bug fixes: spec_inference.py)
    observe(loop, call, result)                 the card goes with the first tool result of the turn (saved in the chat)
The localize tool (tools/localization_tools.py) runs the same pipeline on demand.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, frames, ranking, reach, skeleton, picks, turn. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import asyncio
import logging
import re
import time
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable

from engine.core.ids import new_id

from engine.coding.analysis.localization.model import (
    Ask,
    BODIES_TOTAL_CHARS,
    BODY_MAX_LINES,
    CARD_KIND,
    CODE_SUFFIXES,
    FileCandidate,
    Frame,
    LINES_ANSWER_TOKENS,
    Localization,
    Location,
    MAX_FILES,
    MAX_PICKED_SYMBOLS,
    MAX_RANGES,
    NOTE_MAX_CHARS,
    NOTE_TITLE,
    REGISTRY_ATTRIBUTE,
    SCAN_MAX_BYTES,
    SCAN_MAX_FILES,
    SCAN_MAX_S,
    SKELETON_FILES,
    SKELETON_FILE_CHARS,
    SKELETON_MAX_SYMBOLS,
    SKELETON_TOTAL_CHARS,
    SYMBOLS_ANSWER_TOKENS,
    SpectrumRunner,
    SymbolInfo,
    _setting,
    _spectrum_state,
    logger,
)
from engine.coding.analysis.localization.frames import (
    CARGO_FAILED,
    GENERIC_FRAME,
    GO_FAILED,
    GO_FRAME,
    GO_FUNC,
    JAVA_FRAME,
    JEST_FAILED,
    JS_FRAME,
    PYTEST_FAILED,
    PYTEST_INLINE,
    PYTEST_NAMED,
    PY_FRAME,
    UNITTEST_FAILED,
    VENDORED_MARKERS,
    WINDOWS_DRIVE,
    _by_name,
    _project_file,
    _vendored,
    failing_test_ids,
    is_test_path,
    map_to_repo,
    mentioned_files,
    mentioned_symbols,
    parse_stack_frames,
    register_failing_test_pattern,
)
from engine.coding.analysis.localization.ranking import (
    INDEX_KIND_WEIGHTS,
    ProjectFacts,
    TEST_KINDS,
    W_ARCHIVE,
    W_CALLEE,
    W_CALLER,
    W_COCHANGE,
    W_DEFINITION,
    W_FAILING_TEST_TARGET,
    W_FRAME,
    W_IMPORTED,
    W_PATH_MENTION,
    W_SPECTRUM,
    _file_reason,
    project_facts,
    rank_files,
)
from engine.coding.analysis.localization.skeleton import (
    skeleton,
    skeletons,
)
from engine.coding.analysis.localization.picks import (
    LINES_REQUEST,
    RANGE_PICK,
    SYMBOLS_REQUEST,
    SYMBOL_PICK,
    _ask_bounded,
    default_range,
    deterministic_symbols,
    localize,
    merge_spectrum,
    numbered_body,
    parse_range_picks,
    parse_symbol_picks,
    spectrum_runner,
)
from engine.coding.analysis.localization.turn import (
    _archive_texts,
    _recent_texts,
    _registry,
    latest_for,
    observe,
    remember,
    wanted,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "FAILING_TEST_PATTERNS": "frames",
    "MAX_REMEMBERED_CHATS": "model",
    "prepare_turn": "turn",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
