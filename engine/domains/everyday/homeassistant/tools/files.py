"""The HAFilesTool tool."""

from __future__ import annotations


from engine.domains.everyday.homeassistant import files
from engine.domains.everyday.homeassistant.access import OWNER_ONLY
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.everyday.homeassistant.tools.common import GROUP, MAX_OUTPUT


class HAFilesTool(DomainTool):
    name = "ha_files"
    group = GROUP
    read_only = True
    owner_only = False
    path_scope = PATH_SCOPE_READ
    description = ("Read a local Home Assistant file on this computer and summarise what it holds: configuration / "
                   "automations / scripts / scenes YAML, blueprints, ESPHome YAML, Lovelace YAML/JSON, .storage JSON "
                   "(values of secret-looking keys masked), backup .tar (metadata and members listed, never "
                   "extracted), history / statistics CSV. secrets.yaml and auth files are not read. No connection to "
                   "Home Assistant; changes nothing. To validate an ESPHome YAML: ha_esphome_check.")
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "The file (up to "
                                                                                              "20 MB)"}},
                    "required": ["path"]}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if context.restricted:
            return ToolResult.failure(OWNER_ONLY)
        path = self.target_paths(arguments, context)[0]
        try:
            return ToolResult(truncate(files.inspect(path), MAX_OUTPUT))
        except (files.FileProblem, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
