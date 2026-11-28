"""The BioSbmlTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.framework import dependencies
from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, _agent, _free, _stem, deliver
from engine.core.service_views import SettingsView


class BioSbmlTool(_PathTool):
    name = "bio_sbml"
    read_only = False                       # 'write' creates a model file (outputs folder)
    description = specs.SBML_DESCRIPTION
    input_schema = specs.SBML_SCHEMA
    operation_key = "action"
    operations = specs.SBML_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import sbml

        action = str(arguments.get("action") or "read")
        try:
            if action == "write":
                target = _free(context.workspace / "outputs", _stem(arguments.get("model_id") or "model", "model"),
                               ".sbml")
                sbml.write_mass_action(target, str(arguments.get("model_id") or "model"),
                                       dict(arguments.get("species") or {}), dict(arguments.get("parameters") or {}),
                                       list(arguments.get("reactions") or []), float(arguments.get("volume") or 1))
                model = sbml.read_sbml(target)
                report = sbml.describe(model)
                report.lines.insert(0, f"Written: {target} (SBML Level 3 Version 2, mass-action kinetics)")
                result = deliver(report, context, target.stem, "CarlEgid's SBML writer (engine/biology/sbml.py)")
                result.files = [target] + result.files
                return result
            path = self._existing(arguments, context)
            model = sbml.read_sbml(path)
            if action == "simulate":
                if not arguments.get("t_end"):
                    return ToolResult.failure("give t_end (the simulated time)")
                report = await asyncio.to_thread(sbml.simulate, model, float(arguments["t_end"]), arguments.get("dt"),
                                                 overrides=arguments.get("initial") or {})
            else:
                report = sbml.describe(model)
        except (BiologyError, TypeError, ValueError, OSError) as exc:
            text = str(exc)
            if "libRoadRunner" in text:
                services: SettingsView = context.services
                problem = dependencies.require(_agent(), ["libroadrunner"], services.settings)
                text += ("\n" + problem) if problem else ""
            return ToolResult.failure(text)
        return deliver(report, context, path.stem, "CarlEgid's SBML reader / simulator (engine/biology/sbml.py)")
