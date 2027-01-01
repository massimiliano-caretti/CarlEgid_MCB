"""The FabSliceTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.engineering.fabrication.tools.common import _json, _output, _path, _require
from engine.domains.engineering.fabrication.tools import common as _common_module   # patched names: read at call time
from engine.domains.engineering.fabrication.tools.gcode import FabGcodeTool
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# fab_slice
# --------------------------------------------------------------------------- #

PRUSA_OVERRIDES = {"layer_height": "--layer-height", "nozzle_temperature": "--temperature",
                   "bed_temperature": "--bed-temperature", "infill": "--fill-density",
                   "first_layer_temperature": "--first-layer-temperature"}
CURA_OVERRIDES = {"layer_height": "layer_height", "nozzle_temperature": "material_print_temperature",
                  "bed_temperature": "material_bed_temperature", "infill": "infill_sparse_density",
                  "first_layer_temperature": "material_print_temperature_layer_0"}


class FabSliceTool(DomainTool):
    name = "fab_slice"
    group = "documents"
    path_scope = "file_read"
    path_arguments = ("path", "profile")
    owner_only = True
    description = ("Slice a model (STL, 3MF, OBJ, AMF; STEP with PrusaSlicer) into G-code with a command-line "
                   "slicer when installed (PrusaSlicer / SuperSlicer, OrcaSlicer, Slic3r, CuraEngine: the "
                   "model3d.slicer setting or the first found; availability: doctor / capability discovery), with a "
                   "printer / material profile and overrides (layer height, temperatures, infill, supports; "
                   "OrcaSlicer takes none: listed as not applied), then analyse the G-code as fab_gcode does (time, "
                   "filament, cost, toolpath picture). The G-code goes to the chat's outputs. The slicer runs in the "
                   "task sandbox; where no isolation is available each run asks the user first, and a profile with "
                   "post-processing scripts is refused. Mesh checks / orientation first: fab_model; an existing "
                   "G-code: fab_gcode.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The model file (workspace-relative or absolute path)"},
        "profile": {"type": "string", "description": "Slicer profile file (.ini / .json / .def.json); omitted: "
                    "the model3d.slicer_config setting, else the slicer's built-in settings"},
        "machine": {"type": "string", "description": "Name of a machine declared with fab_workshop, used by the "
                    "G-code analysis (size, power for the cost)"},
        "layer_height": {"type": "number", "description": "Layer height, mm"},
        "nozzle_temperature": {"type": "number", "description": "Nozzle temperature, C"},
        "first_layer_temperature": {"type": "number", "description": "Nozzle temperature of the first layer, C"},
        "bed_temperature": {"type": "number", "description": "Bed temperature, C"},
        "infill": {"type": "number", "description": "Infill density, percent (20 = 20%)"},
        "supports": {"type": "boolean", "description": "Turn supports on (true) or off (false); omitted: the "
                     "profile's"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # no sandbox can isolate the slicer on this computer: every run asks (engine/security/guards/embedded_code.py)
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError
        from engine.formats.mesh3d.programs import find_slicer, finish_gcode, slicer_command, slicer_environment
        from engine.security.guards.embedded_code import refusal_reason

        try:
            path = _path(arguments, context)
            profile = _path(arguments, context, "profile", required=False)
        except (FabricationError, OSError) as exc:
            return ToolResult.failure(str(exc))
        if path.suffix.lower() not in (".stl", ".3mf", ".obj", ".amf", ".step", ".stp"):
            return ToolResult.failure("slicers read STL, 3MF, OBJ, AMF (PrusaSlicer also STEP)")
        services: SettingsView = context.services
        model3d = services.settings.model3d
        found = find_slicer(model3d.slicer)
        if not found:
            problem = _require(context, ["prusaslicer", "orcaslicer"])
            return ToolResult.failure(problem or "no slicer found")
        kind, executable = found
        config = str(profile) if profile else model3d.slicer_config
        refusal = refusal_reason("slicer_profile", context, path=config)   # post_process scripts without isolation
        if refusal:
            return ToolResult.failure(refusal)
        target = _output(context, path.stem, ".gcode")
        if kind == "orca":
            # OrcaSlicer names its G-code itself (plate_1.gcode...) in --outputdir: a new folder of its own, so the
            # file found afterwards is this run's and never one already in the outputs
            target = _output(context, f"{path.stem}_orca", "") / f"{path.stem}.gcode"
            target.parent.mkdir(parents=True)
        command = slicer_command(kind, executable, path, target, config)
        if isinstance(command, str):
            return ToolResult.failure(command)
        applied, ignored, extra = {}, [], []
        for key, flag in PRUSA_OVERRIDES.items():
            if arguments.get(key) is None:
                continue
            value = arguments[key]
            if kind in ("prusa", "slic3r"):
                extra += [flag, f"{value}%" if key == "infill" else str(value)]
                applied[key] = value
            elif kind == "cura":
                extra += ["-s", f"{CURA_OVERRIDES[key]}={value}"]
                applied[key] = value
            else:
                ignored.append(key)
        if arguments.get("supports") is not None:
            if kind in ("prusa", "slic3r"):
                extra += ["--support-material"] if arguments["supports"] else ["--no-support-material"]
                applied["supports"] = bool(arguments["supports"])
            elif kind == "cura":
                extra += ["-s", f"support_enable={'true' if arguments['supports'] else 'false'}"]
                applied["supports"] = bool(arguments["supports"])
            else:
                ignored.append("supports")
        # CuraEngine: global settings before the model (-l), never between -o and its path; PrusaSlicer: before the
        # model (the last argument)
        position = command.index("-l") if kind == "cura" else len(command) - 1
        command[position:position] = extra
        await context.status(msg("Slicing the model for printing"))
        # a snap's libraries and CuraEngine's definition / extruder folders (engine/formats/mesh3d/programs.py)
        env, folders = slicer_environment(kind, executable, config)
        readable = [path] + ([Path(config)] if config else []) + folders
        run = await _common_module._sandboxed(context, command, readable, [target.parent], float(model3d.slicer_timeout_s),
                                              f"slice {path.name}", **({"env": env} if env else {}))
        if kind == "orca":
            produced = next(iter(sorted(target.parent.glob("*.gcode"))), None)
        else:
            produced = target if target.is_file() else None
        if run.code != 0 or produced is None:
            return ToolResult.failure(f"the slicer failed: {truncate(run.output.strip(), 1500)}")
        # before the analysis: CuraEngine's ;TIME:6666 header would be read as the slicer's estimate (and the cost)
        warning = await asyncio.to_thread(finish_gcode, kind, produced)
        analysis = await FabGcodeTool().run({"path": str(produced), "machine": arguments.get("machine") or ""}, context)
        head = {"slicer": Path(executable).name, "profile": config or "the slicer's default (give your printer's "
                "profile)", "overrides": applied, "not_applied": ignored, "gcode": str(produced)}
        if warning:
            head["warning"] = warning
        return ToolResult(_json(head) + "\n" + analysis.output, files=[produced, *analysis.files], ok=analysis.ok)
