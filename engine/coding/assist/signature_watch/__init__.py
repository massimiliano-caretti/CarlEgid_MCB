"""
Signature watch: callers left behind by a signature change (gap items 13 / 14, distant dependencies and multi-file
coherence).

A small model changes `parse(text, strict)` into `parse(text, *, strict, encoding)` and forgets the four other files
that call it. A large model remembers them; here the machine does:

  changed_signatures(path, before, after)   public functions / methods / classes whose signature changed in an
                                            INCOMPATIBLE way (removed, new required parameter, removed or renamed
                                            parameter, reordered positional parameters, positional -> keyword-only)
  call_sites(root, change, exclude, limit)  non-test call sites that do not fit the new signature: candidate files from
                                            the repository index references when a complete index exists, else a
                                            bounded scan of the source files of the same language (walker: vendored
                                            and generated files skipped); every candidate call is checked against the
                                            new signature, so calls that already fit are never reported.
                                            A call is attributed to the changed symbol only through what the file
                                            says: the defining file itself, an import of the symbol / of its module
                                            (`from pkg.lib import parse`, `import pkg.lib as lib` + `lib.parse(`),
                                            self / cls inside the class, `Cart(...)` / variables assigned from it.
                                            Same-name calls of other objects (`ast.parse(`, `seen.add(`) are never
                                            reported; plausible but unresolved ones (a star import, an unknown
                                            receiver in a file that imports the class) are "possible" sites:
                                            information, never a reason to block the end of the turn
  CallSiteTracker (one per turn)            on_edit() -> note appended to the edit result; it remembers the outstanding
                                            sites and re-checks them when a later edit touches their file (a caller
                                            fixed, or the signature put back); pending_note() at the end of the turn

Languages: Python with ast (parameter names, kinds, defaults; calls bound like the interpreter does); JavaScript /
TypeScript / Go best effort with regex (arity only: required and maximum positional count). Renames (a symbol removed
and one added with the same parameters) are skipped: the refactor tool handles them. Test files are skipped: ripple.py
already reports the tests of a changed signature.

Deterministic and bounded (files, bytes, seconds); never raises into the caller.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: signatures, facts, calls, tracker. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import ast
import copy
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.assist.signature_watch.signatures import (
    CALL_LOOKAHEAD_LINES,
    CERTAIN,
    CLOSERS,
    COMMENT_LINE,
    CallSite,
    DEFINITION_LINE,
    GO_FUNC,
    GO_SUFFIXES,
    JS_ARROW,
    JS_FUNCTION,
    JS_SUFFIXES,
    MAX_LINE_CHARS,
    OPENERS,
    POSSIBLE,
    PYTHON_SUFFIXES,
    Param,
    SITE_TEXT_CHARS,
    Signature,
    SignatureChange,
    _dataclass_constructor,
    _decorator_names,
    _go_params,
    _js_params,
    _public,
    _python_function,
    _python_params,
    _python_signatures,
    _regex_signatures,
    _renamed,
    _suffixes,
    _without_first,
    changed_signatures,
    incompatibilities,
    language_of,
    logger,
    matching_close,
    signatures_of,
    split_top_level,
)
from engine.coding.assist.signature_watch.facts import (
    _FileFacts,
    _absolute,
    _call_pattern,
    _enclosing_class,
    _go_facts,
    _js_facts,
    _module_names,
    _python_facts,
    _python_import_nodes,
    _qualifier,
    file_facts,
    resolve_call,
)
from engine.coding.assist.signature_watch.calls import (
    MAX_FILE_BYTES,
    MAX_SCAN_FILES,
    SCAN_BUDGET_S,
    _arguments_text,
    _arity_call_fits,
    _index_candidates,
    _is_test,
    _python_call_fits,
    _relative,
    _scan_candidates,
    call_fits,
    call_sites,
    scan_file,
)
from engine.coding.assist.signature_watch.tracker import (
    CallSiteTracker,
    NOTE_CHARS,
    PENDING_CHARS,
    _Watch,
    _sites_text,
)
