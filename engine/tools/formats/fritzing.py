"""
Fritzing sketches (fritzing.org): edit_fritzing, create_fritzing, and the reading used by inspect_file /
summarize_document (inspect_fritzing) and by uploads (a one-line description).

Reading (engine/formats/fritzing): the parts list (BOM), the netlist of each view (breadboard, schematic, pcb) computed from
the connections, the differences between the views, problems (wire ends connected to nothing, one-sided connections),
unconnected pins when the part definitions are known, notes, the custom parts bundled in the file, and a PNG
connection diagram (parts as boxes, nets as lines: not Fritzing's drawing).

Writing: edit_fritzing changes an existing sketch with byte-preserving splices (properties, titles, wires / traces /
direct connections, removed wires, notes) and writes a NEW file into the chat's outputs folder (the original is never
touched); create_fritzing writes a new sketch from parts whose definitions it can verify (a template sketch, part
files, Fritzing's parts library when installed: setting fritzing.parts_dir), and refuses unknown module ids. Both can
export the BOM (CSV) and the netlist (text, JSON). Like create_document they only write into the chat's own folder
(policy in settings.yaml: tool_policies). The results are validated by CarlEgid's own reader: without Fritzing on
this computer nobody opens them in Fritzing, and the tool results say so.

These tools are NOT core tools: engine/agents/tool_choice/tool_selector/ offers them only when the request names Fritzing,
.fzz / .fzp files, breadboards, circuits or wiring diagrams (several languages), never through the semantic extras,
so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.formats import cad_schemas as schemas
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.core.service_views import SettingsView

EXPORT_KINDS = schemas.EXPORT_KINDS
NOT_CHECKED_IN_FRITZING = ("Note: the file's structure was validated by CarlEgid's own reader; it was not opened in "
                           "Fritzing (not run here). Open it in Fritzing to check it, then save it from there.")


def fritzing_settings(context: ToolContext):
    from engine.core.settings import FritzingSettings

    services: SettingsView = context.services
    return getattr(services.settings, "fritzing", None) or FritzingSettings()


def library_for(context: ToolContext):
    from engine.formats.fritzing.parts import library_from_settings

    return library_from_settings(fritzing_settings(context))


def _stem(text: str) -> str:
    return clean_stem(text, "sketch", limit=80, dots=False)


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """outputs/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix, mkdir=False)


def _library_line(library) -> str:
    if library.folders:
        return f"Parts library: {', '.join(str(f) for f in library.folders)} ({len(library.files)} parts)."
    return ("No Fritzing parts library found on this computer (set fritzing.parts_dir to the fritzing-parts folder "
            "for the pin names and buses of the core parts).")


async def inspect_fritzing(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + connection diagram of a Fritzing file (used by inspect_file and summarize_document)."""
    from engine.formats.fritzing.diagram import render
    from engine.formats.fritzing.sketch import describe_file, netlist
    from engine.formats.fritzing.xmlsafe import FritzingError

    settings = fritzing_settings(context)
    library = await asyncio.to_thread(library_for, context)
    try:
        text, sketch = await asyncio.to_thread(describe_file, path, library)
    except (FritzingError, OSError) as exc:
        return ToolResult.failure(f"Fritzing file not read: {exc}")
    files: list[Path] = []
    if preview and sketch is not None and sketch.parts():
        from engine.coding.workspace.scratch import scratch_dir
        from engine.security.guards.user_files import render_preview
        target = context.workspace / "outputs" / f"{_stem(path.stem)}_connections.png"
        try:
            # Rendered in scratch, delivered only where it replaces nothing different (deletion guard)
            target = await asyncio.to_thread(render_preview, target,
                                             lambda out: render(sketch, netlist(sketch), out, int(settings.diagram_px)),
                                             scratch_dir(context))
            files.append(target)
            text += f"\nConnection diagram (CarlEgid's drawing of the nets, not Fritzing's): {target}"
        except (OSError, ValueError, MemoryError) as exc:
            text += f"\n(No diagram: {exc})"
    if sketch is not None:
        text += "\n" + _library_line(library)
    services: SettingsView = context.services
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)


def _exports(arguments: dict) -> list[str]:
    raw = arguments.get("export") or []
    if isinstance(raw, str):
        raw = [k.strip() for k in raw.split(",") if k.strip()]
    return [str(k).lower() for k in raw]


class EditFritzingTool(Tool):
    name = "edit_fritzing"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # the sketch is only read: the result goes into the chat's outputs folder
    description = schemas.EDIT_FRITZING_DESCRIPTION
    input_schema = schemas.EDIT_FRITZING_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        operations = arguments.get("operations") if isinstance(arguments.get("operations"), list) else []
        kinds = ", ".join(str(op.get("op")) for op in operations[:8] if isinstance(op, dict))
        return f"edit_fritzing: {arguments.get('path')} ({len(operations)} edits{': ' + kinds if kinds else ''})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fritzing.sketch import load_sketch
        from engine.formats.fritzing.writer import EXPORTS, edit_file, export
        from engine.formats.fritzing.xmlsafe import FritzingError

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if path.suffix.lower() not in (".fzz", ".fz"):
            return ToolResult.failure("edit_fritzing edits sketches (.fzz or .fz)")
        operations = arguments.get("operations") or []
        kinds = _exports(arguments)
        unknown = [k for k in kinds if k not in EXPORTS]
        if unknown:
            return ToolResult.failure(f"unknown export {unknown}: use {', '.join(EXPORT_KINDS)}")
        if not operations and not kinds:
            return ToolResult.failure("give operations to apply and/or export kinds")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        library = await asyncio.to_thread(library_for, context)
        stem = _stem(str(arguments.get("filename") or (f"{path.stem}_edited" if operations else path.stem)))
        await context.status(msg("Editing the Fritzing sketch {name}", name=path.name))
        files: list[Path] = []
        lines: list[str] = []
        try:
            if operations:
                target = free_target(outputs, stem, path.suffix.lower())
                result = await asyncio.to_thread(edit_file, path, operations, target, library)
                files.append(target)
                sketch = result.sketch
                lines.append(f"Edited copy written: {target} (original unchanged: {path})")
                lines.append("Edits:\n" + "\n".join(f"- {line}" for line in result.log))
                lines.append("Netlist changes:\n" + ("\n".join(f"  {line}" for line in result.diff) if result.diff
                                                     else "  none (the connections are the same)"))
                lines.append("Checks on the written file: well formed, every connection written on both endpoints, "
                             "no connection to a missing part; the parts of the sketch not edited are byte for byte "
                             "the original's.")
                lines += result.warnings
            else:
                sketch, _ = await asyncio.to_thread(load_sketch, path, library)
            if kinds:
                files += await asyncio.to_thread(export, sketch, kinds, outputs, stem)
                lines.append("Exports: " + ", ".join(str(f) for f in files if f.suffix != path.suffix.lower()))
        except (FritzingError, OSError) as exc:
            return ToolResult.failure(str(exc))
        if operations:
            lines.append(NOT_CHECKED_IN_FRITZING)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)


class CreateFritzingTool(Tool):
    name = "create_fritzing"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # template and part files are read; the sketch goes into the outputs folder
    path_arguments = ("template", "part_files")
    description = schemas.CREATE_FRITZING_DESCRIPTION
    input_schema = schemas.CREATE_FRITZING_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        parts = arguments.get("parts") if isinstance(arguments.get("parts"), list) else []
        connections = arguments.get("connections") if isinstance(arguments.get("connections"), list) else []
        return (f"create_fritzing: {arguments.get('filename') or arguments.get('title') or 'sketch'} "
                f"({len(parts)} parts, {len(connections)} connections)")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fritzing.writer import EXPORTS, create_sketch, export, write_created
        from engine.formats.fritzing.xmlsafe import FritzingError

        base = self.path_base(context)
        template = resolve_target(str(arguments["template"]), base) if arguments.get("template") else None
        raw_files = arguments.get("part_files") or []
        part_files = [resolve_target(str(p), base) for p in (raw_files if isinstance(raw_files, list) else [raw_files])]
        for item in ([template] if template else []) + part_files:
            if not item.is_file():
                return ToolResult.failure(f"file not found: {item}")
        kinds = _exports(arguments)
        unknown = [k for k in kinds if k not in EXPORTS]
        if unknown:
            return ToolResult.failure(f"unknown export {unknown}: use {', '.join(EXPORT_KINDS)}")
        stem = _stem(str(arguments.get("filename") or arguments.get("title") or "sketch"))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        library = await asyncio.to_thread(library_for, context)
        spec = {key: arguments.get(key) for key in ("parts", "connections", "notes", "title")}
        await context.status(msg("Creating the Fritzing sketch {name}", name=stem))
        try:
            created = await asyncio.to_thread(create_sketch, spec, stem, template, part_files, library)
            target = free_target(outputs, stem, ".fzz")
            await asyncio.to_thread(write_created, created, target)
            files = [target]
            if kinds:
                files += await asyncio.to_thread(export, created.sketch, kinds, outputs, target.stem)
        except (FritzingError, OSError) as exc:
            return ToolResult.failure(str(exc))
        from engine.formats.fritzing.sketch import describe_sketch

        lines = [f"Fritzing sketch written: {target}"]
        lines += [f"- {line}" for line in created.log]
        lines += created.warnings
        bundled = [n for n in created.files if n != created.fz_name]
        if bundled:
            lines.append("Custom part files bundled: " + ", ".join(bundled[:20]))
        lines.append("Parts placed on a simple grid in every view; connections are breadboard wires (Fritzing shows "
                     "them as ratsnest lines in the other views, to route there). Wire ends sit at the parts' "
                     "positions, not exactly on the pins: dragging a part in Fritzing tidies them.")
        lines.append(describe_sketch(created.sketch, target.name).split("\nDifferences between views:")[0])
        lines.append(NOT_CHECKED_IN_FRITZING)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)
