"""The wiki_read tool."""

from __future__ import annotations

from engine.assistant.llm_wiki.pages import Record, render, slug_of
from engine.assistant.llm_wiki.store import Wiki
from engine.assistant.llm_wiki.tools import schemas as s
from engine.assistant.llm_wiki.tools.common import GROUP, off_loop, refused, wiki_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult

SOURCE_PREFIX = "source:"
MAX_SOURCE_OUTPUT = 60_000


def _read(wiki: Wiki, name: str, revision: int | None) -> str | None:
    """The text to show for a name, or None when nothing has it."""
    special = wiki.special(name)
    if special is not None:
        return special
    if name.lower().startswith(SOURCE_PREFIX):
        record = wiki.source_text(name[len(SOURCE_PREFIX):].strip())
        if record is None:
            return None
        text = render(record.meta, record.body)
        return text if len(text) <= MAX_SOURCE_OUTPUT else text[:MAX_SOURCE_OUTPUT] + "\n… (the source goes on)"
    slug = slug_of(name)
    with wiki.lock:
        record: Record | None = wiki.revision_of(slug, revision) if revision else wiki.pages.get(slug)
        if record is None:
            return None
        earlier = wiki.history(slug)
    note = f"\n\n(earlier revisions kept: {', '.join(map(str, earlier))})" if earlier else ""
    return f"Page `{slug}`:\n" + render(record.meta, record.body) + note


class WikiReadTool(Tool):
    name = "wiki_read"
    group = GROUP
    read_only = True
    keyword_only = True
    description = ("Reads one page of the LLM Wiki with its record (kind, the sources and pages it rests on, the "
                   "model and author that wrote it, its revision), an earlier revision of it, a source as it was "
                   "read ('source:<id>'), the conventions ('SCHEMA'), the catalogue ('index') or the last events "
                   "('log'). Read SCHEMA before writing, and a page before rewriting it. Local, reads only.")
    input_schema = s.READ_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wiki, why = wiki_of(context)
        if wiki is None:
            return refused(why)
        name = str(arguments.get("name") or "").strip()
        revision = arguments.get("revision")
        text = await off_loop(_read, wiki, name, int(revision) if revision else None)
        if text is None:
            return refused(f"nothing named {name!r} in the wiki (wiki_search finds pages by their words)")
        return ToolResult(text)
