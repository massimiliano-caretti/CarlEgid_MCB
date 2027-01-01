"""Input schemas and MCP annotations of the artifact tools (the contract the strict argument check applies)."""

from __future__ import annotations

from engine.assistant.artifacts.store import CAPABILITIES
from engine.tools.framework.definition import ToolAnnotations

ARTIFACT_ID = {"type": "string", "description": "The artifact's id (from artifact_list or an earlier publish)"}

PUBLISH_SCHEMA = {
    "type": "object",
    "properties": {
        "artifact_id": {**ARTIFACT_ID, "description": "To update; omit to create"},
        "title": {"type": "string", "description": "Short name (to create)"},
        "kind": {"type": "string", "default": "page",
                 "description": "page = HTML; document, slides ('# Title' a slide) = Markdown; spreadsheet = CSV, "
                                "=SUM(B2:B5); dashboard = 'chart: bar x=col y=col', CSV; whiteboard = 'note: ...', "
                                "'arrow: A -> B'; voice = text, 'voice: sara' first; react; mermaid; svg; code; "
                                "quiz = '## Q?', '- [x] right'; infographic = 'stat: 72% | label'; conceptmap = "
                                "'- idea' tree; timeline = 'date | title | text'; form = 'field:', 'out:'; board = "
                                "'## Column', '- card'; projectmap = 'folder: path'; audiosummary = one-voice "
                                "script; explainer = 'A -> B | caption' steps"},
        "content": {"type": "string", "description": "Its text, in the kind's simple format"},
        "edits": {"type": "array", "description": "Small changes, applied in order",
                  "items": {"type": "object", "properties": {
                      "old": {"type": "string", "description": "Current text, found once"},
                      "new": {"type": "string", "description": "What replaces it"},
                      "path": {"type": "string", "description": "The file (the main one when omitted)"},
                  }}},                  # old / new checked by the tool: an op given here goes to ops (publish_args)
        "ops": {"type": "array", "description": "Changes, as the open artifact's note shows",
                "items": {"type": "object", "properties": {
                    "op": {"type": "string", "description": "add, replace, delete..."},
                    "at": {"type": ["integer", "string"], "description": "What it acts on"},
                    "text": {"type": "string", "description": "New content"}}}},
        "cells": {"type": "object", "description": 'Sheet cells: {"B3": "=SUM(B1:B2)"}',
                  "additionalProperties": {"type": ["string", "number", "null"]}},
        "files": {"type": ["array", "object"], "description": "Files to add or replace",
                  "additionalProperties": {"type": ["string", "null"]},
                  "items": {"type": "object", "properties": {
                      "path": {"type": "string", "description": "e.g. index.html, data.csv"},
                      "content": {"type": ["string", "null"], "description": "Text; null removes the file"},
                      "from": {"type": "string", "description": "Or a chat picture's path"},
                  }, "required": ["path"]}},
        "description": {"type": "string", "description": "A gallery line"},
        "icon": {"type": "string", "description": "A generic word (chart, map)"},
        "label": {"type": "string", "description": "Names this version"},
        "folder": {"type": "string", "description": "Its folder"},
        "base_version": {"type": "integer",
                         "description": "The version it builds on"},
        "capabilities": {"type": "array", "items": {"type": "string", "enum": list(CAPABILITIES)},
                         "description": "What the page uses (none: static)"},
    },
    "required": [],
}

READ_SCHEMA = {
    "type": "object",
    "properties": {
        "artifact_id": ARTIFACT_ID,
        "path": {"type": "string", "description": "The file (the entry when omitted)"},
        "version": {"type": "integer", "minimum": 1, "description": "The current one when omitted"},
        "part": {"type": "string", "description": "'§3', a title, lines '120-180' or 'outline'"},
    },
    "required": ["artifact_id"],
}

LIST_SCHEMA = {
    "type": "object",
    "properties": {
        "scope": {"type": "string", "enum": ["mine", "shared", "all"], "default": "mine",
                  "description": "mine / all = all the user's artifacts; shared = shared by link"},
        # no enum: the list of kinds grows; a kind's other names are read by publish_args.kind_of
        "kind": {"type": "string", "description": "Only this kind (document, slides...)"},
        "query": {"type": "string", "description": "Words in the title or description"},
    },
    "required": [],
}

READ_ONLY_LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
PUBLISHING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                             open_world_hint=False)
