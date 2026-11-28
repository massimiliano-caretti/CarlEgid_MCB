"""The BioIdentifyTool tool."""

from __future__ import annotations


from engine.domains.framework import dependencies
from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, _agent, _helper_result
from engine.core.service_views import SettingsView


class BioIdentifyTool(_PathTool):
    name = "bio_identify_species"
    description = specs.IDENTIFY_DESCRIPTION
    input_schema = specs.IDENTIFY_SCHEMA
    operation_key = "kind"
    operations = specs.IDENTIFY_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            path = self._existing(arguments, context)
        except BiologyError as exc:
            return self.failure(exc)
        birdsong = arguments.get("kind") == "birdsong"
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), ["birdnetlib"] if birdsong else ["bioclip"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        args = {k: v for k, v in arguments.items() if k not in ("path", "kind")}
        result = await _helper_result(self, context, "birdsong" if birdsong else "identify_photo", path, args,
                                      "Bird-song detections" if birdsong else "Photo identification")
        if result.ok:
            result.output += ("\nThese are model HYPOTHESES with their scores: give the alternatives and say what "
                              "would confirm the identification (an expert, a key, more recordings / photos).")
        return result
