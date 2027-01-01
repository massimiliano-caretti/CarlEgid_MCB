"""
Model-facing declarations of edit_file and multi_edit (description, input schema, annotations): kept out of edit.py,
whose code is at the line limit (tests/test_structure.py).

Facts the texts rely on (engine/tools/files/edit.py): the file must have been read in this chat and be unchanged since
(file_versions); the match is exact and unique, a miss is an error with the closest region (agent.edit_matching exact,
edit_match.py); with agent.edit_matching tolerant (EDIT_FILE_TOLERANT_DESCRIPTION, the text of before) the leading /
trailing spaces of each line are tolerated (unique block only), then near_match.py and the local apply model
(engine/coding/strategies/fast_apply.py) may place an edit that matched nothing; HEAD[upto]TAIL is an anchored span;
the edit-time syntax guard refuses a broken result before writing; the write is atomic and keeps line endings and
encoding; record_before_change saves the original bytes in the turn's restore point
(engine/coding/workspace/checkpoints.py, the last 30 per chat), which undo_changes restores.

multi_edit's `edits` items are objects. The argument check (engine/tools/framework/arguments.py) already turns the
shapes real models send into that form: the whole list written as a JSON string, or an item written as a JSON object
string. A bare string item is NOT an edit (run() would read it as an empty old_text): the strict check refuses it with
the expected shape, which is the useful answer for the model.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations

# Overwrites the file in place, but the turn's restore point keeps the original bytes (undo_changes): reversible
EDIT_ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

_PATH = {"type": "string", "description": "Existing file (relative: open project, else working folder)"}
_OLD_TEXT = "Exact text to replace, with its indentation; unique unless replace_all; or HEAD[upto]TAIL"
_REPLACE_ALL = "Replace every occurrence"

EDIT_FILE_DESCRIPTION = (
    "Replaces one fragment of an existing text file (old_text -> new_text). Read the file first (read_file); it must "
    "be unchanged since. old_text must be copied as in the file, indentation included, and occur once (add context "
    "lines) unless replace_all. Long block: HEAD[upto]TAIL (unique first lines, [upto], distinctive last lines). No "
    "match: the error shows the closest lines to copy; a syntax error is refused. Returns the lines after the edit; "
    "undo_changes reverts. Several edits: multi_edit; a whole function: replace_symbol; several files: apply_patch."
)
EDIT_FILE_TOLERANT_DESCRIPTION = (
    "Replaces one fragment of an existing text file (old_text -> new_text). Read the file first (read_file); it must "
    "be unchanged since. old_text must occur once (add context lines) unless replace_all; "
    "line-edge spaces are tolerated. Long block: HEAD[upto]TAIL (unique first lines, [upto], distinctive last "
    "lines). If nothing matches, a near-identical block or the local apply model may place the edit (the result "
    "says so); a syntax error is refused. Returns the lines after the edit; undo_changes reverts. "
    "Several edits: multi_edit; a whole function: replace_symbol; several files: apply_patch."
)
EDIT_FILE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": _PATH,
        "old_text": {"type": "string", "description": _OLD_TEXT},
        "new_text": {"type": "string", "description": "Replacement (empty = delete)"},
        "replace_all": {"type": "boolean", "default": False, "description": _REPLACE_ALL},
    },
    "required": ["path", "old_text", "new_text"],
}
# agent.edit_line_ranges (engine/tools/framework/tool_variants.py): edit_file also takes a line range of what the chat
# was shown (read_file, the excerpt after an edit, the numbered window of a failed edit)
LINE_RANGE_PARAMETERS = {
    "start_line": {"type": "integer", "description": "Instead of old_text, for a long block: first line to replace "
                                                     "(1-based, numbered as you read it, the file unchanged since)"},
    "end_line": {"type": "integer", "description": "Last line to replace (inclusive), with start_line"},
}
# agent.edit_keep_rejected: the lines are those of the refused text (engine/tools/files/rejected_edit.py)
FIX_REJECTED_PARAMETER = {
    "fix_rejected": {"type": "boolean", "description": "After an edit refused for a syntax error: start_line, end_line "
                                                       "and new_text correct the refused text, kept for you"},
}

MULTI_EDIT_DESCRIPTION = (
    "Several edit_file replacements in one file, in order, all or nothing. Read it first. Several files: "
    "apply_patch."
)
MULTI_EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {**_PATH, "description": "File"},
        "edits": {
            "type": "array",
            "description": "In order",
            "items": {
                "type": "object",
                "properties": {
                    "old_text": {"type": "string", "description": "As in edit_file"},
                    "new_text": {"type": "string", "description": "Replacement"},
                    "replace_all": {"type": "boolean", "description": "Every occurrence"},
                },
                "required": ["old_text", "new_text"],
            },
        },
    },
    "required": ["path", "edits"],
}
