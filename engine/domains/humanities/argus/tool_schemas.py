"""
Input schemas of Argus's CarlEgid tools (main_tools.py): lean on purpose, every token is paid in each turn that offers
them (keyword-gated, so only the turns that ask for Argus).
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations

DEPTH = {"type": "string", "enum": ["full", "fast", "lexical"],
         "description": "lexical = rules only, no model"}
LANGUAGE = {"type": "string", "description": "Report language it|en"}
TEXT = {"type": "string", "description": "The text (or path)"}
PATH = {"type": "string", "description": "Text file (txt md html docx pdf srt vtt)"}
FORMAT = {"type": "string", "enum": ["markdown", "json"], "default": "markdown", "description": "Output form"}

ANALYZE_TEXT_SCHEMA = {"type": "object", "properties": {
    "text": TEXT, "path": PATH, "depth": DEPTH, "language": LANGUAGE,
    "title": {"type": "string", "description": "A name for the saved analysis"},
    "format": FORMAT}, "required": []}

ANALYZE_AUDIO_SCHEMA = {"type": "object", "properties": {
    "path": {"type": "string", "description": "Audio/video file (mp3 wav ogg m4a flac...)"},
    "depth": DEPTH, "language": LANGUAGE,
    "quality": {"type": "string", "enum": ["auto", "fast", "accurate"], "default": "auto",
                "description": "auto = accurate if installed"},
    "speech_language": {"type": "string", "description": "Spoken language, e.g. it"}},
    "required": ["path"]}

COMPARE_SCHEMA = {"type": "object", "properties": {
    "sources": {"type": "array", "items": {"type": "object", "properties": {
        "title": {"type": "string", "description": "Its name"}, "text": {"type": "string", "description": "Its text"},
        "path": {"type": "string", "description": "Or its file"}}},
        "description": "2-6 sources on one topic (opposite: one)"},
    "mode": {"type": "string", "enum": ["compare", "opposite"], "default": "compare",
             "description": "opposite = steelman of the other side"},
    "depth": DEPTH, "language": LANGUAGE}, "required": ["sources"]}

TECHNIQUES_SCHEMA = {"type": "object", "properties": {
    "text": TEXT, "path": PATH, "depth": DEPTH, "language": LANGUAGE}, "required": []}

REPORT_SCHEMA = {"type": "object", "properties": {
    "id": {"type": "string", "description": "Saved analysis id (unset: list)"},
    "format": FORMAT, "language": LANGUAGE}, "required": []}

# Analyses write their record to CarlEgid's data folder (and a Markdown copy to the outputs): not a pure read
SAVES = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
