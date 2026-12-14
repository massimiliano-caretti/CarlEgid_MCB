"""The artifact_list tool."""

from __future__ import annotations

import asyncio

from engine.assistant.artifacts.store import ArtifactError
from engine.tools.artifacts import schemas as s
from engine.tools.artifacts.common import GROUP, service_of, summary, viewer_of
from engine.tools.artifacts.publish_args import kind_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult

MAX_LISTED = 50


class ArtifactListTool(Tool):
    name = "artifact_list"
    group = GROUP
    read_only = True
    keyword_only = True
    description = ("Lists the user's ARTIFACTS (the Showcase, Vetrina), pinned first, then the most recently "
                   "updated: title, kind, version, id and address. Filter by scope, kind or words.")
    input_schema = s.LIST_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        service = service_of(context)
        given = arguments.get("kind") or None
        kind = (kind_of(given) or str(given)) if given else None          # "mappa mentale" -> conceptmap
        try:
            records = await asyncio.to_thread(service.list, viewer_of(context), arguments.get("scope") or "mine",
                                              kind, arguments.get("query") or None, None, MAX_LISTED)
        except ArtifactError as error:
            return ToolResult.failure(str(error.message))
        if not records:
            return ToolResult("No artifact found.")
        return ToolResult(f"{len(records)} artifact(s):\n" + "\n".join(f"- {summary(record)}" for record in records))
