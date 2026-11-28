"""The SocialStatsFileTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import OFFLINE_READ, _SocialTool, _existing, _json


class SocialStatsFileTool(_SocialTool):
    name = "social_stats_file"
    module = "statistics"
    read_only = True
    description = ("Reads a jamovi .omv or JASP .jasp file (variables and the results as text) or a LimeSurvey "
                   "survey structure .lss (groups, questions, codes). Response exports (CSV / SPSS) go to "
                   "social_read_data. Changes nothing.")
    input_schema = {"type": "object", "properties": {"path": {
        "type": "string", "description": "The .omv, .jasp or .lss file"}}, "required": ["path"]}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science.formats import read_limesurvey_structure, read_stats_archive

        source = _existing(arguments, context)
        suffix = source.suffix.lower()
        if suffix in (".omv", ".jasp"):
            return ToolResult(_json(read_stats_archive(source)))
        if suffix == ".lss":
            return ToolResult(_json(read_limesurvey_structure(source)))
        return ToolResult.failure("social_stats_file reads .omv (jamovi), .jasp (JASP) and .lss (LimeSurvey)")
