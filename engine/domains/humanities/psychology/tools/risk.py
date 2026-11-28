"""The PsychRiskTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.humanities.psychology.tool_schemas import (
    OFFLINE_APPEND, RISK_DESCRIPTION, RISK_SCHEMA)

from engine.domains.humanities.psychology.tools.common import _PsychTool, _finish, _readable, _risk_flag


# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #

class PsychRiskTool(_PsychTool):
    name = "psych_risk"
    read_only = False                                # flags the session of the case
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("transcript",)
    description = RISK_DESCRIPTION
    input_schema = RISK_SCHEMA
    annotations = OFFLINE_APPEND

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology import risk, transcripts
        from engine.domains.humanities.psychology.store import StoreError

        refusal = self.gate(context)
        if refusal:
            return ToolResult.failure(refusal)
        case_id = str(arguments.get("case") or "")
        try:
            store = None
            if case_id:
                store, _case = self.case_with(context, case_id, "transcripts" if arguments.get("transcript")
                                              else "conversation")
            self.mark(context)
            if arguments.get("transcript"):
                _text, turns = await asyncio.to_thread(transcripts.load, _readable(arguments["transcript"], context))
            else:
                turns = transcripts.turns_of(str(arguments.get("text") or ""))
        except (ValueError, OSError, StoreError) as exc:
            return ToolResult.failure(str(exc))
        signs = risk.screen(turns, list(arguments.get("speakers") or []) or None)
        alert = _risk_flag(context, store, case_id, signs, [])
        return _finish(context, alert or "No risk phrase found by the screen. The screen is a word list: it never "
                                         "replaces the professional's own risk assessment.")
