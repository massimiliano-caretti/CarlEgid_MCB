"""The BioAntibiogramTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError, biology_settings
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _numbers, deliver
from engine.core.service_views import SettingsView


class BioAntibiogramTool(_BioTool):
    name = "bio_antibiogram"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("breakpoints_file",)
    paths_from_process_cwd = True
    description = specs.ANTIBIOGRAM_DESCRIPTION
    input_schema = specs.ANTIBIOGRAM_SCHEMA
    operation_key = "mode"
    operations = specs.ANTIBIOGRAM_SPECS
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import antibiogram

        try:
            if arguments.get("mode") == "mic_series":
                report = antibiogram.mic_from_series(_numbers(arguments.get("concentrations")),
                                                     list(arguments.get("growth") or []))
            else:
                table = [{str(k).lower(): ("" if v is None else str(v)) for k, v in row.items()}
                         for row in (arguments.get("breakpoints") or []) if isinstance(row, dict)]
                if not table:
                    services: SettingsView = context.services
                    raw = str(arguments.get("breakpoints_file") or
                              biology_settings(services.settings).breakpoints_file or "").strip()
                    if not raw:
                        return ToolResult.failure(
                            "No breakpoints: CarlEgid does not ship breakpoint tables. Ask the user for the EUCAST "
                            "breakpoint table of the version in force (free at https://www.eucast.org/"
                            "clinical_breakpoints) as a CSV with organism, antibiotic, mic_s, mic_r, zone_s, zone_r, "
                            "version (biology.breakpoints_file), or give the breakpoints in the call.")
                    table = antibiogram.read_breakpoints(resolve_target(raw, self.path_base(context)))
                report = antibiogram.interpret(str(arguments.get("organism") or ""),
                                               list(arguments.get("results") or []), table)
        except (BiologyError, TypeError, ValueError, OSError) as exc:
            return self.failure(exc)
        return deliver(report, context, "antibiogram", "CarlEgid's breakpoint reading (engine/biology/antibiogram.py)")
