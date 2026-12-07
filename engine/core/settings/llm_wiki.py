"""
The LLM Wiki (engine/assistant/llm_wiki; TODO_LIST LW1, docs/LLM_WIKI.md): a knowledge base of plain markdown the
model keeps: immutable sources, pages of summaries and concepts with their provenance, a schema of conventions,
answers filed back as pages, deterministic health checks.

OFF by default: off, nothing is registered, read or written (the tool list, the prompts, the MCP server's tool list
and the start-up are byte-identical). The model that writes a page is the agent that calls wiki_add; the one model
call of the wiki is the rebuild of a page from its sources that a caller asks for (wiki_add kind "rebuild").
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LlmWikiSettings:
    enabled: bool = False                    # the wiki: its four tools (wiki_read / wiki_search / wiki_add / wiki_check) and its folder <data>/llm_wiki
    user_wikis: bool = False                 # accounts other than the owner get a wiki of their own (off: only the owner's turns use the wiki)
    mcp_serve: bool = True                   # with the wiki on, `carlegid mcp-serve` offers wiki_read / wiki_search / wiki_check to MCP clients
    mcp_add: bool = True                     # ... and wiki_add (it never deletes: a rewritten page keeps its earlier revisions)
    record_corrections: bool = False         # wiki_check counts its contradictions in the one corrections registry (kinds only, no text)
    max_page_chars: int = 40_000             # a page longer than this is refused (split it into concept pages)
    max_source_chars: int = 2_000_000        # a source longer than this is refused
    rewrite_limit: int = 8                   # a page rewritten more often than this is flagged for a rebuild from its sources (summary drift)
    stale_days: int = 365                    # a page not reviewed for this many days while its sources got newer versions is stale
    history_keep: int = 20                   # earlier revisions kept per page (the oldest go first)
    search_results: int = 8                  # pages a search returns at most
