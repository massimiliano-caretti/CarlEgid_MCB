"""
apply_patch: edits given as a unified diff (one or several files, applied all or none).

Models trained on git history write unified diffs fluently, but rarely exactly: line numbers drift, a context line
loses its leading space, the indentation is off by a level, a context line was remembered slightly wrong. The patch
is applied hunk by hunk on the original text of each file. agent.edit_matching exact (the default): a hunk goes only
where its context + removed lines occur EXACTLY and once (anywhere: offsets are fine; the @@ line number only breaks a
tie between several exact occurrences), a miss shows the closest region numbered with its first differing line
(engine/tools/files/edit_match.py), never placed by a tolerant or near match nor by the apply model. With
agent.edit_matching tolerant the patch is applied TOLERANTLY, as before:

  1. location: the hunk's "before" lines (context + removed) are searched in the file, nearest to the line number of
     the @@ header (when there is one), in this order:
       exact -> trailing spaces ignored -> indentation ignored (the added lines take the file's indentation)
       -> fuzz: up to MAX_FUZZ context lines dropped at the edges (like GNU patch) -> near match (every line very
       similar, the best window clearly better than the second)
     line numbers are only a hint: a hunk is found anywhere in the file (offset search), never overlapping another;
  2. the context lines are kept as they are in the file (only removed / added lines change);
  3. a hunk that cannot be located fails the whole patch with the nearest lines of the file (like edit_file).

Rules shared with the other edit tools (engine/tools/files/edit.py): only files read in this chat and unchanged
since can be patched; new files (--- /dev/null) must not exist; deletions and renames are refused (other tools ask
for confirmation); every result passes the edit-time syntax guard (engine/coding/workspace/edit_guard.py) BEFORE anything is
written; line endings (CRLF) and encodings are preserved; each file gets a restore point (checkpoints / undo) and is
written atomically; a failure while writing restores the files already written. The result carries changed_files
(and edit_texts for a single file), so the after_edit hooks, diagnostics, verification and attempts see every file.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: parsing, applying, tool. Every name of the old module stays importable from here:
# its imports, then its definitions (re-exports).
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.core.atomic_write import TextFormat, atomic_write, encode_text, encoding_problem, read_text_file
from engine.coding.analysis.edit_lint import after_write_checks
from engine.coding.workspace.edit_guard import guard_async
from engine.coding.workspace.paths import display_path, is_freely_writable, resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_WRITE, PROJECT_EDITS, Tool, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.files.edit import closest_lines, edit_excerpt, unified_diff
from engine.tools.files.files import is_sensitive_path, is_utf16_text, looks_binary

del guard_async
from engine.tools.files.patch.parsing import (
    DEV_NULL,
    FAST_APPLY_NOTE,
    FENCE,
    FilePatch,
    HUNK_HEADER,
    Hunk,
    HunkMismatch,
    MAX_FILES,
    MAX_SUMMARY_CHARS,
    NOT_HUNK_LINE,
    PatchError,
    _header_path,
    parse_patch,
)
from engine.tools.files.patch.applying import (
    MATCHERS,
    MAX_FUZZ,
    NEAR_MATCH_LINE_RATIO,
    NEAR_MATCH_MARGIN,
    NEAR_MATCH_MAX_LINES,
    NEAR_MATCH_RATIO,
    Placement,
    _equal_exact,
    _equal_rstrip,
    _equal_strip,
    _free,
    _fuzzed,
    _hunk_preview,
    _indent,
    _near_match,
    _pick,
    _positions,
    _render,
    apply_hunks,
    locate,
)
from engine.tools.files.patch.tool import (
    ApplyPatchTool,
    _Planned,
    _roll_back,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "guard_async": "tool",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
