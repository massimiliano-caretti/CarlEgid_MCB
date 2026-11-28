"""The NavalFilesTool tool."""

from __future__ import annotations

import asyncio
from typing import Any


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.engineering.naval import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.naval.tools.common import _errors, _hull, _input_path, _loaded_hull, _q, _result


# --------------------------------------------------------------------------- #
# naval_files
# --------------------------------------------------------------------------- #

def _lines_entities(plan: dict, length: float) -> list[dict]:
    """create_dxf entities (mm) of the lines plan: profile at the origin, half-breadth plan below, body plan to the
    right of the profile (aft sections on the left of its centreline, forward ones on the right)."""
    mm = 1000.0
    sheer_z = plan["sheer"][0][1] if plan["sheer"] else 0.0
    widest = max((p[1] for w in plan["waterlines"] for p in w["points"]), default=1.0)
    below = -(widest + 0.2 * sheer_z + 0.5) * mm
    body_x = (length + 2 * widest + 1.0) * mm
    middle = (plan["sheer"][0][0] + plan["sheer"][-1][0]) / 2 if plan["sheer"] else 0.0
    entities: list[dict] = []

    def polyline(points, layer):
        if len(points) >= 2:
            entities.append({"type": "polyline", "points": [[round(x, 2), round(y, 2)] for x, y in points],
                             "closed": False, "layer": layer})

    for buttock in plan["buttocks"]:
        polyline([(p[0] * mm, p[1] * mm) for p in buttock["points"]], "BUTTOCKS")
    polyline([(p[0] * mm, p[1] * mm) for p in plan["keel"]], "PROFILE")
    polyline([(p[0] * mm, p[1] * mm) for p in plan["sheer"]], "PROFILE")
    for waterline in plan["waterlines"]:
        polyline([(p[0] * mm, below + p[1] * mm) for p in waterline["points"]], "WATERLINES")
    entities.append({"type": "line", "start": [plan["sheer"][0][0] * mm, below],
                     "end": [plan["sheer"][-1][0] * mm, below], "layer": "CENTRELINE"})
    for section in plan["sections"]:
        side = 1 if section["x"] >= middle else -1
        polyline([(body_x + side * p[0] * mm, p[1] * mm) for p in section["points"]], "SECTIONS")
    entities.append({"type": "line", "start": [body_x, 0], "end": [body_x, sheer_z * mm], "layer": "CENTRELINE"})
    for at, text in (([0, sheer_z * mm + 150], "PROFILE"), ([0, below - 300], "HALF-BREADTH PLAN"),
                     ([body_x - widest * mm, sheer_z * mm + 150], "BODY PLAN")):
        entities.append({"type": "text", "at": at, "height": max(30.0, length * mm / 120), "text": text,
                         "layer": "TEXT"})
    return entities


class NavalFilesTool(DomainTool):
    name = "naval_files"
    group = "documents"
    read_only = False                   # writes new DXF / SVG / CSV files in the chat's outputs folder
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Writes naval files as new files in the chat's outputs folder (an existing name gets a numbered suffix): "
        "lines = lines plan DXF (profile, half-breadth and body plan, mm) + offsets CSV + preview; offsets = the "
        "offsets table CSV; plates = curved panels developed flat (twist checked) and / or flat parts, nested on "
        "sheets: one DXF per sheet (closed CUT outlines checked) + a true-scale SVG, for CNC cutting (the Digital "
        "Fabrication agent's CAM). The hull comes from args.hull as in naval_compute or an offsets CSV as `path`. "
        "Numbers alone: naval_compute; charts: naval_plot. Each operation's arguments: find_tools "
        "'naval_files <operation>'.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": ["lines", "offsets", "plates"], "description": "What to write"},
        "args": {"type": "object", "description": "The operation's arguments (hull, panels, parts, sheet size)"},
        "path": {"type": "string", "description": "Offsets CSV of the hull (lines, offsets)"},
        "filename": {"type": "string", "description": "File name without extension (naval_<operation> when "
                                                      "absent)"}}, "required": ["operation"]}
    operations = tool_specs.FILES_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Naval architecture files ({operation}) in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.mechanics import units
        from engine.domains.engineering.naval import develop, hull as hulls
        from engine.formats.scientific_files.plot import unique_output
        from engine.tools.formats.cad import CreateDxfTool

        operation = str(arguments.get("operation") or "").strip().lower()
        args = dict(arguments.get("args") if isinstance(arguments.get("args"), dict) else {})
        stem = str(arguments.get("filename") or f"naval_{operation}")
        outputs = context.workspace / "outputs"
        await context.status(msg("Naval architecture: writing {operation}", operation=operation))
        try:
            loaded = await asyncio.to_thread(_loaded_hull, _input_path(arguments, context), args)
            with units.recording() as inputs:
                if operation in ("lines", "offsets"):
                    hull = _hull(args, loaded)
                    target = unique_output(outputs, f"{stem}_offsets" if operation == "lines" else stem, ".csv")
                    target.write_text(hulls.write_offsets_csv(hull), encoding="utf-8")
                    files = [target]
                    data: dict[str, Any] = {"hull": hull.summary(), "offsets_csv": str(target)}
                    if operation == "lines":
                        plan = hulls.lines_plan(hull, args.get("buttocks"), args.get("waterlines"))
                        written = await CreateDxfTool().run({
                            "entities": _lines_entities(plan, hull.length), "units": "mm", "version": "R2000",
                            "layers": {"SECTIONS": {"color": 1}, "WATERLINES": {"color": 3}, "BUTTOCKS": {"color": 5},
                                       "PROFILE": {"color": 7}, "CENTRELINE": {"color": 8}, "TEXT": {"color": 7}},
                            "check_layers": ["PROFILE"], "filename": stem}, context)
                        if not written.ok:
                            return written
                        files += list(written.files)
                        data["dxf"] = written.output.splitlines()[0]
                elif operation == "plates":
                    parts = [dict(p) for p in args.get("parts") or []]
                    developed = []
                    for panel in args.get("panels") or []:
                        flat = develop.develop(panel.get("edge_a"), panel.get("edge_b"),
                                               int(panel.get("points") or 40), str(panel.get("name") or "panel"),
                                               str(panel.get("pairing") or "arc"))
                        developed.append({k: v for k, v in flat.items() if k != "outline_m"})
                        parts.append({"name": flat["name"], "outline": flat["outline_m"],
                                      "count": panel.get("count")})
                    if not parts:
                        raise ValueError("give panels (3D edges to develop) and / or parts (flat outlines)")
                    width = _q(args, "sheet_width", "length", True)
                    height = _q(args, "sheet_height", "length", True)
                    gap = _q(args, "gap", "length", False, "5 mm")
                    nested = develop.nest(parts, width, height, gap)
                    files = []
                    for sheet in nested["sheets"]:
                        name = f"{stem}_sheet{sheet['index']}"
                        written = await CreateDxfTool().run({
                            "entities": develop.dxf_entities(sheet, nested["sheet_size_m"]), "units": "mm",
                            "version": "R12", "layers": {"CUT": {"color": 1}, "TEXT": {"color": 3},
                                                         "SHEET": {"color": 8}},
                            "check_layers": ["CUT"], "require_closed": True, "filename": name}, context)
                        if not written.ok:
                            return written
                        files += list(written.files)
                        target = unique_output(outputs, f"{name}_cut", ".svg")
                        target.write_text(develop.svg(sheet, nested["sheet_size_m"]), encoding="utf-8")
                        files.append(target)
                    data = {"developed": developed, "sheet_count": nested["sheet_count"],
                            "material_use": nested["material_use"], "method": nested["method"],
                            "placements": [{"sheet": s["index"], "parts": [{k: p[k] for k in
                                                                            ("name", "rotation_deg", "at_m")}
                                                                           for p in s["parts"]]}
                                           for s in nested["sheets"]]}
                else:
                    return ToolResult.failure("operation: lines, offsets or plates")
        except _errors() as exc:
            return ToolResult.failure(f"not written: {exc}")
        return _result(f"naval files {operation}", data, list(inputs), files)
