"""The AgriGardenTool tool."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _free_name, _result


class AgriGardenTool(DomainTool):
    name = "agri_garden"
    group = "documents"
    read_only = False
    description = (
        "Creates garden files in the chat's outputs folder, under new file names at each call: layout draws beds and "
        "their crop rows to scale as SVG plus DXF (metres, one layer per crop; plant positions computed from the row "
        "and plant spacings) and returns the plant count per bed; calendar writes an .ics (RFC 5545) of all-day "
        "events (sowing, transplanting, harvest...). Rotation, companions and germination are agri_compute "
        "operations."
    )
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    operation_key = "action"
    operations = schemas.GARDEN_OPERATIONS
    input_schema = schemas.GARDEN_SCHEMA

    def permission_summary(self, arguments: dict) -> str:
        return msg("Create garden files in the chat's outputs folder")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, garden

        outputs = context.workspace / "outputs"
        title = str(arguments.get("title") or "garden")
        try:
            if arguments.get("action") == "layout":
                plan = garden.layout(list(arguments.get("beds") or []), float(arguments.get("scale_px_per_m") or 100))
                svg = garden.write_svg(plan, _free_name(outputs, title + "_layout", ".svg"), title)
                dxf = garden.write_dxf(plan, _free_name(outputs, title + "_layout", ".dxf"))
                return _result("agri garden layout", {"beds": plan["summary"]}, context,
                               ["plant positions computed from the spacings (centred in the bed); DXF in metres"],
                               files=[svg, dxf])
            if arguments.get("action") == "calendar":
                events = list(arguments.get("events") or [])
                if not events:
                    return ToolResult.failure("events: [{date, title, description?}]")
                target = garden.ics(events, _free_name(outputs, title + "_calendar", ".ics"), title)
                return _result("agri garden calendar", {"events": len(events)}, context,
                               ["iCalendar (RFC 5545) all-day events: import it in any calendar"], files=[target])
        except (AgricultureError, OSError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"not created: {exc}")
        return ToolResult.failure("action: layout or calendar")
