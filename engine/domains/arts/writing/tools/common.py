"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.storage import output_names
from engine.core.service_views import SettingsView


MAX_INLINE_CHARS = 2_000_000
MAX_RESULT_CHARS = 24_000


def writing_settings(context: ToolContext):
    from engine.core.settings import WritingSettings

    services: SettingsView = context.services
    return getattr(services.settings, "writing", None) or WritingSettings()


def _agent():
    from engine.domains.arts.writing.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _path(arguments: dict, context: ToolContext, key: str = "path") -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str(arguments.get(key) or "").strip()
    return resolve_code_path(raw, context) if raw else None


def _manuscript(arguments: dict, context: ToolContext):
    from engine.domains.arts.writing.manuscripts import manuscript_from

    text = str(arguments.get("text") or "")
    if len(text) > MAX_INLINE_CHARS:
        raise ValueError("text too long: save it to a file and give its path")
    return manuscript_from(text, _path(arguments, context))


def _json(data) -> str:
    return to_json(data, default=None, limit=MAX_RESULT_CHARS)


def _outputs(context: ToolContext, stem: str, suffix: str) -> Path:
    return output_names.unique_output(context.workspace / "outputs", stem, suffix, fallback="subtitles", safe_suffix=True)


class _ReadTool(DomainTool):
    group = "files"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
        from engine.domains.arts.writing.manuscripts import ManuscriptError

        try:
            return await asyncio.to_thread(self.compute, arguments, context)
        except (ManuscriptError, FormatUnavailable, UnsafeDocument, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError
