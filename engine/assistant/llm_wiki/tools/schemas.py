"""Input schemas and MCP annotations of the wiki tools (the contract the strict argument check applies)."""

from __future__ import annotations

from engine.assistant.llm_wiki.check import SECTIONS
from engine.assistant.llm_wiki.pages import KINDS
from engine.assistant.llm_wiki.store import SOURCE_ORIGINS
from engine.tools.framework.definition import ToolAnnotations

# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #

_NAMES = {"type": "array", "items": {"type": "string"}, "maxItems": 50}

READ_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 200,
                 "description": "A page's title or slug; 'source:<id>' for a source; 'SCHEMA' for the conventions, "
                                "'index' for the catalogue, 'log' for the last events"},
        "revision": {"type": "integer", "minimum": 1,
                     "description": "An earlier revision of the page (omit for the current one)"},
    },
    "required": ["name"],
}
SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 500, "description": "Words to look for"},
        "kind": {"type": "string", "enum": list(KINDS), "description": "Only pages of this kind"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8,
                  "description": "How many pages, best first"},
    },
    "required": ["query"],
}
ADD_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["source", *KINDS, "rebuild"],
                 "description": "'source' keeps a text as read (never edited later); 'answer' files an answer "
                                "(title = the question); 'rebuild' rewrites the page named by title from its "
                                "sources only (a local model writes it; for pages wiki_check flags as drift, "
                                "altered or stale); the others write a page"},
        "title": {"type": "string", "minLength": 1, "maxLength": 200,
                  "description": "The page's title (its name in [[links]]), the source's name, or the question"},
        "text": {"type": "string", "minLength": 1,
                 "description": "Markdown: the source as read, the page's body, or the answer (not for 'rebuild')"},
        "sources": {**_NAMES, "description": "Source ids the page rests on (returned when each source was added)"},
        "pages": {**_NAMES, "description": "Titles or slugs of the pages it builds on"},
        "summary": {"type": "string", "maxLength": 200, "description": "One line for the index"},
        "expected_revision": {"type": "integer", "minimum": 0,
                              "description": "The revision read before rewriting (0 = a new page): refused if "
                                             "another writer changed it since"},
        "origin": {"type": "string", "enum": list(SOURCE_ORIGINS), "description": "Where a source comes from"},
        "url": {"type": "string", "maxLength": 2000, "description": "Where a source was read, if anywhere"},
        "latest": {"type": "boolean", "default": False,
                   "description": "'rebuild' only: read the newest version of each source (a stale page) instead "
                                  "of the versions the page cited"},
        "model": {"type": "string", "maxLength": 120,
                  "description": "The model that wrote the text, when the caller is not CarlEgid's own turn; for "
                                 "'rebuild', the local model to write with"},
        "author": {"type": "string", "maxLength": 120,
                   "description": "Who writes (an agent, an MCP client), recorded with the page"},
    },
    "required": ["kind", "title"],
}
CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "sections": {"type": "array", "items": {"type": "string", "enum": list(SECTIONS)}, "uniqueItems": True,
                     "description": "Only these checks (omit for all of them)"},
    },
    "required": [],
}

# --------------------------------------------------------------------------- #
# Annotations
# --------------------------------------------------------------------------- #

READ_ONLY_LOCAL = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
ADDING = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
