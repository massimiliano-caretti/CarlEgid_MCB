"""The BioEphysTool tool."""

from __future__ import annotations


from engine.domains.framework import dependencies
from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, _agent, _helper_result
from engine.core.service_views import SettingsView


class BioEphysTool(_PathTool):
    name = "bio_ephys"
    description = specs.EPHYS_DESCRIPTION
    input_schema = specs.EPHYS_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            path = self._existing(arguments, context)
        except BiologyError as exc:
            return self.failure(exc)
        key = {".abf": "pyabf", ".nwb": "pynwb"}.get(path.suffix.lower())
        if key is None:
            return ToolResult.failure("bio_ephys reads .abf and .nwb files")
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), [key], services.settings)
        if problem:
            return ToolResult.failure(problem)
        return await _helper_result(self, context, "ephys", path, {}, "Recording")
