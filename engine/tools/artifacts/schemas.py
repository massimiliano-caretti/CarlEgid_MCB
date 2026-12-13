"""Input schemas and MCP annotations of the artifact tools (the contract the strict argument check applies)."""

from __future__ import annotations

from engine.assistant.artifacts.store import CAPABILITIES, KINDS
from engine.tools.framework.definition import ToolAnnotations

ARTIFACT_ID = {"type": "string", "description": "The artifact's id (from artifact_list or an earlier publish)"}

PUBLISH_SCHEMA = {
    "type": "object",
    "properties": {
        "artifact_id": {**ARTIFACT_ID, "description": "The artifact to update; omit to create one"},
        "title": {"type": "string", "description": "A short name (needed to create)"},
        "kind": {"type": "string", "default": "page",
                 "description": "page = HTML; document = Markdown; slides = Markdown, '# Title' starts a slide; "
                                "spreadsheet = CSV, =SUM(B2:B5) formulas; dashboard = CSV with a line "
                                "'chart: bar x=col y=col'; whiteboard = lines 'note: ...', 'box: ...', 'arrow: A -> B'; "
                                "voice = text read aloud, first line 'voice: sara'; react = App.jsx; mermaid = diagram; "
                                "svg = image; code = the code; quiz = '## Q?', '- [x] right'; infographic = "
                                "'stat: 72% | label' lines"},
        "content": {"type": "string", "description": "The artifact's text, in its kind's simple format"},
        "edits": {"type": "array", "description": "Small changes, applied in order",
                  "items": {"type": "object", "properties": {
                      "old": {"type": "string", "description": "Text of the file as it is now, found once"},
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
                      "content": {"type": ["string", "null"], "description": "The file's text; null removes it"},
                      "from": {"type": "string", "description": "Or a picture of this chat: its path"},
                  }, "required": ["path"]}},
        "description": {"type": "string", "description": "One line shown in the gallery"},
        "icon": {"type": "string", "description": "One generic word (chart, map...)"},
        "label": {"type": "string", "description": "Names this version"},
        "folder": {"type": "string", "description": "Its folder"},
        "base_version": {"type": "integer",
                         "description": "The version this update builds on"},
        "capabilities": {"type": "array", "items": {"type": "string", "enum": list(CAPABILITIES)},
                         "description": "What the page may use (none = static)"},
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
        "kind": {"type": "string", "enum": list(KINDS), "description": "Only this kind"},
        "query": {"type": "string", "description": "Words in the title or description"},
    },
    "required": [],
}

READ_ONLY_LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
PUBLISHING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                             open_world_hint=False)
