"""The FabCamTool tool."""

from __future__ import annotations


from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.engineering.fabrication.tools.common import (
    _FabTool,
    _gcode_machine,
    _json,
    _machine,
    _output,
    _path,
    _picture,
    _require,
    fabrication_settings,
)


# --------------------------------------------------------------------------- #
# fab_cam
# --------------------------------------------------------------------------- #

def _n(text: str, **extra) -> dict:
    return {"type": "number", "description": text, **extra}


CAM_PROPERTIES: dict = {
    "path": {"type": "string", "description": "The 2D drawing: DXF or SVG (workspace-relative or absolute path)"},
    "operation": {"type": "string", "enum": ["profile", "pocket", "drill", "engrave", "laser"],
                  "description": "The toolpath to generate (each operation's arguments: find_tools 'fab_cam "
                                 "<operation>')"},
    "machine": {"type": "string", "description": "Name of a CNC / laser declared with fab_workshop (controller, "
                "spindle range, rigidity, maximum feed, travel); omitted: the only declared machine of that kind"},
    "post": {"type": "string",
             "description": "G-code dialect: grbl, fluidnc, linuxcnc, mach3 or marlin; omitted or any other value: "
                            "the declared machine's controller if it is one of these, else the "
                            "fabrication.default_post setting"},
    "material": {"type": "string", "description": "Stock material (plywood, MDF, aluminium...): feeds and speeds "
                 "computed from it unless feed and rpm are given"},
    "tool_diameter": _n("Cutter diameter, mm", default=3.175),
    "flutes": {"type": "integer", "default": 2, "description": "Number of flutes (for the computed feeds)"},
    "depth": _n("Cut depth below the stock top, mm (positive); omitted: 0.5 for engrave, 3.0 otherwise"),
    "stepdown": _n("Depth per pass, mm; omitted: computed from the material, or half the tool diameter with "
                   "feed + rpm"),
    "stepover": _n("Pocket stepover as a fraction of the tool diameter (0.4 = 40%); omitted: computed from the "
                   "material, or 0.4 with feed + rpm"),
    "feed": _n("Cutting feed, mm/min (with rpm: the computed feeds are skipped; laser: 1000 when omitted)"),
    "plunge": _n("Plunge feed, mm/min, used with feed + rpm (omitted: 30% of the feed)"),
    "rpm": _n("Spindle speed, rpm (with feed)"),
    "side": {"type": "string", "default": "auto",
             "description": "Profile side: auto (outer outlines outside, holes inside), outside, inside or on "
                            "(ignored by the other operations)"},
    "safe_z": _n("Safe height for travel above the stock top, mm", default=5.0),
    "tabs": {"type": "integer", "default": 0, "description": "Holding tabs per outline of a profile"},
    "tab_width": _n("Tab width, mm", default=6.0),
    "tab_height": _n("Tab height above the final depth, mm", default=1.0),
    "stock_thickness_mm": _n("Stock thickness, mm: the check reports cuts deeper than the stock"),
    "drill_max_diameter": _n("Drill only circles up to this diameter, mm (0: every full circle)", default=0.0),
    "peck": _n("Peck depth, mm (0: one plunge)", default=0.0),
    "laser_power": _n("Laser power as a fraction 0-1 of full power; values outside are clamped to 0-1 (80 "
                      "means full power, not 80%)", default=0.8),
    "passes": {"type": "integer", "default": 1, "description": "Laser passes"},
    "layers": {"type": "array", "items": {"type": "string"},
               "description": "DXF layers to use (omitted: every layer; ignored for SVG)"},
    "unit_mm": _n("Millimetres per drawing unit, overriding the units the file states (DXF $INSUNITS, SVG size)"),
}
_COMMON = ("machine", "post", "layers", "unit_mm", "safe_z", "stock_thickness_mm")
_MILL = ("material", "tool_diameter", "flutes", "depth", "stepdown", "feed", "plunge", "rpm")


def _cam_spec(summary: str, *names: str, side_enum: tuple[str, ...] = ()) -> OperationSpec:
    properties = {name: CAM_PROPERTIES[name] for name in (*_COMMON, *names)}
    if side_enum:                                   # a profile refuses any other side (cam.toolpath)
        properties["side"] = {**properties["side"], "enum": list(side_enum)}
    return OperationSpec(summary, obj(properties))


CAM_SPECS = {
    "profile": _cam_spec("Cut along closed outlines (outside / inside / on), down to depth by stepdown, optional tabs "
                         "on through cuts", *_MILL, "side", "tabs", "tab_width", "tab_height",
                         side_enum=("auto", "outside", "inside", "on")),
    "pocket": _cam_spec("Clear the inside of closed outlines by stepover offsets, level by level (islands need "
                        "shapely)", *_MILL, "stepover"),
    "drill": _cam_spec("Drill the centres of full circles (pecks with retracts)",
                       *(name for name in _MILL if name != "stepdown"), "drill_max_diameter", "peck"),
    "engrave": _cam_spec("Follow every outline at depth (0.5 mm when omitted)", *_MILL),
    "laser": _cam_spec("Follow every outline with the laser on, off on travels", "feed", "laser_power", "passes"),
}


class FabCamTool(_FabTool):
    name = "fab_cam"
    group = "documents"
    path_scope = "file_read"
    description = ("2.5D CAM from a 2D drawing (DXF or SVG, converted to mm): profile (outside / inside / on, "
                   "holding tabs), pocket, drill (full circles), engrave or laser. Feeds and speeds come from the "
                   "stock material (as fab_compute feeds_speeds) unless feed and rpm are given. Writes the G-code for "
                   "the controller (grbl, fluidnc, linuxcnc, mach3, marlin) and a toolpath picture to the chat's "
                   "outputs, after checking it as fab_gcode does (rapids into the stock, depth past the stock, "
                   "travel past the machine); the result lists problems and the setup steps before cutting. Tool "
                   "offsets use shapely when installed (availability: doctor / capability discovery), else a "
                   "built-in offsetter that refuses outlines it cannot offset safely. Nothing is sent to a machine; "
                   "3D (STEP / STL) machining is out of scope. Each operation's arguments: find_tools 'fab_cam "
                   "<operation>'.")
    input_schema = {"type": "object", "properties": CAM_PROPERTIES, "required": ["path", "operation"]}
    operation_key = "operation"
    operations = CAM_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, cam, feeds, gcode, posts

        path = _path(arguments, context)
        operation = str(arguments.get("operation") or "")
        laser = operation == "laser"
        declared = _machine(context, str(arguments.get("machine") or ""), "laser" if laser else "cnc") or {}
        post = str(arguments.get("post") or declared.get("controller") or fabrication_settings(context).default_post)
        if post not in posts.POSTS:
            post = fabrication_settings(context).default_post
        geometry = cam.read_geometry(path, list(arguments.get("layers") or []) or None,
                                     float(arguments["unit_mm"]) if arguments.get("unit_mm") else None)
        diameter = float(arguments.get("tool_diameter") or 3.175)
        depth = float(arguments.get("depth") or (0.5 if operation == "engrave" else 3.0))
        job = cam.Job(operation=operation, tool_diameter=diameter, depth=depth,
                      side=str(arguments.get("side") or "auto"), safe_z=float(arguments.get("safe_z") or 5.0),
                      tabs=int(arguments.get("tabs") or 0), tab_width=float(arguments.get("tab_width") or 6.0),
                      tab_height=float(arguments.get("tab_height") or 1.0),
                      drill_max_diameter=float(arguments.get("drill_max_diameter") or 0.0),
                      peck=float(arguments.get("peck") or 0.0),
                      laser_power=float(arguments.get("laser_power") or 0.8), passes=int(arguments.get("passes") or 1))
        computed = None
        if laser:
            job.feed = float(arguments.get("feed") or 1000.0)
        elif arguments.get("feed") and arguments.get("rpm"):
            job.feed, job.rpm = float(arguments["feed"]), float(arguments["rpm"])
            job.plunge = float(arguments.get("plunge") or job.feed * 0.3)
            job.stepdown = float(arguments.get("stepdown") or diameter * 0.5)
            job.stepover = float(arguments.get("stepover") or 0.4)
        else:
            material = str(arguments.get("material") or "")
            if not material:
                raise FabricationError("give the stock material (feeds computed) or feed + rpm")
            computed = feeds.compute(
                material, diameter, int(arguments.get("flutes") or 2), rigidity=str(declared.get("rigidity") or "medium"),
                style="slot" if operation in ("profile", "engrave") else "pocket",
                spindle_min=float(declared.get("spindle_min_rpm") or 0.0),
                spindle_max=float(declared.get("spindle_max_rpm") or 24000.0),
                max_feed=float(declared["max_feed_mm_min"]) if declared.get("max_feed_mm_min") else None)
            job.feed, job.rpm, job.plunge = computed["feed_mm_min"], computed["spindle_rpm"], computed["plunge_mm_min"]
            job.stepdown = float(arguments.get("stepdown") or max(0.1, computed["stepdown_mm"]))
            job.stepover = float(arguments.get("stepover") or min(0.9, computed["stepover_pct"] / 100))
        if arguments.get("stepdown"):
            job.stepdown = float(arguments["stepdown"])
        try:
            operations, summary = cam.toolpath(geometry, job)
        except FabricationError as exc:
            if "SHAPELY_NEEDED" in str(exc):
                problem = _require(context, ["shapely"])
                raise FabricationError(str(exc).replace("SHAPELY_NEEDED", problem or "install shapely")) from exc
            raise
        code = posts.write(operations, post, f"CarlEgid {operation} of {path.name}", laser=laser, safe_z=job.safe_z)
        machine = _gcode_machine(declared, {"kind": "laser" if laser else "cnc",
                                            "stock_thickness_mm": arguments.get("stock_thickness_mm")})
        check = gcode.analyse(code.splitlines(), machine)
        suffix = ".gcode" if post in ("marlin",) else (".ngc" if post == "linuxcnc" else ".nc")
        target = _output(context, f"{path.stem}_{operation}", suffix)
        target.write_text(code, encoding="utf-8")
        files = [target]
        picture = _picture(context, cam.segments_of(operations, job.safe_z), f"{path.stem}_{operation}")
        if picture:
            files.append(picture)
        result = {"written": str(target), "post": post, "plan": summary,
                  "job": {"tool_diameter_mm": diameter, "depth_mm": depth, "stepdown_mm": job.stepdown,
                          "feed_mm_min": job.feed, "plunge_mm_min": job.plunge,
                          "spindle_rpm": None if laser else job.rpm},
                  "check": {"time": gcode.duration(check.time_s), "problems": check.problems,
                            "warnings": check.warnings, "extents_mm": check.as_dict().get("work_extents_mm")},
                  "before_cutting": "zero X/Y at the drawing origin and Z on the TOP of the stock, clamp the stock, "
                                    "run it in the air first (Z raised), eye / ear protection, dust extraction, hand "
                                    "near the e-stop" if not laser else
                                    "laser goggles for the laser's wavelength, air assist, fume extraction, never "
                                    "leave it unattended, a fire extinguisher at hand"}
        if computed:
            result["feeds_speeds"] = {k: computed[k] for k in ("spindle_rpm", "feed_mm_min", "plunge_mm_min",
                                                               "chip_load_mm_tooth", "notes")}
        return ToolResult(_json(result), files=files)
