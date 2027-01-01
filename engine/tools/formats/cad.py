"""
CAD and electronics files (engine/formats/cad): edit_kicad, create_kicad_schematic, create_dxf, and the reading used by
inspect_file / summarize_document (inspect_cad) and by uploads (a one-line description).

Reading: KiCad schematics (components, computed nets, unconnected pins, sheets), boards (outline size, copper layers,
footprints, nets from the pads, tracks, vias, zones, probably-unrouted nets), symbol libraries, footprints, projects,
the KiCad 5 legacy formats (detected and said: not S-expression), Gerber RS-274X layers and Excellon drill files
(function, units, apertures, extents, board size), DXF drawings (version, units, layers, blocks, entities, extents,
texts, the closed-outline check for laser/CNC), Sweet Home 3D homes (.sh3d: levels, rooms with their areas, walls,
doors / windows, furniture and the room each stands in), each with a PNG preview drawn by CarlEgid (DXF and .sh3d also
as SVG). A zip of
Gerbers gets one combined board preview (inspect_file on the archive). DWG files are only recognised (AutoCAD
version) and answered with "not supported yet: export it as DXF".

Writing: edit_kicad changes a COPY of a schematic or board (set_property, rename, move, remove: byte-preserving
splices, the original is never touched) and shows the net changes; create_kicad_schematic writes a new schematic only
from symbols it can read (a template schematic, .kicad_sym libraries, KiCad's own libraries when installed) and
refuses any other symbol. Both can export a BOM (CSV) and the netlist. create_dxf writes R12 or R2000 ASCII DXF
(lines, polylines with bulges, rectangles, circles, arcs, text) after the closed-outline check. Like create_document
they write only into the chat's own folder (policy in settings.yaml: tool_policies). The files are validated by CarlEgid's reader: without
KiCad on this computer nobody opened them in KiCad, and the results say so.

These tools are NOT core tools: engine/agents/tool_choice/tool_selector/ offers them only when the request names KiCad, its
files, Gerbers or drill files, DXF / DWG, laser cutting or CNC (several languages), so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.security.guards.user_files import free_stem
from engine.tools.formats import cad_schemas as schemas
from engine.tools.formats.fritzing import _exports, _stem, free_target
from engine.core.service_views import SettingsView

NOT_CHECKED_IN_KICAD = ("Note: the file was validated by CarlEgid's own reader; it was not opened in KiCad (not run "
                        "here). Open it in KiCad, run ERC/DRC, and save it from there.")


def cad_settings(context_or_settings):
    from engine.core.settings import CadSettings

    settings = getattr(context_or_settings, "services", None)
    root = settings.settings if settings is not None else context_or_settings
    return getattr(root, "cad", None) or CadSettings()


def max_bytes(settings) -> int:
    return int(max(1, float(settings.max_file_mb)) * 1024 * 1024)


def _read_cad(path: Path, limit: int):
    """(description, kind, model) of one CAD file, in a worker thread."""
    from engine.formats.cad import dxf, gerber, kicad, sh3d

    if sh3d.is_sh3d_file(path):                        # its own size budget: only Home.xml is read, not the textures
        home = sh3d.read_home(path)
        return sh3d.describe_home(home), "sh3d", home
    if kicad.is_kicad_file(path):
        doc = kicad.load(path, limit)
        text, model = kicad.describe(doc)
        return text, doc.kind, model
    if dxf.is_dxf_file(path):
        drawing = dxf.read_drawing(path, limit)
        text, shapes = dxf.describe_drawing(drawing)
        return text, "dxf", (drawing, shapes)
    item = gerber.read_any(path, limit)
    return gerber.describe_any(item), "gerber", item


def _render(kind: str, model, target: Path, width: int) -> Path | None:
    from engine.formats.cad import dxf, gerber
    from engine.formats.cad.kicad_render import render_board, render_schematic

    if kind == "sh3d":                                 # the floor plan: PNG + an SVG with the same name
        from engine.formats.cad import sh3d

        sh3d.render_svg(model, target.with_suffix(".svg"))
        return sh3d.render_png(model, target, width)
    if kind == "dxf":                                  # PNG + an SVG with the same name
        drawing, shapes = model
        if not any(shape.kind != "text" for shape in shapes):
            return None
        dxf.render_svg(drawing, shapes, target.with_suffix(".svg"))
        return dxf.render_png(drawing, shapes, target, width)
    if kind == "schematic" and model is not None and (model.components or model.wires):
        return render_schematic(model, target, width)
    if kind == "pcb" and model is not None and (model.footprints or model.edges or model.segments):
        return render_board(model, target, width)
    if kind == "gerber":
        if isinstance(model, gerber.DrillFile):
            return gerber.render_set([], [model], target, width, title=model.name) if model.holes or model.slots else None
        if not model.rs274d and model.shapes:
            return gerber.render_set([model], [], target, width, title=f"{model.name}: {model.function or 'layer'}")
    return None


def cad_errors() -> tuple[type[BaseException], ...]:
    from engine.formats.cad.dxf import DxfError
    from engine.formats.cad.gerber import GerberError
    from engine.formats.cad.kicad import KicadError
    from engine.formats.cad.sexpr import SexprError
    from engine.formats.cad.sh3d import Sh3dError

    return KicadError, GerberError, DxfError, SexprError, Sh3dError, OSError, UnicodeDecodeError


async def inspect_cad(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + preview of a CAD file (used by inspect_file and summarize_document)."""
    from engine.formats.cad.dxf import describe_dwg, detect

    settings = cad_settings(context)
    if detect(path) == "dwg":
        return ToolResult.failure(describe_dwg(path))
    try:
        text, kind, model = await asyncio.to_thread(_read_cad, path, max_bytes(settings))
    except cad_errors() as exc:
        return ToolResult.failure(f"CAD file not read: {exc}")
    files: list[Path] = []
    if preview:
        from engine.security.guards.user_files import free_stem
        outputs = context.workspace / "outputs"
        # A DXF preview is a PNG and an SVG with the same name: neither may replace an earlier file
        stem = free_stem(outputs, f"{_stem(path.stem)}_{_stem(path.suffix[1:]) or 'cad'}_preview", [".png", ".svg"])
        target = outputs / f"{stem}.png"
        try:
            drawn = await asyncio.to_thread(_render, kind, model, target, int(settings.preview_px))
        except (OSError, ValueError, MemoryError, ZeroDivisionError) as exc:
            drawn = None
            text += f"\n(No preview: {exc})"
        if drawn is not None:
            files.append(drawn)
            text += f"\nPreview (CarlEgid's drawing, not the original program's rendering): {drawn}"
            if kind in ("dxf", "sh3d"):
                files.append(drawn.with_suffix(".svg"))
                text += f"\nSVG preview (in the drawing's units): {drawn.with_suffix('.svg')}"
    services: SettingsView = context.services
    result = ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files)
    if kind == "sh3d" and preview:
        result = _with_home_viewer(result, path, context, files[0] if files else None)
    return result


def _with_home_viewer(result: ToolResult, path: Path, context: ToolContext, plan: Path | None) -> ToolResult:
    """
    A Sweet Home 3D home also opens in the interactive 3D viewer of the right panel (the card's "Open in 3D viewer";
    GET /api/files/{id}/model.glb converts it): the inspected file itself is registered in this chat, as for a mesh.
    The floor plan PNG stays the inline image and the fallback without WebGL. The text the model reads is unchanged.
    """
    from engine.tools.media.model3d import model3d_settings, viewer_card, with_viewer

    card = viewer_card(context, [path], path.name, plan, origin="inspected")
    return with_viewer(result, card, model3d_settings(context))


async def inspect_gerber_set(paths: list[Path], context: ToolContext, title: str) -> ToolResult | None:
    """A combined board preview of the Gerber / drill files of an archive (None when there are fewer than two)."""
    from engine.formats.cad import gerber

    chosen = [p for p in paths if gerber.is_gerber_file(p)][:40]
    if len(chosen) < 2:
        return None
    settings = cad_settings(context)
    try:
        text, layers, drills = await asyncio.to_thread(gerber.describe_set, chosen, max_bytes(settings))
    except cad_errors() as exc:
        return ToolResult.failure(f"Gerber set not read: {exc}")
    files = []
    if layers or drills:
        target = free_target(context.workspace / "outputs", f"{_stem(title)}_board_preview", ".png")
        try:
            files.append(await asyncio.to_thread(gerber.render_set, layers, drills, target, int(settings.preview_px),
                                                 title))
            text += f"\nCombined preview (CarlEgid's plot, not a Gerber viewer): {files[0]}"
        except (OSError, ValueError, MemoryError, ZeroDivisionError) as exc:
            text += f"\n(No preview: {exc})"
    return ToolResult(text, files=files)


def _sources(context: ToolContext, template: Path | None, libraries: list[Path]):
    from engine.formats.cad.kicad_lib import sources_from

    return sources_from(template, libraries, cad_settings(context))


class EditKicadTool(Tool):
    name = "edit_kicad"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # the file is only read: the result goes into the chat's outputs folder
    description = schemas.EDIT_KICAD_DESCRIPTION
    input_schema = schemas.EDIT_KICAD_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        operations = arguments.get("operations") if isinstance(arguments.get("operations"), list) else []
        kinds = ", ".join(str(op.get("op")) for op in operations[:8] if isinstance(op, dict))
        return f"edit_kicad: {arguments.get('path')} ({len(operations)} edits{': ' + kinds if kinds else ''})"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.cad import kicad
        from engine.formats.cad.kicad_write import EXPORTS, edit_file, export

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        kind = kicad.detect(path)
        if kind in ("legacy_schematic", "legacy_symbol_lib"):
            return ToolResult.failure(f"{path.name} is in the KiCad 5 legacy format (not S-expression): open it in "
                                      "KiCad 6 or newer and save it, then edit the converted file")
        if kind not in ("schematic", "pcb"):
            return ToolResult.failure("edit_kicad edits KiCad 6+ schematics (.kicad_sch) and boards (.kicad_pcb)")
        operations = arguments.get("operations") or []
        kinds = _exports(arguments)
        unknown = [k for k in kinds if k not in EXPORTS]
        if unknown:
            return ToolResult.failure(f"unknown export {unknown}: use {', '.join(EXPORTS)}")
        if not operations and not kinds:
            return ToolResult.failure("give operations to apply and/or export kinds")
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        settings = cad_settings(context)
        stem = _stem(str(arguments.get("filename") or (f"{path.stem}_edited" if operations else path.stem)))
        await context.status(msg("Editing the KiCad file {name}", name=path.name))
        files: list[Path] = []
        lines: list[str] = []
        try:
            if operations:
                target = free_target(outputs, stem, path.suffix.lower())
                result = await asyncio.to_thread(edit_file, path, operations, target)
                files.append(target)
                doc = result.doc
                lines.append(f"Edited copy written: {target} (original unchanged: {path})")
                lines.append("Edits:\n" + "\n".join(f"- {line}" for line in result.log))
                lines.append("Net changes:\n" + ("\n".join(f"  {line}" for line in result.diff) if result.diff
                                                 else "  none (the connections are the same)"))
                lines.append("Checks on the written file: well formed and read back; everything not edited is byte "
                             "for byte the original.")
                lines += result.warnings
            else:
                doc = await asyncio.to_thread(kicad.load, path, max_bytes(settings))
            model = kicad.read_schematic(doc) if doc.kind == "schematic" else kicad.read_board(doc)
            if kinds:
                exported = await asyncio.to_thread(export, model, kinds, outputs, stem)
                files += exported
                lines.append("Exports: " + ", ".join(str(f) for f in exported))
            if operations:
                picture = free_target(outputs, f"{stem}_preview", ".png")
                drawn = await asyncio.to_thread(_render, doc.kind, model, picture, int(settings.preview_px))
                if drawn is not None:
                    files.append(drawn)
        except cad_errors() as exc:
            return ToolResult.failure(str(exc))
        if operations:
            lines.append(NOT_CHECKED_IN_KICAD)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)


class CreateKicadSchematicTool(Tool):
    name = "create_kicad_schematic"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # template and libraries are read; the schematic goes into the outputs folder
    path_arguments = ("template", "symbol_libraries")
    description = schemas.CREATE_KICAD_DESCRIPTION
    input_schema = schemas.CREATE_KICAD_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        components = arguments.get("components") if isinstance(arguments.get("components"), list) else []
        return (f"create_kicad_schematic: {arguments.get('filename') or arguments.get('title') or 'schematic'} "
                f"({len(components)} components)")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.cad import kicad
        from engine.formats.cad.kicad_write import EXPORTS, create_schematic, export

        base = self.path_base(context)
        template = resolve_target(str(arguments["template"]), base) if arguments.get("template") else None
        raw = arguments.get("symbol_libraries") or []
        libraries = [resolve_target(str(p), base) for p in (raw if isinstance(raw, list) else [raw])]
        for item in ([template] if template else []) + libraries:
            if not item.is_file():
                return ToolResult.failure(f"file not found: {item}")
        kinds = _exports(arguments)
        unknown = [k for k in kinds if k not in EXPORTS]
        if unknown:
            return ToolResult.failure(f"unknown export {unknown}: use {', '.join(EXPORTS)}")
        stem = _stem(str(arguments.get("filename") or arguments.get("title") or "schematic"))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        settings = cad_settings(context)
        await context.status(msg("Creating the KiCad schematic {name}", name=stem))
        spec = {key: arguments.get(key) for key in ("components", "nets", "connections", "title")}
        try:
            sources = await asyncio.to_thread(_sources, context, template, libraries)
            target = free_target(outputs, stem, ".kicad_sch")
            created = await asyncio.to_thread(create_schematic, spec, sources, target.stem)
            target.write_text(created.text, encoding="utf-8")
            doc = await asyncio.to_thread(kicad.load, target)
            sch = kicad.read_schematic(doc)
            files = [target]
            picture = free_target(outputs, f"{target.stem}_preview", ".png")
            drawn = await asyncio.to_thread(_render, "schematic", sch, picture, int(settings.preview_px))
            if drawn is not None:
                files.append(drawn)
            if kinds:
                files += await asyncio.to_thread(export, sch, kinds, outputs, target.stem)
        except cad_errors() as exc:
            return ToolResult.failure(str(exc))
        lines = [f"KiCad schematic written: {target} ({created.release} format; open it with KiCad's schematic editor)"]
        lines.append("Symbols used: " + "; ".join(created.sources))
        lines += [f"- {line}" for line in created.log]
        lines.append("Nets (each pin has a short wire and a net label; same label = connected):")
        lines += [f"- {name}: {', '.join(members)}" for name, members in created.nets.items()]
        lines.append("Read back by CarlEgid: every requested net is one net and no two nets touch.")
        lines += created.warnings
        if len(files) > 1:
            lines.append("Files: " + ", ".join(str(f) for f in files[1:]))
        lines.append(NOT_CHECKED_IN_KICAD)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)


class CreateDxfTool(Tool):
    name = "create_dxf"
    group = "documents"
    description = schemas.CREATE_DXF_DESCRIPTION
    input_schema = schemas.CREATE_DXF_INPUT_SCHEMA
    annotations = schemas.ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        entities = arguments.get("entities") if isinstance(arguments.get("entities"), list) else []
        return f"create_dxf: {arguments.get('filename') or 'drawing'} ({len(entities)} entities)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.cad import dxf
        from engine.formats.cad.dxf_write import create

        stem = _stem(str(arguments.get("filename") or "drawing"))
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        settings = cad_settings(context)
        await context.status(msg("Creating the DXF drawing {name}", name=stem))
        spec = {key: arguments.get(key) for key in ("entities", "layers", "units", "version", "check_layers",
                                                    "require_closed", "tolerance")}
        try:
            written = await asyncio.to_thread(create, spec)
            target = free_target(outputs, stem, ".dxf")
            target.write_text(written.text, encoding="ascii", newline="\r\n")
            drawing = await asyncio.to_thread(dxf.read_drawing, target)
            shapes = dxf.shapes_of(drawing)
            files = [target]
            drawn = await asyncio.to_thread(_render, "dxf", (drawing, shapes),
                                            outputs / f"{free_stem(outputs, f'{target.stem}_preview', ['.png', '.svg'])}.png",
                                            int(settings.preview_px))
            if drawn is not None:
                files += [drawn, drawn.with_suffix(".svg")]
        except cad_errors() as exc:
            return ToolResult.failure(str(exc))
        units = str(arguments.get("units") or "mm")
        box = dxf.extents(shapes)
        lines = [f"DXF {written.version} written: {target} ({', '.join(f'{v} {k}' for k, v in written.counts.items())}; "
                 f"{box.size[0]:.4g} x {box.size[1]:.4g} {units})",
                 written.report.text(units)]
        lines += written.warnings
        lines.append("Read back by CarlEgid's DXF reader with the same entities; it was not opened in a CAD or laser "
                     "program here.")
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars), files=files)
