"""The wiki_check tool."""

from __future__ import annotations

import json
import logging

from engine.assistant.llm_wiki import check
from engine.assistant.llm_wiki.tools import schemas as s
from engine.assistant.llm_wiki.tools.common import GROUP, off_loop, options_of, refused, wiki_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)
CORRECTION_KIND = "wiki_contradiction"


def _record(count: int) -> None:
    """The contradictions counted in the one corrections registry (llm_wiki.record_corrections): the kind only."""
    from engine.assistant.corrections import registry

    for _ in range(min(count, check.MAX_LISTED)):          # one case per contradiction found
        registry.record(CORRECTION_KIND, "wiki")
    if count:
        logger.info("Wiki check: %d contradictions recorded as %s", count, CORRECTION_KIND)


class WikiCheckTool(Tool):
    name = "wiki_check"
    group = GROUP
    read_only = True
    keyword_only = True
    description = ("Checks the health of the LLM Wiki without a model, the same wiki giving the same report: "
                   "pages that state different dates or numbers for one subject, [[links]] to pages not written "
                   "yet, pages nothing links to, pages whose sources got a newer version or whose cited pages "
                   "changed, sources edited by hand, pages resting on no source, pages rewritten so often they "
                   "should be rebuilt from their sources, old pages. Local, reads only.")
    input_schema = s.CHECK_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        wiki, why = wiki_of(context)
        if wiki is None:
            return refused(why)
        options = options_of(context)
        sections = tuple(arguments.get("sections") or check.SECTIONS)
        report = await off_loop(check.run, wiki, int(getattr(options, "rewrite_limit", 8)),
                                int(getattr(options, "stale_days", 365)), sections)
        if getattr(options, "record_corrections", False) is True:
            await off_loop(_record, report["counts"].get("contradictions", 0))
        counts = ", ".join(f"{key} {value}" for key, value in report["counts"].items())
        head = f"Wiki check: {report['pages']} pages, {report['sources']} sources; {counts}."
        found = {key: value for key, value in report.items() if key in check.SECTIONS and value}
        if not found:
            return ToolResult(head + " Nothing to fix.")
        return ToolResult(head + "\n" + json.dumps(found, ensure_ascii=False, indent=1))
