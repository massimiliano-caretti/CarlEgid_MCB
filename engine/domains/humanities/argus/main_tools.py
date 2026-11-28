"""
Argus's CarlEgid tools (keyword-gated main-loop tools, also the argus agent's): each builds the ArgusService of the
turn (the chat's model through services.ollama, the user's saved-analysis folder, CarlEgid's speech recogniser) and
returns the Markdown report (or JSON), with the saved id and a Markdown copy in the chat's outputs folder.

  argus_analyze_text        a text or a text file
  argus_analyze_audio       an audio / video file (Whisper transcript + delivery + analysis)
  argus_compare_sources     2-6 sources, or mode=opposite with one
  argus_extract_techniques  only the techniques with confidence and quotes
  argus_report              a saved analysis as Markdown / JSON; no id = the list
"""

from __future__ import annotations

import json

from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.domains.framework.domain_tool import DomainTool, finish, readable_file
from engine.domains.humanities.argus.tool_schemas import (ANALYZE_AUDIO_SCHEMA, ANALYZE_TEXT_SCHEMA, COMPARE_SCHEMA,
                                                          READS, REPORT_SCHEMA, SAVES, TECHNIQUES_SCHEMA)
from engine.tools.framework.base import ToolContext, ToolResult

# The core (pipeline, prosody with numpy, renderer) is imported when a tool runs, never at startup: these classes are
# created when CarlEgid starts (registry.install), so this module imports only the schemas.
ERRORS = (ValueError, FileNotFoundError)          # ArgusError, AudioError, TextTooLong, TextFileError are ValueErrors


def _section(context: ToolContext):
    services: SettingsView = context.services
    return getattr(services.settings, "argus", None)


def service_for(context: ToolContext):
    """The turn's Argus (service.ArgusService): the setting's model, else the chat's, else CarlEgid's default model."""
    from engine.domains.humanities.argus.gateway import OllamaGateway
    from engine.domains.humanities.argus.pipeline import ArgusConfig
    from engine.domains.humanities.argus.service import ArgusService
    from engine.domains.humanities.argus.store import AnalysisStore

    services: Any = context.services
    settings = services.settings
    section = _section(context)
    model = (getattr(section, "model", "") or context.model_name
             or getattr(getattr(settings, "ollama", None), "default_model", ""))
    ollama = getattr(services, "ollama", None)
    gateway = OllamaGateway(ollama, model, num_ctx=int(getattr(section, "num_ctx", 8192) or 8192)) \
        if ollama is not None and model else None
    return ArgusService(gateway, ArgusConfig.from_settings(settings), AnalysisStore(settings.paths.data_dir,
                                                                                   context.user_id),
                        getattr(services, "stt", None))


def _depth(arguments: dict, context: ToolContext, default: str = "") -> str:
    return str(arguments.get("depth") or default or getattr(_section(context), "depth", "full") or "full")


def _save(context: ToolContext) -> bool:
    return bool(getattr(_section(context), "save", True))


def _text(arguments: dict, context: ToolContext) -> tuple[str, dict]:
    from engine.domains.humanities.argus import texts
    from engine.domains.humanities.argus.service import ArgusError

    if str(arguments.get("text") or "").strip():
        return str(arguments["text"]), {"kind": "text"}
    if arguments.get("path"):
        path = readable_file(arguments["path"], context, max_bytes=texts.MAX_BYTES, too_large="{name} is too large")
        return texts.read(path), {"kind": "file", "file": path.name}
    raise ArgusError("give the text, or the path of a text file")


def _copy(context: ToolContext, report_text: str, analysis_id: str) -> list:
    if not analysis_id:
        return []
    from engine.storage.output_names import unique_output

    path = unique_output(context.workspace / "outputs", f"argus_{analysis_id}", ".md", fallback="argus")
    path.write_text(report_text, encoding="utf-8")
    return [path]


def _markdown(report: dict) -> str:
    from engine.domains.humanities.argus.render import markdown

    return markdown(report)


def _comparison(result: dict) -> str:
    from engine.domains.humanities.argus.service import comparison_markdown

    return comparison_markdown(result)


def _result(context: ToolContext, report_text: str, analysis_id: str, fmt: str, report: dict) -> ToolResult:
    files = _copy(context, report_text, analysis_id)
    body = json.dumps(report, ensure_ascii=False, indent=1) if fmt == "json" else report_text
    head = f"[Argus analysis {analysis_id} saved]\n" if analysis_id else ""
    return finish(context, head + body, files)


class ArgusTool(DomainTool):
    group = "documents"
    read_only = True              # it never changes a user file; its own record goes to CarlEgid's data folder
    offline_only = True           # the local model and files only
    annotations = SAVES


class ArgusAnalyzeTextTool(ArgusTool):
    name = "argus_analyze_text"
    path_scope = "file_read"
    description = ("ARGUS forensic analysis of a text: manipulation, propaganda, framing, fallacies, biases, "
                   "indoctrination; exact quotes, 0-100 score, saved report.")
    input_schema = ANALYZE_TEXT_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            text, source = _text(arguments, context)
            service = service_for(context)
            depth = _depth(arguments, context)
            await context.status(msg("Argus: analysing {name} ({depth})", name=source.get("file") or "the text",
                                     depth=depth))
            report, analysis_id = await service.analyze_text(text, depth=depth, language=str(arguments.get("language")
                                                                                             or context.language or ""),
                                                             title=str(arguments.get("title") or ""),
                                                             save=_save(context), source=source)
        except ERRORS as exc:
            return ToolResult.failure(str(exc))
        return _result(context, _markdown(report), analysis_id, str(arguments.get("format") or "markdown"), report)


class ArgusAnalyzeAudioTool(ArgusTool):
    name = "argus_analyze_audio"
    path_scope = "file_read"
    description = ("ARGUS analysis of a recording: Whisper transcript, delivery (rate, pauses, emphasis), then the "
                   "manipulation analysis with timed quotes.")
    input_schema = ANALYZE_AUDIO_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.speech.model_download import ensure_speech_model
        from engine.domains.humanities.argus.audio import FORMATS, MAX_BYTES, AudioError

        try:
            path = readable_file(arguments.get("path"), context, max_bytes=MAX_BYTES, too_large="{name} is too large")
            if path.suffix.lower() not in FORMATS:
                raise AudioError(f"{path.name}: Argus reads audio as {', '.join(FORMATS)}")
            refusal = await ensure_speech_model(context)         # the fast model: only after the user's OK
            if refusal:
                return ToolResult.failure(refusal)
            service = service_for(context)
            await context.status(msg("Argus: transcribing {name}", name=path.name))
            report, analysis_id = await service.analyze_audio(
                path, depth=_depth(arguments, context), language=str(arguments.get("language") or context.language or ""),
                quality=str(arguments.get("quality") or "auto"),
                speech_language=str(arguments.get("speech_language") or "") or None, save=_save(context))
        except ERRORS as exc:
            return ToolResult.failure(str(exc))
        except RuntimeError as exc:                                # a speech model that is not on this computer
            return ToolResult.failure(f"transcription failed: {exc}")
        return _result(context, _markdown(report), analysis_id, "markdown", report)


class ArgusCompareTool(ArgusTool):
    name = "argus_compare_sources"
    path_scope = "file_read"
    path_arguments = ("sources",)
    description = ("ARGUS comparison of sources on one topic: framing, emphasis, omissions, scores side by side.")
    input_schema = COMPARE_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            sources = []
            for index, item in enumerate(arguments.get("sources") or [], 1):
                item = item if isinstance(item, dict) else {"text": str(item)}
                text, source = _text(item, context)
                sources.append({"title": str(item.get("title") or source.get("file") or f"#{index}"), "text": text})
            mode = str(arguments.get("mode") or "compare")
            result, analysis_id = await service_for(context).compare_sources(
                sources, mode=mode, depth=_depth(arguments, context, "fast"),
                language=str(arguments.get("language") or context.language or ""), save=_save(context))
        except ERRORS as exc:
            return ToolResult.failure(str(exc))
        return _result(context, _comparison(result), analysis_id, "markdown", result)


class ArgusTechniquesTool(ArgusTool):
    name = "argus_extract_techniques"
    path_scope = "file_read"
    description = "ARGUS: only the list of persuasion / manipulation techniques of a text, with confidence and exact quotes."
    input_schema = TECHNIQUES_SCHEMA
    annotations = READS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            text, _ = _text(arguments, context)
            rows = await service_for(context).extract_techniques(
                text, depth=_depth(arguments, context, "fast"),
                language=str(arguments.get("language") or context.language or ""))
        except ERRORS as exc:
            return ToolResult.failure(str(exc))
        return finish(context, json.dumps({"techniques": rows}, ensure_ascii=False, indent=1))


class ArgusReportTool(ArgusTool):
    name = "argus_report"
    description = "ARGUS saved analyses: one by id as Markdown or JSON; without id, the list (newest first)."
    input_schema = REPORT_SCHEMA
    annotations = READS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        service = service_for(context)
        analysis_id = str(arguments.get("id") or "").strip()
        if not analysis_id:
            rows = service.list_analyses()
            lines = [f"- {r['id']} ({r['kind']}, {r['saved_at']}): {r['title']} — score {r['score']}" for r in rows]
            return finish(context, "SAVED ARGUS ANALYSES\n" + ("\n".join(lines) or "(none yet)"))
        try:
            text = service.generate_report(analysis_id, fmt=str(arguments.get("format") or "markdown"),
                                           language=str(arguments.get("language") or ""))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return finish(context, text)


MAIN_TOOLS = (ArgusAnalyzeTextTool, ArgusAnalyzeAudioTool, ArgusCompareTool, ArgusTechniquesTool, ArgusReportTool)
