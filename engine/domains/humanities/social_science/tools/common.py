"""Helpers shared by the tools."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.core.service_views import SettingsView


MAX_RESULT_CHARS = 24_000
MAX_INLINE_CHARS = 2_000_000


def _agent():
    from engine.domains.humanities.social_science.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _path(arguments: dict, context: ToolContext, key: str = "path") -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    raw = str(arguments.get(key) or "").strip()
    return resolve_code_path(raw, context) if raw else None


def _existing(arguments: dict, context: ToolContext, key: str = "path") -> Path:
    path = _path(arguments, context, key)
    if path is None:
        raise ValueError(f"give {key}")
    if not path.exists():
        raise ValueError(f"{path} does not exist")
    return path


def _json(data) -> str:
    return to_json(data, limit=MAX_RESULT_CHARS)


def _outputs(context: ToolContext, stem: str, suffix: str) -> Path:
    from engine.tools.media.subtitles import unique_output

    return unique_output(context.workspace / "outputs", stem, suffix)


def _names(value) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(item).strip() for item in value or [] if str(item).strip()]


def _corpus_source(arguments: dict, context: ToolContext) -> tuple[str, str]:
    """(corpus text, its name) from `path` or inline `text`."""
    text = str(arguments.get("text") or "")
    if text.strip():
        if len(text) > MAX_INLINE_CHARS:
            raise ValueError("text too long: save it to a file and give its path")
        return text, "corpus"
    path = _existing(arguments, context)
    return _read_text(path), path.stem


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")                        # decodes every byte: the last resort never fails


def module_refusal(tool_name: str, context: ToolContext) -> str:
    """"" when the tool's module is on (core tools belong to no module), else why it refuses."""
    from engine.domains.humanities.social_science.modules import module_enabled, module_of_tool

    found = module_of_tool(tool_name)
    services: SettingsView = context.services
    if found is None or module_enabled(found.key, services.settings):
        return ""
    return (f"The {found.label} module of the social-science agent is turned off (socialscience.modules_disabled); "
            "the owner can turn it on in settings.")


class _SocialTool(DomainTool):
    group = "files"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    module = "core"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
        from engine.domains.humanities.social_science.data import DataError
        from engine.domains.humanities.social_science.rengine import REngineError
        from engine.domains.humanities.social_science.spss import SyntaxRequestError

        refusal = module_refusal(self.name, context)
        if refusal:
            return ToolResult.failure(refusal)
        try:
            return await self.execute(arguments, context)
        except (DataError, REngineError, SyntaxRequestError, FormatUnavailable, UnsafeDocument, ValueError, KeyError,
                OSError) as exc:
            return ToolResult.failure(str(exc) or type(exc).__name__)

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# IRaMuTeQ module
# --------------------------------------------------------------------------- #

CORPUS_SOURCE = {
    "path": {"type": "string", "description": "IRaMuTeQ corpus (.txt with **** lines)"},
    "text": {"type": "string", "description": "The corpus itself, instead of a path (up to 2,000,000 characters)"},
}

# Programs (R, PSPP, the table reader) run in CarlEgid's sandbox with the network off (runner.py)
OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
OFFLINE_WRITE = ToolAnnotations(destructive_hint=False, open_world_hint=False)   # new files in outputs only
TABLE_PATH = {"type": "string", "description": "Data table: .csv/.tsv/.tab/.txt, .sav/.zsav/.por, .dta, .sas7bdat, "
                                               ".xpt, .rds, .xlsx/.xlsm/.xls, .ods"}


def flat_schema(operations: dict, shared: dict | None = None, required: tuple[str, ...] = ("action",)) -> dict:
    """A flat action tool's input schema: the action enum, every operation's properties (all optional; each
    operation's spec names what it requires), `shared` overriding a property several operations describe."""
    properties: dict = {}
    for spec in operations.values():
        properties.update(spec.args.get("properties") or {})
    properties.update(shared or {})
    action = {"type": "string", "enum": list(operations), "description": "What to do (see the description)"}
    return {"type": "object", "properties": {"action": action, **properties}, "required": list(required)}


def name_list(description: str) -> dict:
    """A list of names; the tools also accept one comma-separated string (_names)."""
    return {"type": ["array", "string"], "items": {"type": "string"},
            "description": f"{description} (a list, or one comma-separated string)"}
