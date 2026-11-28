"""The PsychScaleTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    OFFLINE_APPEND, SCALE_DESCRIPTION, SCALE_SCHEMA)

from engine.domains.humanities.psychology.tools.common import _PsychTool, _finish, _readable, _risk_flag


# --------------------------------------------------------------------------- #
# Scales
# --------------------------------------------------------------------------- #

class PsychScaleTool(_PsychTool):
    name = "psych_scale"
    read_only = False                                # stores the result in the case
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = SCALE_DESCRIPTION
    input_schema = SCALE_SCHEMA
    annotations = OFFLINE_APPEND

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology import scales
        from engine.domains.humanities.psychology.store import StoreError

        refusal = self.gate(context)
        if refusal:
            return ToolResult.failure(refusal)
        case_id = str(arguments.get("case") or "")
        try:
            store = None
            if case_id:
                store, _case = self.case_with(context, case_id, "questionnaires")
            answers = arguments.get("answers")
            if arguments.get("path"):
                path = _readable(arguments["path"], context)
                rows = await asyncio.to_thread(_table_rows, path)
                index = int(arguments.get("row") or 0)
                if not 0 <= index < len(rows):
                    return ToolResult.failure(f"{path.name} has {len(rows)} data rows")
                answers = scales.from_table(str(arguments["scale"]), rows[index], list(arguments.get("columns") or []))
            self.mark(context)
            result = scales.score(str(arguments["scale"]), list(answers or []))
        except (ValueError, OSError, StoreError) as exc:
            return ToolResult.failure(str(exc))
        items = [dict(i, scale=result["scale"]) for i in result["risk_items"]]
        text = to_json(result)
        if store is not None:
            stored = store.add(case_id, context.conversation_id, "scales", result,
                               audit_detail=f"{result['key']} scored")
            text += f"\nStored in case {case_id} (result {stored['id']})."
        alert = _risk_flag(context, store, case_id, [], items)
        return _finish(context, (alert + "\n\n" if alert else "") + text
                       + "\nA screening score is not a diagnosis: the patient-facing side never shows scores.")


def _table_rows(path: Path) -> list[dict]:
    """Rows of a questionnaire export: CSV (REDCap / LimeSurvey; delimiter sniffed) or Excel (first sheet)."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:                                       # read-only workbooks keep the file open until closed
            values = workbook.active.iter_rows(values_only=True)
            header = [str(h or "").strip() for h in next(values, ())]
            return [dict(zip(header, row)) for row in values if any(cell is not None for cell in row)]
        finally:
            workbook.close()
    from engine.domains.humanities.social_science.data import from_csv_text

    return from_csv_text(path.read_text(encoding="utf-8-sig", errors="replace"), path.name).row_dicts()
