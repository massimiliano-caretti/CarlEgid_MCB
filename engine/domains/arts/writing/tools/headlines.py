"""The WritingHeadlinesTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _json, writing_settings


class WritingHeadlinesTool(DomainTool):
    name = "writing_headlines"
    group = "general"
    read_only = True
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    description = schemas.HEADLINES_DESCRIPTION
    input_schema = schemas.HEADLINES

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.headlines import compare

        variants = arguments.get("variants") or []
        if not isinstance(variants, list):
            return ToolResult.failure("variants must be a list of strings")
        try:
            limit = int(arguments.get("limit") or writing_settings(context).headline_limit)
            return ToolResult(_json(compare([str(v) for v in variants], str(arguments.get("keyword") or ""), limit,
                                            bool(arguments.get("news")))))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
