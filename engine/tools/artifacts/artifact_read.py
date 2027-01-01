"""The artifact_read tool."""

from __future__ import annotations

import asyncio

from engine.assistant.artifacts import outline
from engine.assistant.artifacts.service import MAX_READ_CHARS, MAX_SOURCE_CHARS
from engine.assistant.artifacts.store import ArtifactError
from engine.tools.artifacts import schemas as s
from engine.tools.artifacts.common import GROUP, service_of, summary, target_id, viewer_of
from engine.tools.framework.base import Tool, ToolContext, ToolResult

MAX_LISTED_FILES = 60
MAX_LISTED_VERSIONS = 10


class ArtifactReadTool(Tool):
    name = "artifact_read"
    group = GROUP
    read_only = True
    keyword_only = True
    description = ("Reads one of the user's ARTIFACTS: record, versions, files, a file's text (if large, its "
                   "outline: part reads a section). Read it before publishing a new version.")
    input_schema = s.READ_SCHEMA
    annotations = s.READ_ONLY_LOCAL

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        service, viewer = service_of(context), viewer_of(context)
        artifact_id = await asyncio.to_thread(target_id, service, viewer, str(arguments.get("artifact_id") or ""),
                                              context, True)
        try:
            found = await asyncio.to_thread(service.read, artifact_id, viewer,
                                            arguments.get("path") or None, arguments.get("version"), MAX_SOURCE_CHARS)
        except ArtifactError as error:
            return ToolResult.failure(str(error.message))
        record = found["artifact"]
        lines = [f"Artifact {summary(record)}"]
        if record.get("description"):
            lines.append(f"Description: {record['description']}")
        lines.append("Versions: " + "; ".join(
            f"{v['version']} {v['created_at']} by {v['author']}" + (f" ({v['label']})" if v["label"] else "")
            for v in record.get("versions", [])[:MAX_LISTED_VERSIONS]))
        lines.append(f"Files of version {found['version']} (entry {found['entry']}): " + ", ".join(
            f"{entry['path']} ({entry['size']} B)" for entry in found["files"][:MAX_LISTED_FILES]))
        part = str(arguments.get("part") or "").strip()
        if "content" in found and (part or len(found["content"]) > MAX_READ_CHARS):
            try:                                         # a part, or a large file's outline and its beginning
                lines += outline.reading(found["path"], found["content"], part)
            except ValueError as error:
                return ToolResult.failure(str(error))
        elif "content" in found:
            lines += [f"--- {found['path']} ---", found["content"]]
        else:
            lines.append(f"{found['path']} is a binary file: not shown")
        return ToolResult("\n".join(lines))
