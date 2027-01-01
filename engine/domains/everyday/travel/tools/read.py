"""The TravelReadTool tool."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.travel.tool_schemas import (
    READ_ANNOTATIONS, READ_DESCRIPTION, READ_SCHEMA)

from engine.domains.everyday.travel.tools.common import _TravelTool, _checked_file, read_ticket, travel_settings
from engine.core.service_views import SettingsView


class TravelReadTool(_TravelTool):
    name = "travel_read"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = READ_DESCRIPTION
    input_schema = READ_SCHEMA
    annotations = READ_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return msg("Travel: read {path}", path=str(arguments.get("path") or ""))

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        import asyncio

        targets = self.target_paths(a, context)
        if not targets:
            raise ValueError("give the path of the ticket / booking file")
        services: SettingsView = context.services
        path = _checked_file(targets[0], context, travel_settings(services.settings).max_file_mb)
        try:
            text, segments = await asyncio.to_thread(read_ticket, path)
        except (ValueError, FileNotFoundError):
            raise
        except Exception as exc:                              # a damaged PDF / zip / picture: said, never a crash
            return ToolResult.failure(f"{path.name} could not be read: {type(exc).__name__}: {str(exc)[:300]}")
        if segments:
            text += f"\n\n{len(segments)} segment(s) can be added to a trip: travel_trip import with this path."
        return finish(context, f"{path.name}\n{text}")
