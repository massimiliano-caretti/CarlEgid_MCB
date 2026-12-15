"""The WritingTranscriptTool tool."""

from __future__ import annotations

import json

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _outputs, _path


class WritingTranscriptTool(DomainTool):
    name = "writing_transcript"
    group = "files"
    path_scope = "file_read"
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.TRANSCRIPT_DESCRIPTION
    input_schema = schemas.TRANSCRIPT

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.transcripts import edit_transcript, parse_transcript, render

        path = _path(arguments, context)
        if path is None or not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if path.stat().st_size > 20 * 1024 * 1024:
            return ToolResult.failure("transcript too large (over 20 MB)")
        try:
            turns = parse_transcript(path.read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        if not turns:
            return ToolResult.failure("no speech turns found in the file")
        rename = arguments.get("rename") if isinstance(arguments.get("rename"), dict) else {}
        edited, report = edit_transcript(turns, rename, bool(arguments.get("merge", True)),
                                         bool(arguments.get("clean", False)))
        interviewer = str(arguments.get("interviewer") or "")
        interviewer = rename.get(interviewer, interviewer)
        text = render(edited, str(arguments.get("style") or "qa"), interviewer, str(arguments.get("title") or ""),
                      bool(arguments.get("timestamps", True)))
        target = _outputs(context, f"{path.stem}_edited", ".md")
        try:
            target.write_text(text, encoding="utf-8")
        except OSError as exc:
            return ToolResult.failure(f"could not write {target.name}: {exc.strerror or exc}")
        return ToolResult(f"Written {target}\nChanges: {json.dumps(report.to_dict(), ensure_ascii=False)}\n"
                          "Quotes are the speakers' own words (only the edits listed above were made).\n\n"
                          + truncate(text, 6000), files=[target])
