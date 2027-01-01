"""
The translation agent's main-loop tool (translation.md `main_tools`, I217 M2 g): translation_file, and the base
class and helpers every translation tool shares (engine/domains/humanities/translation/tools.py imports them from
here). Kept apart so that creating the main-loop tool at startup imports this module only; the file formats and
the QA load when a file is read.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.domains.framework.domain_tool import DomainTool, to_json
from engine.domains.humanities.translation.tool_schemas import FILE_SCHEMA, OFFLINE_READ
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import SettingsView

MAX_RESULT_CHARS = 24_000
DRAFT_NOTICE = ("DRAFT: these translations were not reviewed by the user (machine / model translation): they are "
                "marked as drafts to review and must be presented as drafts, never as final.")


def translation_settings(context: ToolContext):
    from engine.core.settings import TranslationSettings

    services: SettingsView = context.services
    return getattr(services.settings, "translation", None) or TranslationSettings()


def data_folder(context: ToolContext) -> Path:
    configured = translation_settings(context).data_dir
    services: SettingsView = context.services
    return Path(configured).expanduser() if configured else services.settings.paths.data_dir / "translation"


def _agent():
    from engine.domains.humanities.translation.agent import AGENT

    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _json(data) -> str:
    return to_json(data, default=None, limit=MAX_RESULT_CHARS)


def _path(raw, context: ToolContext) -> Path | None:
    from engine.coding.workspace.paths import resolve_code_path

    text = str(raw or "").strip()
    return resolve_code_path(text, context) if text else None


def _catalogues_folder() -> Path:
    from engine.core.settings import PROJECT_ROOT

    return PROJECT_ROOT / "interface" / "i18n"


def load(arguments: dict, context: ToolContext, key: str = "path"):
    """The Catalogue named by arguments[key] (a file, or carlegid:<lang>), with its target file merged."""
    from engine.domains.humanities.translation import formats, qa

    raw = str(arguments.get(key) or "").strip()
    if raw.lower().startswith("carlegid:"):
        language = raw.split(":", 1)[1].strip().lower()
        if not language.isalpha():
            raise ValueError("carlegid:<lang> needs a language code, e.g. carlegid:it")
        return qa.carlegid_catalogue(_catalogues_folder(), language)
    path = _path(raw, context)
    if path is None:
        raise ValueError(f"{key} is required")
    target = _path(arguments.get("target_path"), context) if key == "path" else None
    return formats.read(path, str(arguments.get("format") or "") or None,
                        str(arguments.get("target_language") or ""), target)


def _outputs(context: ToolContext) -> Path:
    return context.workspace / "outputs"


def _stem(catalogue, arguments: dict) -> str:
    raw = str(arguments.get("path") or "")
    if raw.lower().startswith("carlegid:"):
        return "carlegid"
    return Path(catalogue.extra.get("path", "translation")).stem


def _errors():
    from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
    from engine.domains.humanities.translation.units import TranslationFormatError

    return (TranslationFormatError, FormatUnavailable, UnsafeDocument, ValueError, OSError, KeyError)


class _TranslationTool(DomainTool):
    group = "files"
    path_scope = "file_read"
    path_arguments = ("path", "target_path")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            return await self.execute(arguments, context)
        except _errors() as exc:
            return ToolResult.failure(str(exc))

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        raise NotImplementedError


class TranslationFileTool(_TranslationTool):
    name = "translation_file"
    read_only = True
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Reads a translation / localisation file or document as segments (computed by CarlEgid's parsers, "
                   "offline): units, translated / untranslated, drafts to review, source words and words left, "
                   "progress percent; show lists the units with their keys (offset / limit). Use it before "
                   "translation_apply / translation_qa; it changes nothing.")
    input_schema = FILE_SCHEMA
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        catalogue = await asyncio.to_thread(load, arguments, context)
        result = {"file": Path(catalogue.extra.get("path", "")).name, **catalogue.stats()}
        show = str(arguments.get("show") or "none")
        if show != "none":
            units = catalogue.translatable()
            if show == "untranslated":
                units = [u for u in units if not u.translated]
            elif show == "drafts":
                units = [u for u in units if u.draft and u.translated]
            offset = max(0, int(arguments.get("offset") or 0))
            limit = min(500, max(1, int(arguments.get("limit") or 50)))
            result["shown"] = f"{offset + 1}-{min(offset + limit, len(units))} of {len(units)}"
            result["units"] = [u.to_dict() for u in units[offset:offset + limit]]
        if result["drafts_to_review"]:
            result["notice"] = "units marked draft are machine / model translations not reviewed yet"
        return ToolResult(_json(result))
