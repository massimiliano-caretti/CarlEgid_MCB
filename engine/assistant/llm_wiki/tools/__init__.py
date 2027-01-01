"""
The wiki's tools, one per file, in the canonical tool model (docs/TOOL_MODEL.md):

    wiki_read      a page (or an earlier revision), a source, SCHEMA, index, log
    wiki_search    pages by their words (BM25, no model)
    wiki_add       a source kept as read, a page written or revised, an answer filed back
    wiki_check     the deterministic health check

Registered only with llm_wiki.enabled on (engine/assistant/llm_wiki/register.py). Schemas and annotations:
schemas.py; whose wiki and the writer's label: common.py.
"""
