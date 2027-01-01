"""The PsychCriteriaTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    CRITERIA_DESCRIPTION, CRITERIA_OPERATIONS, CRITERIA_SCHEMA,
    OFFLINE_APPEND)

from engine.domains.humanities.psychology.tools.common import (
    _PsychTool,
    _finish,
    _readable,
    _risk_flag,
    psychology_settings,
)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Criteria mapping and proposals
# --------------------------------------------------------------------------- #

class PsychCriteriaTool(_PsychTool):
    name = "psych_criteria"
    read_only = False                                # stores the mapping / proposal in the case
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("transcript",)
    description = CRITERIA_DESCRIPTION
    input_schema = CRITERIA_SCHEMA
    operations = CRITERIA_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_APPEND

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology import criteria, risk, transcripts
        from engine.domains.humanities.psychology.store import StoreError

        refusal = self.gate(context)
        if refusal:
            return ToolResult.failure(refusal)
        action, case_id = str(arguments.get("action") or ""), str(arguments.get("case") or "")
        source = str(arguments.get("source") or "icd11")
        if source == "dsm5tr" and not _dsm_available(context):
            return ToolResult.failure("DSM-5-TR criteria are used only from the professional's licensed copy "
                                      "(psychology.dsm_file, or read it from the file they give): it is never bundled "
                                      "with CarlEgid. Use source=icd11 otherwise.")
        try:
            scope = "transcripts" if arguments.get("transcript") else "conversation"
            store, _case = self.case_with(context, case_id, scope)
            self.mark(context)
            if action == "propose":
                if not arguments.get("code") and not arguments.get("title"):
                    return ToolResult.failure("a proposal needs the category code or title")
                proposal = {"code": str(arguments.get("code") or ""), "title": str(arguments.get("title") or ""),
                            "source": source, "confidence": str(arguments.get("confidence") or "low"),
                            "uncertainty": list(arguments.get("uncertainty") or []),
                            "differentials": list(arguments.get("differentials") or []),
                            "explore_next": list(arguments.get("explore_next") or []),
                            "mapping": str(arguments.get("mapping") or ""), "status": "PROPOSED"}
                stored = store.add(case_id, context.conversation_id, "proposals", proposal,
                                   audit_detail=f"proposal {proposal['code']}")
                return _finish(context, f"PROPOSED (pending the professional's decision, id {stored['id']}): "
                                        f"{to_json(proposal)}\nThe professional confirms, corrects or rejects it with "
                                        "psych_session action=decide.")
            if action != "map":
                return ToolResult.failure(f"unknown action {action!r}")
            if arguments.get("transcript"):
                path = _readable(arguments["transcript"], context)
                text, turns = await asyncio.to_thread(transcripts.load, path)
            else:
                text = str(arguments.get("text") or "")
                turns = transcripts.turns_of(text)
            if not turns:
                return ToolResult.failure("no transcript: give the session transcript (path) or its text")
            result = criteria.map_criteria(list(arguments.get("criteria") or []), turns, arguments.get("rule"),
                                           list(arguments.get("clinician_speakers") or []))
        except (ValueError, OSError, StoreError) as exc:
            return ToolResult.failure(str(exc))
        result["source"] = ("ICD-11 (WHO)" if source == "icd11" else "DSM-5-TR (the professional's licensed copy)")
        result["words_per_speaker"] = transcripts.speakers(turns)
        stored = store.add(case_id, context.conversation_id, "mappings",
                           {k: v for k, v in result.items() if k != "criteria"} | {"criteria_ids": result["met"]},
                           audit_detail="criteria mapped")
        clinicians = list(arguments.get("clinician_speakers") or [])
        patient_speakers = [s for s in result["words_per_speaker"] if s not in clinicians] if clinicians else None
        alert = _risk_flag(context, store, case_id, risk.screen(turns, patient_speakers), [])
        return _finish(context, (alert + "\n\n" if alert else "") + to_json(result)
                       + f"\nMapping {stored['id']} stored. Criteria with outcome 'open' or 'met_unverified' are "
                         "what to explore next; quotes not found are not evidence.")


def _dsm_available(context: ToolContext) -> bool:
    services: SettingsView = context.services
    configured = psychology_settings(services.settings).dsm_file
    return bool(configured) and Path(configured).expanduser().is_file()
