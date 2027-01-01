"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
MAX_SOURCES = 200

# Schema pieces shared by the tools (engine.domains.arts.graphics.colour.parse reads every colour)
COLOUR_TEXT = "a colour: #RGB / #RRGGBB, a CSS colour name or rgb() / hsl() text"
COLOUR = {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "number"}, "minItems": 3}],
          "description": f"{COLOUR_TEXT}, or [r, g, b] 0-255"}
OUTPUTS_NOTE = "Writes new files in the chat's outputs folder (never over an existing file; sources unchanged)."


def operation_args(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = (), **overrides) -> dict:
    """
    The argument schema of one action of a flat tool (operations.py): the named first-level properties, each one
    in `overrides` replaced by that operation's own, more precise schema.
    """
    chosen = {name: properties[name] for name in names}
    chosen.update(overrides)
    schema: dict = {"type": "object", "properties": chosen}
    if required:
        schema["required"] = list(required)
    return schema


def _agent():
    from engine.domains.arts.graphics.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _program(context: ToolContext, *keys: str) -> tuple[str, str, str]:
    """(program path, dependency key used, "" ) for the first installed of keys on this OS, or ("", "", problem)."""
    from engine.domains.framework import dependencies

    agent = _agent()
    by_key = {dep.key: dep for dep in agent.dependencies}
    wanted = [by_key[key] for key in keys if dependencies.applies(by_key[key])]
    services: SettingsView = context.services
    for status in dependencies.check(wanted, services.settings):
        if status.installed and status.found:
            return status.found, status.dependency.key, ""
    return "", "", "\n".join(dependencies.missing_message(dep) for dep in wanted) or "not available on this OS"


def _path(arguments: dict, context: ToolContext, key: str = "path") -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str(arguments.get(key) or "").strip()
    return resolve_code_path(raw, context) if raw else None


def _paths(arguments: dict, context: ToolContext, key: str = "paths") -> list[Path]:
    from engine.coding.workspace.paths import resolve_code_path

    raw = arguments.get(key)
    if isinstance(raw, str):
        raw = [raw]
    return [resolve_code_path(str(item), context) for item in (raw or [])[:MAX_SOURCES] if str(item).strip()]


def _json(data) -> str:
    return to_json(data, default=None, limit=MAX_RESULT_CHARS)


def _outputs(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    return unique_output(context.workspace / "outputs", stem, suffix)


def _out_folder(context: ToolContext, stem: str) -> Path:
    """A new folder in the outputs (stem, stem_2, ...)."""
    from engine.storage.output_names import clean_stem, free_folder

    return free_folder(context.workspace / "outputs", clean_stem(stem, "graphics"), create=False)


def _errors():
    from engine.domains.arts.graphics import DesignError
    from engine.formats.graphics import GraphicsError
    from engine.formats.common.safety import FormatUnavailable, UnsafeDocument

    return DesignError, GraphicsError, FormatUnavailable, UnsafeDocument, ValueError, OSError


async def _load(path: Path | None, context: ToolContext, width: int | None = None):
    from engine.domains.arts.graphics import DesignError
    from engine.domains.arts.graphics.images import load

    if path is None:
        raise DesignError("path: the picture to use")
    services: SettingsView = context.services
    return await load(path, width=width, settings=getattr(services.settings, "graphics", None))


class _DesignTool(DomainTool):
    """Shared error handling: a design error becomes the tool's failure text."""
    group = "files"
    path_scope = "file_read"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            return await self.compute(arguments, context)
        except _errors() as exc:
            return ToolResult.failure(str(exc))

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


def _writing_tools():
    """Copywriting reuses the writing agent's measured tools (headline variants, readability)."""
    from engine.domains.arts.writing.tools import WritingHeadlinesTool, WritingReadabilityTool

    return WritingHeadlinesTool, WritingReadabilityTool
