"""
Targeted ops of the kinds written as one source file (docs/ARTIFACTS.md §6 "Targeted edits"): a page or an SVG by
element, a React app or a code snippet by function / component name, a Mermaid diagram by node or edge.

    path = source_path(kind, paths)          # the file the ops change (index.html, App.jsx, snippet.py, ...)
    text = apply(kind, path, text, ops)      # Problem (one short line) when an op cannot be applied
    HOWTO[kind]                              # the one line of the turn note

Whatever the op, the change is confined to the element / definition / line it names (the spans of html_ops,
code_ops, mermaid_ops); the caller reports the lines that changed (change_report.py).
"""

from __future__ import annotations

from engine.assistant.artifacts.edits.common import Problem

SOURCE_KINDS = ("page", "react", "code", "svg", "mermaid")
PREFER = (" Change only what the message asks: prefer ops or edits=[{\"old\": <lines copied from the source>, "
          "\"new\": ...}] to rewriting the whole file; send the whole file as content only when most of it changes.")
HOWTO = {
    "page": ('Targeted ops: ops=[{"op": "replace|replace_inner|add|delete", "at": "<#id, tag, .class or '
             'tag[attr=value] of ONE element>", "text": "<HTML>", "where": "end|start|before|after"}] (replace = the '
             "element's whole new HTML; replace_inner = what is between its tags; add puts text inside it at the end "
             "or start, or before / after it)." + PREFER),
    "svg": ('Targeted ops: ops=[{"op": "replace|replace_inner|add|delete", "at": "<#id or tag of ONE element>", '
            '"text": "<SVG markup>", "where": "end|start|before|after"}].' + PREFER),
    "react": ('Targeted ops: ops=[{"op": "replace|add|delete", "at": "<the component or function name>", "text": '
              '"<its whole new code, from its first line>"}] (add: a new one after it).' + PREFER),
    "code": ('Targeted ops: ops=[{"op": "replace|add|delete", "at": "<the function or class name>", "text": '
             '"<its whole new code, from its first line>"}] (add: a new one after it).' + PREFER),
    "mermaid": ('Targeted ops: ops=[{"op": "replace|add|delete", "at": "<a node id, or an edge like A --> B>", '
                '"text": "<the new line(s)>"}] (add: after that line; no at = at the end).' + PREFER),
}


def source_path(kind: str, paths: list[str]) -> str | None:
    """The one source file of the kind among `paths` (rendering.source_entry), None when there is none."""
    from engine.assistant.artifacts.rendering import source_entry

    return source_entry(kind, dict.fromkeys(paths, {}))


def apply(kind: str, path: str, text: str, ops: list[dict]) -> str:
    """The source with the ops applied in order (Problem: why one cannot be)."""
    from engine.assistant.artifacts.edits import code_ops, html_ops, mermaid_ops

    if kind in ("page", "svg"):
        return html_ops.apply(text, ops)
    if kind in ("react", "code"):
        return code_ops.apply(text, ops, path)
    if kind == "mermaid":
        return mermaid_ops.apply(text, ops)
    raise Problem(f"a {kind} has no targeted ops: use edits or content")


__all__ = ["HOWTO", "SOURCE_KINDS", "apply", "source_path"]
