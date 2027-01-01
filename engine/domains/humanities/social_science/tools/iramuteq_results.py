"""The SocialIramuteqResultsTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import OFFLINE_READ, _SocialTool, _existing, _json


class SocialIramuteqResultsTool(_SocialTool):
    name = "social_iramuteq_results"
    module = "iramuteq"
    read_only = True
    description = ("Reads an IRaMuTeQ result folder (an analysis made in IRaMuTeQ): its settings (.ira / .cfg), "
                   "reports and CSV tables, to explain or cross-check it. Changes nothing.")
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "The result folder"}},
                    "required": ["path"]}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science.formats import read_result_folder

        return ToolResult(_json(read_result_folder(_existing(arguments, context))))
