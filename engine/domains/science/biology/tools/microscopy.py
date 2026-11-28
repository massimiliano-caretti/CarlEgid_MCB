"""The BioMicroscopyTool tool."""

from __future__ import annotations


from engine.domains.framework import dependencies
from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, _agent, _helper_result
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Images, recordings, photos (agent's Python, sandboxed, offline)
# --------------------------------------------------------------------------- #

HELPER_DEPENDENCIES = {"count_cells": ["skimage"], "count_colonies": ["skimage"], "info": ["tifffile"]}


class BioMicroscopyTool(_PathTool):
    name = "bio_microscopy"
    description = specs.MICROSCOPY_DESCRIPTION
    input_schema = specs.MICROSCOPY_SCHEMA
    operation_key = "action"
    operations = specs.MICROSCOPY_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "info")
        try:
            path = self._existing(arguments, context)
        except BiologyError as exc:
            return self.failure(exc)
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), HELPER_DEPENDENCIES.get(action, ["skimage"]), services.settings)
        if problem:
            return ToolResult.failure(problem)
        args = {k: str(v).lower() if k == "method" else v for k, v in arguments.items() if k not in ("path", "action")}
        operation = {"info": "image_info"}.get(action, action)
        labels = {"info": "Image", "count_cells": "Cell count", "count_colonies": "Colony count"}
        return await _helper_result(self, context, operation, path, args, labels.get(action, "Analysis"))
