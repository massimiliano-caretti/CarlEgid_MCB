"""
Review of CarlEgid's file changes from the editor (VS Code extension integrations/vscode-carlegid).

The restore point of a turn (engine/coding/workspace/checkpoints.py) holds the EXACT original text of every file the turn
changed. From it and the file as it is now this module computes the hunks of the change and lets the user:

  accept a hunk / a file / everything   the change stays; the hunk is marked "accepted" in the review state
  reject a hunk                         that part of the file goes back to the original text of the restore point,
                                        the rest of the file keeps CarlEgid's changes
  reject a file / everything            the whole file goes back to the original (a file created by the turn is
                                        deleted)
  undo the turn                         the restore point is applied (as the Undo button / undo_changes)

Every rejection leaves a note for the agent: the next turn of the chat receives it (take_review_notes, read by the
ChatRunner) so the model knows its change was refused and that the file must be read again (the read tracker
forgets the file as after an undo). An acceptance may carry a comment of the user ("keep this, but rename X"): the
change stays and the comment reaches the agent the same way, with the lines it is about. An acceptance without a
comment leaves no note (as before).

Hunks (the same shape is computed by integrations/vscode-carlegid/lib/hunks.js):
  {"id", "old_start", "old_lines", "new_start", "new_lines", "removed": [lines], "added": [lines], "status"}
  - lines keep their line endings ("\\n", "\\r\\n"): applying a rejection restores the original byte for byte;
  - old_start / new_start are 1-based; for an empty range they are the position where the lines would be;
  - id = FNV-1a 32 bit (hex) of "<old_start>\\0<removed joined>\\0<added joined>": it does not depend on the current
    position of the hunk (rejecting another hunk of the file moves new_start, never old_start).
A rejection is validated against the files (the added lines must be at new_start in the current file, the removed
lines at old_start in the original): a stale request is refused, never applied somewhere else.

Review state (accepted / rejected hunk ids, pending notes for the agent): data/editor_review/<chat>.json, keyed by
restore point id and creation time (a number reused after an undo starts a fresh review).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, hunks, notes, review_changes, verification_view. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
import difflib
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from engine.core.ids import safe_child

from engine.integrations.editor_review.common import (
    CARD_KINDS,
    ERROR_LEVELS,
    HINT_LEVELS,
    INTERJECTION_PREFIX,
    LINE,
    MAX_COMMENT_CHARS,
    MAX_NOTES,
    MAX_REVIEW_FILE_BYTES,
    NOTE_LINE_CHARS,
    NOTE_SNIPPET_LINES,
    ReviewError,
    WARNING_LEVELS,
    _lock,
    logger,
)
from engine.integrations.editor_review.hunks import (
    compute_hunks,
    fnv1a,
    hunk_id,
    revert_hunk,
    split_lines,
)
from engine.integrations.editor_review.notes import (
    _load,
    _point_key,
    _save,
    _state_file,
    add_note,
    forget_conversation,
    pending_notes,
    take_review_notes,
)
from engine.integrations.editor_review.review_changes import (
    _code_root,
    _file_entry,
    _files_of,
    _hunk_note,
    _kept_note,
    _point,
    _points,
    _read_exact,
    _relative,
    _snippet,
    _target,
    _write,
    accept,
    changes,
    reject,
    reject_all,
    undo_turn,
)
from engine.integrations.editor_review.verification_view import (
    _cards,
    _line,
    _turns,
    diagnostics,
    diagnostics_from_card,
    evidence,
    latest_verification,
    severity_of,
    split_test_id,
)
