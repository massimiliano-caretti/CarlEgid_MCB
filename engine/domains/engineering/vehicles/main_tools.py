"""
The vehicles agent's main-loop tool (vehicles.md `main_tools`, I217 M2 g): vehicle_dtc, and the base class and
helpers every vehicles tool shares (engine/domains/engineering/vehicles/tools.py imports them from here). Kept apart
so that creating the main-loop tool at startup imports this module only, not the adapter, garage and log tools; the
trouble-code tables are imported when codes are explained.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.engineering.vehicles.agent import AGENT
    return AGENT


def vehicles_settings(settings):
    from engine.core.settings import VehiclesSettings

    return getattr(settings, "vehicles", None) or VehiclesSettings()


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    return unique_output(context.workspace / "outputs", stem, suffix)


def _manufacturer_tables(context: ToolContext) -> dict:
    from engine.domains.engineering.vehicles import dtc

    services: SettingsView = context.services
    return dtc.load_manufacturer_tables(vehicles_settings(services.settings).manufacturer_code_files)


SAFETY_NOTE = ("brakes, steering, suspension or airbags are involved: say plainly that the car must be checked by a "
               "mechanic before driving it")
RESULT_NOTE = ("Report these values as computed (never add codes, descriptions or numbers of your own); name the "
               "source of each description.")


class _VehicleTool(DomainTool):
    group = "vehicles"
    owner_only = True

    def _errors(self) -> tuple[type[Exception], ...]:
        from engine.domains.engineering.vehicles import VehicleError
        return (VehicleError, ValueError, KeyError, TypeError, OSError)


# --------------------------------------------------------------------------- #
# vehicle_dtc
# --------------------------------------------------------------------------- #

class VehicleDtcTool(_VehicleTool):
    name = "vehicle_dtc"
    read_only = True
    description = ("Explains OBD trouble codes (P0420, U0100...): system, generic or manufacturer, area, the SAE "
                   "J2012 description from CarlEgid's offline table; manufacturer-specific codes only from a table "
                   "the user declared in the settings. Offline; reading codes from a car: vehicle_obd.")
    input_schema = {"type": "object", "properties": {
        "codes": {"type": "array", "items": {"type": "string"}, "description": "Trouble codes, e.g. ['P0420']"},
        "text": {"type": "string", "description": "Text containing the codes (alternative to codes)"},
        "make": {"type": "string", "description": "Car make, for the manufacturer tables"}}}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.vehicles import dtc

        codes = [str(c) for c in arguments.get("codes") or []] or dtc.codes_in(str(arguments.get("text") or ""))
        if not codes:
            return ToolResult.failure("no trouble code given (e.g. P0420)")
        try:
            rows = dtc.describe_many(codes, _manufacturer_tables(context), str(arguments.get("make") or ""))
        except self._errors() as exc:
            return ToolResult.failure(f"vehicle_dtc: {exc}")
        text = "Trouble codes decoded by CarlEgid:\n" + to_json(rows)
        if any(row.get("safety") for row in rows):
            text += "\nSAFETY: " + SAFETY_NOTE
        return finish(context, f"{text}\n{RESULT_NOTE}")
