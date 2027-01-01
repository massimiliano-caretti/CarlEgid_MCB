"""
inspect_binary (RG-12): defensive, read-only inspection of the user's own binaries and apps.

One tool, one `action` enum (summary, headers, sections, imports, strings, apk, sourcemap); the work is in
binary_formats.py: pure Python for the summary and the source maps, readelf / objdump / strings / apktool for the rest,
each run in the document programs' sandbox with the network off, a timeout and an output cap. Installed programs only:
a missing one is reported with the command that installs it. Decompilers (rizin, jadx, Ghidra) are not part of it:
each one waits for the owner's OK to install.

The file goes through the same path rules as every file-reading tool (path_scope READ on `path`, the sensitive-path
confirmation, the network user's guard: the "code" group needs computer access), and the result is fenced as untrusted
when the file came from outside (reads_external_files). Keyword-only (engine/agents/tool_choice/tool_selector/
keywords.py): an unrelated request never sees its schema. Own files and authorised analysis only (docs/legal/ACCEPTABLE_USE.md).
"""

from __future__ import annotations

import asyncio

from engine.coding.workspace.paths import resolve_code_path
from engine.core.service_views import SettingsView
from engine.tools.files.files import is_sensitive_path
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

ACTIONS = ("summary", "headers", "sections", "imports", "strings", "apk", "sourcemap")
NATIVE = {"elf", "pe", "macho"}


def inspect(path, action: str, match: str = "") -> str:
    """The text of one action on the file (InspectError / ConversionFailed / ValueError / OSError when it fails)."""
    from engine.tools.code import binary_formats as formats

    if action == "summary":
        return formats.summary(path)
    if action == "sourcemap":
        return formats.sourcemap(path, match)
    kind = formats.detect(path)
    if action == "apk":
        if kind not in ("apk", "aab", "jar", "zip"):
            raise formats.InspectError(f"apk reads Android packages; this file is {kind}")
        return formats.apk(path, match) if kind == "apk" else "\n".join(formats.zip_facts(path))
    if action == "strings":
        return formats.strings(path, match)
    if kind not in NATIVE:
        raise formats.InspectError(f"{action} reads ELF, PE and Mach-O binaries; this file is {kind} "
                                   "(summary, strings or sourcemap)")
    if action == "headers":
        return formats.headers(path, kind)
    if action == "sections":
        return formats.sections(path, kind, match)
    return formats.imports(path, kind, match)


class InspectBinaryTool(Tool):
    name = "inspect_binary"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True
    path_arguments = ("path",)
    group = "code"
    keyword_only = True
    description = ("Read-only inspection of the user's own binaries and apps (authorised analysis only): ELF/PE "
                   "headers, sections, imports, strings, APK manifest and permissions, JS bundle source maps. "
                   "Programs run offline in a sandbox; never runs the file.")
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file"},
            "action": {"type": "string", "enum": list(ACTIONS), "default": "summary", "description": "What to read"},
            "match": {"type": "string", "description": "Keep only lines containing this text"},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.programs import ConversionFailed
        from engine.formats.common.safety import FormatUnavailable

        action = str(arguments.get("action") or "summary").strip().lower()
        if action not in ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(ACTIONS)}")
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        match = str(arguments.get("match") or "").strip()[:200]
        try:
            text = await asyncio.to_thread(inspect, path, action, match)
        except (ConversionFailed, FormatUnavailable, ValueError, OSError, RecursionError) as exc:
            return ToolResult.failure(f"{path.name}: {action} failed: {exc}")
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))
