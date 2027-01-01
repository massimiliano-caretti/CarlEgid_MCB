"""The SocialModulesTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import OFFLINE_READ, _SocialTool, _json
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Core
# --------------------------------------------------------------------------- #

class SocialModulesTool(_SocialTool):
    name = "social_modules"
    read_only = True
    description = ("The modules of the social-science agent: the programs each one mirrors and how (transparent = "
                   "run headless; partial = same analysis with free equivalents + their files), on / off, and what "
                   "is installed on this computer (with the install command of what is missing). Checked locally; "
                   "changes nothing.")
    input_schema = {"type": "object", "properties": {"module": {
        "type": "string", "enum": ["iramuteq", "spad", "spss", "statistics", "qualitative", "elan", "networks"],
        "description": "Only this module (unset: all)"}}, "required": []}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.domains.framework import dependencies
        from engine.domains.humanities.social_science.modules import all_modules, module_enabled

        wanted = str(arguments.get("module") or "").strip().lower()
        rows = []
        services: SettingsView = context.services
        for module in all_modules():
            if wanted and module.key != wanted:
                continue
            statuses = await asyncio.to_thread(dependencies.check, module.dependencies, services.settings)
            rows.append({"key": module.key, "label": module.label, "enabled": module_enabled(module.key,
                                                                                             services.settings),
                         "summary": module.summary, "programs": module.programs,
                         "tools": [factory.name for factory in module.tools],
                         "file_formats": list(module.file_formats),
                         "installed": [s.dependency.label for s in statuses if s.installed],
                         "missing": [dependencies.missing_message(s.dependency) for s in statuses if not s.installed]})
        if wanted and not rows:
            return ToolResult.failure(f"unknown module {wanted!r}")
        return ToolResult(_json({"os": dependencies.current_os(), "modules": rows}))
