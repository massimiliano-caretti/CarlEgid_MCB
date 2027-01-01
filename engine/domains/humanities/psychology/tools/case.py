"""The PsychCaseTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    CASE_DESCRIPTION, CASE_OPERATIONS, CASE_SCHEMA, OFFLINE_APPEND)
from engine.tools.media.subtitles import unique_output

from engine.domains.humanities.psychology.tools.common import _PsychTool, _finish, _require, _store


# --------------------------------------------------------------------------- #
# Case outputs
# --------------------------------------------------------------------------- #

class PsychCaseTool(_PsychTool):
    name = "psych_case"
    read_only = False                                # writes drafts / exports in the chat's outputs folder
    description = CASE_DESCRIPTION
    input_schema = CASE_SCHEMA
    operations = CASE_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_APPEND

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology import reports
        from engine.domains.humanities.psychology.store import StoreError

        refusal = self.gate(context)
        if refusal:
            return ToolResult.failure(refusal)
        action = str(arguments.get("action") or "")
        store = _store(context)
        outputs = context.workspace / "outputs"
        try:
            self.mark(context)
            if action == "export" and arguments.get("export") == "research":
                cases = [store.get(c["id"]) for c in store.cases()]
                rows = reports.research_rows(cases)
                if not rows:
                    return ToolResult.failure("no scored scales in the cases yet")
                from engine.domains.humanities.social_science.data import Dataset, write_csv

                dataset = Dataset({name: [r[name] for r in rows] for name in rows[0]})
                target = write_csv(dataset, unique_output(outputs, "psychology_research_export", ".csv"))
                store.audit("anonymised research export", context.conversation_id, detail=f"{len(rows)} rows")
                return _finish(context, f"{len(rows)} anonymised rows written to {target.name} (random case codes, "
                                        "relative days, scale totals only; no names, dates or free text). The "
                                        "social-science agent can analyse it.", [target])
            case = store.get(str(arguments.get("case") or ""))
            if action == "summary":
                return _finish(context, to_json({"case": {k: case[k] for k in ("id", "label", "created")},
                                               "consent": store.consent(case), "sessions": case["sessions"]}))
            if action == "trend":
                data = reports.trend(case)
                if not data["rows"]:
                    return ToolResult.failure("no scored scales in this case yet")
                target = unique_output(outputs, f"case_{case['id']}_trend", ".svg")
                target.write_text(reports.trend_svg(case), encoding="utf-8")
                return _finish(context, to_json(data["rows"]), [target])
            if action == "report":
                professional = store.declaration(context.conversation_id)
                text = reports.draft(case, str(arguments.get("kind") or "formulation"),
                                     dict(arguments.get("sections") or {}), professional)
                stem = f"case_{case['id']}_{arguments.get('kind') or 'formulation'}_draft"
                if arguments.get("format") == "docx":
                    problem = _require(context, ["python_docx"])
                    if problem:
                        return ToolResult.failure(problem)
                    target = await asyncio.to_thread(reports.write_docx, text,
                                                     unique_output(outputs, stem, ".docx"))
                else:
                    target = unique_output(outputs, stem, ".md")
                    target.write_text(text, encoding="utf-8")
                store.audit("report draft written", context.conversation_id, case["id"], target.name)
                return _finish(context, f"Draft written to {target.name} (NOT encrypted: an export the professional "
                                        "asked for; keep it with the clinical records).\n\n" + text, [target])
            if action == "export" and arguments.get("export") == "fhir":
                target = unique_output(outputs, f"case_{case['id']}_fhir", ".json")
                target.write_text(to_json(reports.fhir_bundle(case)), encoding="utf-8")
                store.audit("FHIR export", context.conversation_id, case["id"], target.name)
                return _finish(context, f"FHIR R4 Bundle written to {target.name} (Observations, status "
                                        "preliminary).", [target])
        except (ValueError, OSError, StoreError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure(f"unknown action {action!r}")
