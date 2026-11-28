"""
Model-facing contract of the refactor tool (engine/tools/code/refactor.py): description, input schema, the per-action
catalogue and the annotations, kept apart so refactor.py stays within its line budget. Checked against refactor.py
(_rename, _change_signature, _move, _locate, _check_plan).
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

REFACTOR_DESCRIPTION = (
    "Structured refactor across the project with a language server (Python: jedi / AST), never a text replace: "
    "rename a symbol everywhere; change_signature (add / remove / rename ONE parameter, call sites updated); move a "
    "file, imports updated. preview=true: diff only. Refused rather than guessed. One undo_changes reverts it."
)

_PROPERTIES = {
    "action": {"type": "string", "enum": ["rename", "change_signature", "move"], "description": "The refactor"},
    "path": {"type": "string", "description": "File of the symbol (move: the file to move)"},
    "line": {"type": "integer", "description": "1-based line of the symbol (change_signature: of its definition)"},
    "column": {"type": "integer", "description": "1-based column on that line (optional)"},
    "symbol": {"type": "string", "description": "Name, e.g. 'load' or 'Config.load' (without path+line: must be "
                                                "unique)"},
    "new_name": {"type": "string", "description": "rename: the new identifier; change_signature rename: the new "
                                                  "parameter name"},
    "new_path": {"type": "string", "description": "move: destination file (same extension, not existing)"},
    "operation": {"type": "string", "enum": ["add", "remove", "rename"], "description": "change_signature: what to "
                                                                                        "do with the parameter"},
    "parameter": {"type": "string", "description": "change_signature: parameter name (add: may include a type)"},
    "default": {"type": "string", "description": "change_signature add: its fallback value as code (call sites "
                                                 "unchanged)"},
    "value": {"type": "string", "description": "change_signature add, no fallback value: argument added at every "
                                               "call site"},
    "preview": {"type": "boolean", "default": False, "description": "true: diff only, nothing written"},
}

# the prompt's copy: short descriptions (the catalogue below keeps the detailed ones: find_tools 'refactor <action>')
REFACTOR_SCHEMA = {"type": "object", "required": ["action"], "properties": brief_properties(_PROPERTIES, {
    "action": "Refactor", "path": "File", "line": "1-based line", "column": "1-based column", "symbol": "Name",
    "new_name": "New name", "new_path": "move: target", "operation": "change_signature op",
    "parameter": "Parameter", "default": "add: fallback value", "value": "add: call-site value", "preview": "Diff only"})}


def _spec(summary: str, names: tuple[str, ...], required: tuple[str, ...]) -> OperationSpec:
    return OperationSpec(summary, {"type": "object", "properties": {name: _PROPERTIES[name] for name in names},
                                   "required": list(required)})


REFACTOR_OPERATIONS = {
    "rename": _spec("Rename a symbol (path+line[+column], or a unique symbol name) to new_name at every use, with "
                    "the language server or jedi; refused for other languages without a server",
                    ("path", "line", "column", "symbol", "new_name", "preview"), ("new_name",)),
    "change_signature": _spec("Add (with default or value) / remove (only when unused in the body) / rename one "
                              "parameter and update every call site; refused when a call site passes *args, **kwargs "
                              "or a spread",
                              ("path", "line", "column", "symbol", "operation", "parameter", "new_name", "default",
                               "value", "preview"), ("operation", "parameter")),
    "move": _spec("Rename / move a file and update the imports (language server willRenameFiles, or the Python "
                  "imports through the AST)", ("path", "new_path", "preview"), ("path", "new_path")),
}

# Edits files in place, reversibly (one restore point: undo_changes); a deletion a server asks for is confirmed first
REFACTOR_ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
