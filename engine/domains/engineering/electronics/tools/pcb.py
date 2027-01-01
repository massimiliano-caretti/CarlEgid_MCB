"""The ElecPcbTool tool."""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    _AsyncElecTool,
    _json,
    _output_dir,
    _path,
    electronics_settings,
    kicad_dirs,
)
from engine.domains.engineering.electronics.tools.tool_specs import PCB_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_pcb
# --------------------------------------------------------------------------- #

class ElecPcbTool(_AsyncElecTool):
    name = "elx_pcb"
    group = "documents"
    path_scope = "file_read"
    description = (
        "KiCad PCB work. With kicad-cli (used when installed; availability: doctor / capability discovery; runs in "
        "the task sandbox with the network off): erc (.kicad_sch) and drc (.kicad_pcb) JSON reports summarised, "
        "gerbers, drill, pos (placement CSV), step (3D), render (PNG, KiCad 9+), bom (CSV), schematic_pdf, package "
        "(Gerber + drill zipped for the fab). Computed by CarlEgid's code from the .kicad_pcb, no kicad-cli needed: "
        "fab_check (smallest track / drill / via / annular ring, board size and layers against fab_rules; omitted "
        "rules use a typical low-cost 2-layer profile, so check your fab's own numbers) and enclosure (a printable "
        "box with standoffs at the mounting holes: STL plus sizes, from the board or from width_mm x depth_mm; the "
        "component height is estimated from the footprints unless height_above_mm is given). Every output is a new "
        "file in the chat's outputs; the KiCad files are not changed. Copper clearances are checked by drc, not "
        "fab_check. Schematic review: elx_review; circuit simulation: elx_spice.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(PCB_SPECS), "description": "What to do"},
        "path": {"type": "string", "description": "The .kicad_sch (erc, bom, schematic_pdf) or .kicad_pcb (the "
                                                  "other actions; optional for enclosure)"},
        "fab_rules": {"type": "object", "description": "fab_check: the fab's limits (omitted keys: typical profile)",
                      "properties": {
                          "name": {"type": "string", "description": "Profile name shown in the result"},
                          "min_track_mm": {"type": "number", "description": "Minimum track width (mm)"},
                          "min_clearance_mm": {"type": "number", "description": "Minimum clearance (mm), reported "
                                                                                "only (drc checks clearances)"},
                          "min_drill_mm": {"type": "number", "description": "Minimum via / pad drill (mm)"},
                          "min_via_diameter_mm": {"type": "number", "description": "Minimum via diameter (mm)"},
                          "min_annular_ring_mm": {"type": "number", "description": "Minimum annular ring (mm)"},
                          "min_board_mm": {"type": "number", "description": "Smallest board side (mm)"},
                          "max_board_mm": {"type": "number", "description": "Largest board side (mm)"},
                          "max_layers": {"type": "integer", "description": "Most copper layers"}}},
        "width_mm": {"type": "number", "description": "enclosure without path: board width (mm)"},
        "depth_mm": {"type": "number", "description": "enclosure without path: board depth (mm)"},
        "height_above_mm": {"type": "number", "description": "enclosure: tallest component above the board (mm); "
                                                             "omitted: estimated from the footprints, or 15 without "
                                                             "a board"},
        "wall_mm": {"type": "number", "default": 2.0, "description": "enclosure: wall thickness (mm)"},
        "side": {"type": "string", "enum": ["top", "bottom", "front", "back", "left", "right", ""],
                 "default": "top", "description": "render: view side ('' = top)"}},
        "required": ["action"]}
    operations = PCB_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, pcb

        action = str(arguments.get("action") or "")
        if action in ("fab_check", "enclosure"):
            return await asyncio.to_thread(self._python_action, action, arguments, context)
        path = _path(arguments, context)
        cli, problem = _common_module._program(context, "kicad_cli", electronics_settings(context).kicad_cli)
        if not cli:
            raise ElectronicsError(problem)
        timeout = float(electronics_settings(context).process_timeout_s)
        readable, writable = [path.parent, *kicad_dirs()], kicad_dirs()

        async def run(kind: str, out: Path):
            return await _common_module._sandboxed(context, pcb.kicad_command(cli, kind, path, out, side=arguments.get("side")),
                                    readable, [*writable, out if out.is_dir() else out.parent],
                                    timeout, f"kicad-cli {kind} {path.name}")

        if action in ("erc", "drc"):
            report = _common_module._output(context, f"{path.stem}_{action}", ".json")
            result = await run(action, report)
            if not report.is_file():
                return ToolResult.failure(f"kicad-cli {action} failed: " + truncate(result.output.strip(), 2000))
            parsed = pcb.parse_report(report.read_text(encoding="utf-8"))
            return ToolResult(_json({"report": str(report), **parsed}), files=[report])
        if action in ("gerbers", "drill", "package"):
            folder = _output_dir(context, f"{path.stem}_fab")
            outputs = []
            for kind in (("gerbers", "drill") if action == "package" else (action,)):
                result = await run(kind, folder)
                if result.code != 0:
                    return ToolResult.failure(f"kicad-cli {kind} failed: " + truncate(result.output.strip(), 2000))
            outputs = sorted(p for p in folder.iterdir() if p.is_file())
            files = []
            if action == "package":
                archive = _common_module._output(context, f"{path.stem}_fab", ".zip")
                with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
                    for item in outputs:
                        handle.write(item, item.name)
                files.append(archive)
            return ToolResult(_json({"folder": str(folder), "files": [p.name for p in outputs],
                                     **({"zip": str(files[0])} if files else {}),
                                     "next": "check the layers in a Gerber viewer (inspect_file reads them) before "
                                             "ordering"}), files=files)
        suffix = {"pos": ".csv", "step": ".step", "render": ".png", "bom": ".csv", "schematic_pdf": ".pdf"}.get(action)
        if suffix is None:
            raise ElectronicsError("unknown action")
        target = _common_module._output(context, f"{path.stem}_{action}", suffix)
        result = await run(action, target)
        if not target.is_file():
            hint = " (pcb render needs KiCad 9 or later)" if action == "render" else ""
            return ToolResult.failure(f"kicad-cli {action} failed{hint}: " + truncate(result.output.strip(), 2000))
        return ToolResult(_json({"written": str(target)}), files=[target])

    def _python_action(self, action: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.cad import kicad
        from engine.domains.engineering.electronics import ElectronicsError, pcb
        from engine.formats.mesh3d.scene import write_stl

        board = None
        if arguments.get("path"):
            doc = kicad.load(_path(arguments, context))
            if doc.kind != "pcb":
                raise ElectronicsError("a KiCad board (.kicad_pcb) is needed")
            board = kicad.read_board(doc)
        if action == "fab_check":
            if board is None:
                raise ElectronicsError("path: the .kicad_pcb")
            return ToolResult(_json(pcb.fab_check(board, dict(arguments.get("fab_rules") or {}))))
        if board is not None:
            width, depth = pcb.board_size(board)
            holes = pcb.mounting_holes(board)
            height = float(arguments.get("height_above_mm") or pcb.tallest_component_guess(board))
        else:
            width, depth = float(arguments.get("width_mm") or 0), float(arguments.get("depth_mm") or 0)
            holes, height = [], float(arguments.get("height_above_mm") or 15)
        plan = pcb.enclosure_plan(width, depth, height, wall=float(arguments.get("wall_mm") or 2.0), holes=holes)
        stem = Path(str(arguments.get("path") or "board")).stem + "_enclosure"
        stl = _common_module._output(context, stem, ".stl")
        write_stl(pcb.enclosure_model(plan), stl)
        plan["stl"] = str(stl)
        plan["height_source"] = "given" if arguments.get("height_above_mm") else (
            "estimated from the footprints: give the tallest part's height" if board is not None else "default 15 mm")
        plan["next"] = "check it with fab_model check and print it (Digital Fabrication agent for slicing)"
        return ToolResult(_json(plan), files=[stl])
