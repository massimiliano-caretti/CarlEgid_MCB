"""
The society agent's main-loop tool (society.md `main_tools`, I217 M2 g): news_headlines. Kept apart from the agent's
tools so that creating it at startup imports this module and the schemas only: the feed reader, the digest, the
source and personal stores (engine/domains/humanities/society/tools.py) are imported when headlines are asked.
"""

from __future__ import annotations

from engine.assistant import faithful_news
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.society.tool_schemas import HEADLINES_SCHEMA, ONLINE_READ
from engine.tools.framework.base import ToolContext, ToolResult, truncate


class NewsHeadlinesTool(DomainTool):
    """Main-loop tool (keyword-only): the latest headlines without delegating."""
    name = "news_headlines"
    group = "web"
    read_only = True
    description = ("Latest HEADLINES of the user's news sources, fetched online (title, outlet, time, link; muted "
                   "topics hidden). source = only that one. A full digest by topic: news_digest.")
    input_schema = HEADLINES_SCHEMA
    annotations = ONLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        # the agent's feed reading, digest and stores, read from tools.py when a headline is asked (tests patch there)
        from engine.domains.humanities.society import tools

        names = [arguments["source"]] if arguments.get("source") else None
        try:
            items, read, failed, _ = await tools.collect(context, names)
        except tools.SourceError as exc:
            return ToolResult.failure(str(exc))
        kept, _ = tools.apply_preferences(items, tools.personal_store(context).preferences())
        kept.sort(key=lambda item: item.date, reverse=True)
        limit = max(1, min(30, int(arguments.get("limit") or 10)))
        lines = [f"- {i.title} — {i.source}{' [opinion]' if i.opinion else ''}, "
                 f"{i.date.replace('T', ' ')[:16] or 'no date'}\n  {i.link}" for i in kept[:limit]]
        # an AppliCE made from them says only what they say (engine/assistant/faithful_news.py)
        faithful_news.remember(context.conversation_id, [
            faithful_news.Headline(i.title, i.source, i.date.replace("T", " ")[:16], i.link) for i in kept[:limit]])
        text = ("HEADLINES (" + (", ".join(read) or "no source read") + ")\n" + faithful_news.READING_NOTE + "\n"
                + ("\n".join(lines) or "(no item)"))
        if failed:
            text += "\nNot read: " + ", ".join(f"{s} ({w})" for s, w in failed)
        return ToolResult(truncate(text, tools._limit(context)))
