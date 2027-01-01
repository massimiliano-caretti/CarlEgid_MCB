"""create_daw_project: a DAW project from a JSON description."""

from __future__ import annotations

import asyncio

from engine.core.i18n import msg
from engine.storage.output_names import free_stem   # free_stem: <stem>, or <stem>_2..., never overwriting
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.media.musician_files_schemas import (DAW_DESCRIPTION, DAW_OPERATIONS, DAW_SCHEMA)

from engine.tools.media.musician_files.common import WRITES_NEW_FILES, _stem
from engine.core.service_views import SettingsView


# ---------------------------------------------------------------------------
# create_daw_project
# ---------------------------------------------------------------------------

class CreateDawProjectTool(Tool):
    name = "create_daw_project"
    group = "documents"
    description = DAW_DESCRIPTION
    input_schema = DAW_SCHEMA
    operations, operation_key = DAW_OPERATIONS, "format"     # each format's full project shape, on demand
    annotations = WRITES_NEW_FILES

    def permission_summary(self, arguments: dict) -> str:
        project = arguments.get("project") if isinstance(arguments.get("project"), dict) else {}
        what = arguments.get("filename") or project.get("title") or "project"
        return f"create_daw_project: {what} ({arguments.get('format') or '?'})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.musician_files.daw import DawError, describe_project, read_project
        from engine.formats.musician_files.daw.build import WRITABLE, normalize, validate, write_project

        fmt = str(arguments.get("format") or "").strip().lower()
        raw = arguments.get("project")
        if isinstance(raw, str):
            import json
            try:
                raw = json.loads(raw)
            except ValueError:
                return ToolResult.failure("project must be a JSON object (title, tempo, tracks...)")
        try:
            spec = normalize(raw, fmt)
            text = write_project(spec, fmt)
        except DawError as exc:
            return ToolResult.failure(f"project not written: {exc}")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        suffix = WRITABLE[fmt]
        stem = free_stem(outputs, _stem(str(arguments.get("filename") or spec["title"] or "project"), "project"), [suffix])
        target = outputs / f"{stem}{suffix}"
        await context.status(msg("Writing the project {name}", name=target.name))
        target.write_text(text, encoding="utf-8")
        try:
            problems = await asyncio.to_thread(validate, target, spec, fmt)
            description = describe_project(await asyncio.to_thread(read_project, target), target.name)
        except (DawError, OSError) as exc:
            problems, description = [f"the written file could not be read back: {exc}"], ""
        lines = [f"Project written: {target}",
                 ("Read back and checked: tracks, tempo, notes, clips and markers match the description." if not problems
                  else "Read back with differences: " + "; ".join(problems))]
        if fmt == "lmms" and spec["markers"]:
            lines.append("LMMS projects have no markers: the markers were left out.")
        if description:
            lines.append(description)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          ok=not problems, files=[target])
