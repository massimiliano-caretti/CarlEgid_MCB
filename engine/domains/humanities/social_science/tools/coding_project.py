"""The SocialCodingProjectTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import OFFLINE_READ, _SocialTool, _existing, _json


# --------------------------------------------------------------------------- #
# Qualitative coding, ELAN, networks
# --------------------------------------------------------------------------- #

class SocialCodingProjectTool(_SocialTool):
    name = "social_coding_project"
    module = "qualitative"
    read_only = True
    description = ("Reads a qualitative coding project without changing it: REFI-QDA .qdpx / .qde / .qdc (the "
                   "exchange format of NVivo, ATLAS.ti, MAXQDA, QualCoder, Taguette), a QualCoder project (.qda) "
                   "or a QualCoder project folder holding data.qda, a Taguette database (.sqlite / .sqlite3 / .db): "
                   "the code tree, how often each code is used, sample segments, memos.")
    input_schema = {"type": "object", "properties": {"path": {
        "type": "string", "description": "The project file (.qdpx, .qde, .qdc, .qda, .sqlite, .sqlite3, .db) or a "
                                         "QualCoder project folder"}}, "required": ["path"]}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.domains.humanities.social_science.formats import read_coding_project

        return ToolResult(_json(await asyncio.to_thread(read_coding_project, _existing(arguments, context))))
