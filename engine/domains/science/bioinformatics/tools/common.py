"""Helpers shared by the tools."""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView


RESULT_NOTE = ("Report these computed values as they are (never round them into different facts or add numbers of "
               "your own); state the method.")
OFFLINE = ToolAnnotations(idempotent_hint=True, open_world_hint=False)          # computes only, network never used
NEW_FILES = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)


def _agent():
    from engine.domains.science.bioinformatics.agent import AGENT
    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies
    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _max_chars(context: ToolContext) -> int:
    from engine.domains.science.bioinformatics import bio_settings
    services: SettingsView = context.services
    return int(bio_settings(services.settings).max_sequence_chars)


def _answer(title: str, result, context: ToolContext, files: list[Path] | None = None) -> ToolResult:
    text = f"{title} — computed by CarlEgid.\nResult: " + json.dumps(result, ensure_ascii=False, default=str,
                                                                       separators=(", ", ": "))
    text += "\n" + RESULT_NOTE
    services: SettingsView = context.services
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files or [])


def _args(arguments: dict) -> dict:
    return arguments.get("args") if isinstance(arguments.get("args"), dict) else {}


def looks_like_path(item: str) -> bool:
    """A part given as text that names a file (a folder separator or a suffix), not a bare DNA sequence."""
    return bool(re.search(r"[/\\.]", item)) and not re.fullmatch(r"[A-Za-z\s]+", item)


def nested_paths(arguments: dict) -> list[str]:
    """
    The files named INSIDE "args" (reference_path; the fragments / parts of an assembly given by path): read by the
    tools, so the path rules and the sensitive-path confirmation must see them like the top-level path.
    """
    args = _args(arguments)
    found = [str(args["reference_path"])] if isinstance(args.get("reference_path"), str) else []
    for item in (args.get("fragments") or args.get("parts") or []) if isinstance(
            args.get("fragments") or args.get("parts"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            found.append(item["path"])
        elif isinstance(item, str) and looks_like_path(item):
            found.append(item)
    return [text for text in found if text.strip()]


class _BioTool(DomainTool):
    group = "science"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.tools.files.files import is_sensitive_path
        return any(is_sensitive_path(str(p), context) for p in self.target_paths(arguments, context))

    def resolve(self, raw: str, context: ToolContext) -> Path:
        return resolve_target(str(raw), self.path_base(context))

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        paths = super().target_paths(arguments, context)
        if self.path_scope:
            paths += [p for p in (self.resolve(raw, context) for raw in nested_paths(arguments)) if p not in paths]
        return paths

    def record(self, arguments: dict, context: ToolContext):
        """The sequence of the call: `sequence` text, else the chosen record of `path`."""
        from engine.domains.science.bioinformatics import BioError
        from engine.domains.science.bioinformatics.records import Record, read_sequences
        from engine.domains.science.bioinformatics.seqops import clean

        if arguments.get("sequence"):
            return Record("sequence", clean(str(arguments["sequence"]), _max_chars(context)),
                          circular=bool(arguments.get("circular")))
        if not arguments.get("path"):
            raise BioError("give a sequence or a path")
        records = read_sequences(self.resolve(arguments["path"], context))
        wanted = str(arguments.get("record") or "").strip()
        chosen = records[0]
        if wanted:
            chosen = next((r for r in records if r.name == wanted), None) or (
                records[int(wanted) - 1] if wanted.isdigit() and 0 < int(wanted) <= len(records) else None)
            if chosen is None:
                raise BioError(f"record {wanted!r} not found: {', '.join(r.name for r in records[:20])}")
        if len(chosen.seq) > _max_chars(context):
            raise BioError(f"{chosen.name}: {len(chosen.seq):,} letters, more than bioinformatics.max_sequence_chars: "
                           "use bio_run (seqkit, samtools) for genome-sized data")
        if arguments.get("circular") is not None:
            chosen.circular = bool(arguments["circular"])
        return chosen

    async def guarded(self, context: ToolContext, work) -> ToolResult:
        from engine.domains.science.bioinformatics import BioError
        try:
            return await work()
        except BioError as exc:
            return ToolResult.failure(str(exc))
        except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
            return ToolResult.failure(f"not computed: {type(exc).__name__}: {exc}")
