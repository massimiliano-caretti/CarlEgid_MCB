"""The AgriRecordsTool tool."""

from __future__ import annotations

import asyncio
from datetime import date

from engine.core.i18n import msg
from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _free_name, _result
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Registers and garden files
# --------------------------------------------------------------------------- #

class AgriRecordsTool(DomainTool):
    name = "agri_records"
    group = "documents"
    read_only = False
    ACTIONS = schemas.RECORD_ACTIONS
    description = (
        "The farm registers CarlEgid keeps as CSV files in its own data folder (setting agriculture.data_dir, else "
        "<data_dir>/agriculture): kind register (the field register / 'quaderno di campagna': treatments with "
        "product, dose, target, PHI, and fertilisation, irrigation, harvest, sowing... rows), seeds, hives (varroa "
        "infestation computed from the count), ledger (costs and revenues). action add appends one row (rows are "
        "never edited: a correction is a new row); list reads; export writes a new .xlsx (.csv without openpyxl) in "
        "the chat's outputs folder; season_report totals costs, revenue, harvest, yield and copper per crop / parcel; "
        "copper_budget sums the metallic copper per ha of this and the previous 6 years against the organic limit of "
        "28 kg/ha."
    )
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    operation_key = "action"
    operations = schemas.RECORDS_OPERATIONS
    input_schema = schemas.RECORDS_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "add":
            return msg("Add a row to the farm register ({kind})", kind=str(arguments.get("kind") or "register"))
        return msg("Read or export the farm registers")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, data_folder, records, treatments

        action = str(arguments.get("action") or "")
        kind = str(arguments.get("kind") or "register")
        services: SettingsView = context.services
        folder = data_folder(services.settings)
        try:
            if action == "add":
                row = await asyncio.to_thread(records.add, folder, kind, dict(arguments.get("entry") or {}))
                return _result("agri records add", {"kind": kind, "row": row}, context,
                               ["appended to CarlEgid's register (corrections are new rows that say so)"])
            if action == "list":
                data = records.rows(folder, kind, arguments.get("filters"), str(arguments.get("start") or ""),
                                    str(arguments.get("end") or ""))
                return _result("agri records list", {"kind": kind, "rows": data[-200:], "count": len(data)}, context)
            if action == "export":
                data = records.rows(folder, kind, arguments.get("filters"), str(arguments.get("start") or ""),
                                    str(arguments.get("end") or ""))
                stem = _free_name(context.workspace / "outputs", f"{kind}_{date.today()}", ".xlsx").with_suffix("")
                title = {"register": "Quaderno di campagna / field register"}.get(kind, kind)
                target = await asyncio.to_thread(records.export, data, kind, stem, title)
                return _result("agri records export", {"kind": kind, "rows": len(data)}, context, files=[target])
            if action == "season_report":
                start = str(arguments.get("start") or f"{date.today().year}-01-01")
                end = str(arguments.get("end") or date.today().isoformat())
                report = records.season_report(folder, start, end, arguments.get("areas_ha"))
                return _result("agri season report", report, context,
                               ["totals from the register and the ledger; yields per ha need the parcel areas"])
            if action == "copper_budget":
                rows = records.rows(folder, "register", {"parcel": arguments.get("parcel")} if arguments.get("parcel")
                                    else None)
                area = float(arguments.get("area_ha") or 0)
                if area <= 0:
                    return ToolResult.failure("area_ha of the parcel is needed")
                return _result("agri copper budget", treatments.copper_budget(rows, area), context)
        except (AgricultureError, OSError, ValueError) as exc:
            return ToolResult.failure(f"register: {exc}")
        return ToolResult.failure(f"action: one of {', '.join(self.ACTIONS)}")
