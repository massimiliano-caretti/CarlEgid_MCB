"""The WritingConvertTool tool."""

from __future__ import annotations

import asyncio
import re

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _outputs, _path, _require
from engine.core.service_views import SettingsView


class WritingConvertTool(DomainTool):
    name = "writing_convert"
    group = "files"
    path_scope = "file_read"
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.CONVERT_DESCRIPTION
    input_schema = schemas.CONVERT

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.programs import ConversionFailed, has_program
        from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
        from engine.domains.arts.writing.convert import ConversionUnavailable, choose_program, convert, find_pandoc

        path = _path(arguments, context)
        if path is None or not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        target = str(arguments.get("to") or "").strip().lower().lstrip(".")
        if not re.fullmatch(r"[a-z0-9]{1,8}", target):
            return ToolResult.failure("to must be a file extension, e.g. docx, epub, pdf, mobi")
        services: SettingsView = context.services
        settings = services.settings
        available = {"pandoc": bool(find_pandoc(settings)), "libreoffice": has_program("libreoffice"),
                     "calibre": has_program("calibre")}
        via = str(arguments.get("via") or "auto").strip().lower()
        if via not in ("auto", *available):
            return ToolResult.failure(f"via must be auto, {', '.join(available)}")
        try:
            program = choose_program(path, target, available) if via == "auto" else via
        except ConversionUnavailable as exc:
            keys = [key for key in ("pandoc", "libreoffice", "calibre") if key in str(exc)]
            problem = _require(context, keys) if keys else ""
            return ToolResult.failure(f"{exc}\n{problem}".strip())
        if not available.get(program):
            return ToolResult.failure(_require(context, [program]) or f"{program} is not available")
        output = _outputs(context, path.stem, f".{target}")
        await context.status(f"{program}: {path.name} -> {output.name}")
        try:
            await asyncio.to_thread(convert, path, output, program, settings)
        except (ConversionUnavailable, ConversionFailed, FormatUnavailable, UnsafeDocument, ValueError, OSError) as exc:
            output.unlink(missing_ok=True)              # a new name: what a failed conversion left is only debris
            return ToolResult.failure(f"conversion failed ({program}): {exc}")
        if not output.is_file():
            return ToolResult.failure(f"conversion failed ({program}): no {output.suffix} file was written")
        return ToolResult(f"Written {output} ({output.stat().st_size:,} bytes) with {program}.", files=[output])
