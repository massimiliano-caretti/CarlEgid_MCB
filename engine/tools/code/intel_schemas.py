"""
Descriptions, input schemas and MCP annotations of the code-intelligence tools of intel.py (file_outline,
code_navigation, lookup_api, editor_context): kept here so intel.py stays within its line limit. Kept short: they
travel in every coding turn's prompt (tests/unit/tools/framework/test_schema_tokens.py).
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations

NAV_ACTIONS = ("definition", "references", "hover", "symbols", "callers", "callees", "diagnostics")
_LOCAL_QUERY = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

FILE_OUTLINE = (
    "Outline of a code file (classes, functions, methods with signature and line), or the symbols of a folder's "
    "first 40 code files: then read only the lines you need.",
    {"type": "object", "properties": {"path": {"type": "string", "default": ".", "description": "File or folder"}}},
    _LOCAL_QUERY,
)

CODE_NAVIGATION = (
    "Code intelligence for a symbol or position: definition, references, hover, symbols (by name), callers, callees, "
    "diagnostics of a file; from a language server, jedi or a text search (named in the answer). Several hops: "
    "code_graph.",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(NAV_ACTIONS), "default": "definition", "description": "Lookup"},
            "symbol": {"type": "string", "description": "e.g. 'Config.timeout'"},
            "path": {"type": "string", "default": ".", "description": "File or folder"},
            "line": {"type": "integer", "description": "1-based line"},
            "column": {"type": "integer", "description": "1-based column"},
        },
    },
    _LOCAL_QUERY,
)

LOOKUP_API = (
    "Signature, docs, source, version and members of an installed Python module, class or function (e.g. "
    "'pandas.DataFrame.merge'), instead of guessing. Imports it in the sandbox.",
    {"type": "object", "properties": {"name": {"type": "string", "description": "Dotted name"}}, "required": ["name"]},
    ToolAnnotations(idempotent_hint=True),
)

EDITOR_CONTEXT = (
    "What the user sees in their editor (VS Code / JetBrains extension): active file, visible lines, selection, "
    "problems, open files (last 15 minutes). For 'this function', 'this error', 'the file I have open'.",
    {"type": "object", "properties": {}},
    _LOCAL_QUERY,
)
