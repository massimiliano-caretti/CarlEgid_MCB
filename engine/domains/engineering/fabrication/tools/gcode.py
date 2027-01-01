"""The FabGcodeTool tool."""

from __future__ import annotations

import zipfile
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.fabrication.tools.common import (
    MAX_RESULT_CHARS,
    _FabTool,
    _agent,
    _gcode_machine,
    _json,
    _machine,
    _path,
    _picture,
    _require,
    fabrication_settings,
)
from engine.domains.engineering.fabrication.tools import common as _common_module   # patched names: read at call time


GCODE_SUFFIXES = (".gcode", ".gco", ".g", ".nc", ".ngc", ".tap", ".cnc", ".ufp")
RESIN_SUFFIXES = (".ctb", ".cbddlp", ".goo", ".photon", ".pwmx", ".pwma", ".pws", ".pw0", ".prz", ".sl1", ".sl1s",
                  ".jxs", ".zip")


# --------------------------------------------------------------------------- #
# fab_gcode
# --------------------------------------------------------------------------- #

def _ufp_gcode(path: Path, context: ToolContext) -> Path:
    """The G-code inside an Ultimaker .ufp package, extracted into the chat's scratch folder."""
    from engine.coding.workspace.scratch import scratch_dir
    from engine.domains.engineering.fabrication import FabricationError

    try:
        with zipfile.ZipFile(path) as archive:
            name = next((n for n in archive.namelist() if n.lower().endswith(".gcode")), None)
            if name is None:
                raise FabricationError(f"{path.name} holds no G-code")
            info = archive.getinfo(name)
            if info.file_size > 1024 * 1024 * 1024:
                raise FabricationError("the G-code inside the package is too large")
            target = scratch_dir(context) / f"{path.stem}_ufp.gcode"
            with archive.open(name) as source, target.open("wb") as out:
                while chunk := source.read(1 << 20):
                    out.write(chunk)
            return target
    except zipfile.BadZipFile as exc:
        raise FabricationError(f"{path.name} is not a valid .ufp package") from exc


class FabGcodeTool(_FabTool):
    name = "fab_gcode"
    group = "files"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Analyse a G-code file of a 3D printer, CNC or laser (.gcode .gco .g .nc .ngc .tap .cnc, the "
                   "G-code inside a .ufp package): time estimated by CarlEgid's code with a firmware-style planner "
                   "(junction deviation, trapezoid moves; the slicer's own estimate shown when present), filament "
                   "and print cost, layers, extents, temperatures, and safety checks (CNC rapids into the stock, "
                   "cuts with the spindle off, depth past the stock, travel past the machine; extrusion off the bed; "
                   "laser left on). Writes a toolpath picture (PNG) to the chat's outputs; the source is not "
                   "changed. Resin slices (.ctb .goo .photon .pwmx .sl1...) are read with UVtools when installed "
                   "(availability: doctor / capability discovery); Prusa binary .bgcode is refused. To slice a mesh "
                   "use fab_slice; for numbers without a file fab_compute.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The G-code or resin file (workspace-relative or absolute path)"},
        "machine": {"type": "string", "description": "Name of a machine declared with fab_workshop (size, "
                    "acceleration, rapid rate, power for the energy cost); omitted: the only declared machine of the "
                    "given kind"},
        "kind": {"type": "string", "enum": ["fdm", "cnc", "laser"],
                 "description": "Machine kind; omitted: detected from the file (E words: fdm; spindle words: cnc / "
                                "laser)"},
        "accel_mm_s2": {"type": "number", "description": "Acceleration for the time estimate, mm/s2 (overrides the "
                        "declared machine's)"},
        "rapid_mm_min": {"type": "number", "description": "CNC rapid (G0) rate, mm/min (overrides the declared "
                         "machine's)"},
        "machine_size_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3,
                            "description": "Machine travel / bed size [x, y, z], mm (overrides the declared "
                                           "machine's; values after the third ignored)"},
        "stock_thickness_mm": {"type": "number", "description": "CNC stock thickness, mm (checks cuts deeper than "
                               "the stock, with Z0 on its top)"},
        "material": {"type": "string", "description": "Filament name for the mass and cost; omitted: the file's "
                     "filament type, else PLA"},
        "price_per_kg": {"type": "number", "description": "Filament price per kg, in the configured currency"},
        "price_kwh": {"type": "number", "description": "Electricity price per kWh; omitted: the "
                      "fabrication.electricity_price_kwh setting"},
        "picture": {"type": "boolean", "default": True, "description": "Write the toolpath picture"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError

        try:
            path = _path(arguments, context)
        except (FabricationError, OSError) as exc:
            return ToolResult.failure(str(exc))
        suffix = path.suffix.lower()
        if suffix in RESIN_SUFFIXES and (suffix != ".zip" or not _is_ufp_like(path)):
            return await self._resin(path, context)
        return await super().run(arguments, context)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, costs, gcode, materials

        path = _path(arguments, context)
        suffix = path.suffix.lower()
        if suffix == ".bgcode":
            raise FabricationError("Prusa binary G-code (.bgcode): export plain G-code from PrusaSlicer (Printer "
                                   "settings > General > Binary G-code off) to analyse it here")
        if suffix not in GCODE_SUFFIXES and suffix != ".zip":
            raise FabricationError(f"fab_gcode reads {', '.join(GCODE_SUFFIXES)} and resin files")
        source = _ufp_gcode(path, context) if suffix in (".ufp", ".zip") else path
        declared = _machine(context, str(arguments.get("machine") or ""), str(arguments.get("kind") or ""))
        machine = _gcode_machine(declared, arguments)
        segments: list = []
        report = gcode.analyse(source, machine, segments=segments)
        result = report.as_dict()
        if declared:
            result["machine"] = declared.get("name")
        if report.kind == "fdm" and report.extruded_mm:
            settings = fabrication_settings(context)
            material = str(arguments.get("material") or report.filament_type or "PLA")
            try:
                materials.density(material)
            except FabricationError:
                result["material_note"] = f"'{material}' not in the table: PLA density used"
                material = "PLA"
            price_kwh = arguments.get("price_kwh")
            if price_kwh is None and settings.electricity_price_kwh > 0:
                price_kwh = settings.electricity_price_kwh
            hours = (report.slicer_time_s or report.time_s) / 3600
            result["cost"] = costs.print_cost(
                hours=hours, length_mm=report.extruded_mm, material=material, diameter_mm=report.filament_diameter,
                price_per_kg=arguments.get("price_per_kg"), power_w=(declared or {}).get("power_w"),
                price_kwh=price_kwh, currency=settings.currency)
        files = []
        if arguments.get("picture", True):
            picture = _picture(context, segments, path.stem)
            if picture:
                files.append(picture)
                result["picture"] = str(picture)
        return ToolResult(_json(result), files=files)

    async def _resin(self, path: Path, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies

        settings = fabrication_settings(context)
        program = settings.uvtools if settings.uvtools and Path(settings.uvtools).is_file() else ""
        if not program:
            problem = _require(context, ["uvtools"])
            if problem:
                return ToolResult.failure(problem)
            dep = next(d for d in _agent().dependencies if d.key == "uvtools")
            program = dependencies._program(dep.target)
        if not program:
            return ToolResult.failure("UVtoolsCmd not found")
        run = await _common_module._sandboxed(context, [program, "print-properties", str(path)], [path], [],
                               float(settings.process_timeout_s), f"UVtools {path.name}")
        if run.code != 0:
            return ToolResult.failure(f"UVtools could not read {path.name}: {truncate(run.output.strip(), 1500)}")
        return ToolResult(truncate(f"Resin file {path.name} read by UVtools:\n{run.output.strip()}",
                                   MAX_RESULT_CHARS))


def _is_ufp_like(path: Path) -> bool:
    """A .zip that holds G-code is analysed as G-code; any other .zip is a resin package (UVtools)."""
    try:
        with zipfile.ZipFile(path) as archive:
            return any(n.lower().endswith(".gcode") for n in archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return False
