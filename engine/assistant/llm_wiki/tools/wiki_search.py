"""The wiki_search tool."""

from __future__ import annotations

from engine.assistant.llm_wiki.tools import schemas as s
from engine.assistant.llm_wiki.tools.common import GROUP, off_loop, options_of, refused, wiki_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult


class WikiSearchTool(Tool):
    name = "wiki_search"
    group = GROUP
    read_only = True
    keyword_only = True
    description = ("Finds pages of the LLM Wiki by their words (BM25 over titles and text, no model): slug, "
                   "title, kind, revision and a one-line summary each, best first. Read the pages found with "
                   "wiki_read before answering from them. Local, reads only.")
    input_schema = s.SEARCH_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wiki, why = wiki_of(context)
        if wiki is None:
            return refused(why)
        most = int(getattr(options_of(context), "search_results", 8) or 8)
        limit = max(1, min(50, int(arguments.get("limit") or most)))
        query = str(arguments.get("query") or "")
        rows = await off_loop(wiki.search, query, limit, str(arguments.get("kind") or ""))
        if not rows:
            return ToolResult(f"No page of the wiki matches {query!r}.")
        lines = [f"- `{row['slug']}` ({row['kind']}, r{row['revision']}, score {row['score']}): {row['title']}"
                 f" — {row['summary']}" for row in rows]
        return ToolResult(f"{len(rows)} pages, best first:\n" + "\n".join(lines))
