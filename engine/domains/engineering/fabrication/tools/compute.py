"""The FabComputeTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.fabrication.tools.common import _FabTool, _json, _machine, fabrication_settings
from engine.domains.engineering.fabrication.tools.compute_specs import (
    ACTION_SPECS,
    COMPUTE_ACTIONS,
    FITS,
    INPUT_SCHEMA,
)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# fab_compute
# --------------------------------------------------------------------------- #

class FabComputeTool(_FabTool):
    name = "fab_compute"
    group = "general"
    read_only = True
    description = ("Fabrication numbers computed by CarlEgid's code (deterministic formulas on reference tables of "
                   "starting ranges, not measurements) for 3D printing, CNC and laser: material data, feeds and "
                   "speeds, laser settings, print / job cost, plastic estimate of a mesh, filament mass / length, "
                   "calibration (e-steps, rotation_distance, axis steps, flow, pressure advance, tower bands, "
                   "shrinkage, resin exposure), split plan of a model larger than the bed, printed fit clearances. "
                   "Use it instead of giving such numbers from memory; a G-code file: fab_gcode; a mesh: fab_model. "
                   "Arguments are flat, next to action (each action's list and defaults: find_tools 'fab_compute "
                   "<action>'). A machine declared with fab_workshop supplies spindle range, rigidity, power and "
                   "build volume; costs use the configured currency and electricity price. Reads the workshop data, "
                   "writes nothing, offline.")
    input_schema = INPUT_SCHEMA
    operation_key = "action"
    operations = ACTION_SPECS
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, calibration, costs, feeds, materials, printability

        action = str(arguments.get("action") or "")
        a = arguments
        settings = fabrication_settings(context)
        declared = _machine(context, str(a.get("machine") or ""))

        def number(key: str, default=None):
            value = a.get(key, default)
            return float(value) if value is not None else None

        if action == "material":
            result = materials.describe(str(a.get("material") or ""))
        elif action == "materials":
            result = materials.catalogue()
        elif action == "feeds_speeds":
            declared = declared or _machine(context, kind="cnc") or {}
            result = feeds.compute(
                str(a.get("material") or ""), number("tool_diameter", 3.175), int(a.get("flutes") or 2),
                tool_material=str(a.get("tool_material") or "carbide"),
                rigidity=str(a.get("rigidity") or declared.get("rigidity") or "medium"),
                style=str(a.get("style") or "pocket"),
                spindle_min=float(declared.get("spindle_min_rpm") or 0.0),
                spindle_max=float(declared.get("spindle_max_rpm") or 24000.0),
                max_feed=float(declared["max_feed_mm_min"]) if declared.get("max_feed_mm_min") else None,
                spindle_power_w=float(declared["spindle_power_w"]) if declared.get("spindle_power_w") else None,
                stepdown=number("stepdown"), stepover=number("stepover"))
            if declared.get("name"):
                result["machine"]["declared"] = declared["name"]
        elif action == "laser_settings":
            declared = declared or _machine(context, kind="laser") or {}
            power = number("power_w") or float(declared.get("laser_power_w") or 0)
            result = feeds.laser(power, str(a.get("material") or ""), number("thickness_mm", 3.0),
                                 str(a.get("operation") or "cut"))
        elif action in ("print_cost", "job_cost"):
            declared = declared or {}
            power = number("power_w") or (float(declared["power_w"]) if declared.get("power_w") else None)
            price_kwh = number("price_kwh")
            if price_kwh is None and settings.electricity_price_kwh > 0:
                price_kwh = float(settings.electricity_price_kwh)
            if action == "job_cost":
                result = costs.job_cost(hours=number("hours", 0.0), material_cost=number("material_cost"),
                                        power_w=power, price_kwh=price_kwh,
                                        machine_per_hour=number("machine_per_hour"),
                                        failure_rate=number("failure_rate", 0.0), currency=settings.currency)
            else:
                result = costs.print_cost(
                    kind=str(a.get("kind") or "fdm"), hours=number("hours", 0.0), length_mm=number("length_mm"),
                    mass_g=number("mass_g"), volume_ml=number("volume_ml"),
                    material=str(a.get("material") or ("standard" if a.get("kind") == "resin" else "PLA")),
                    diameter_mm=number("diameter_mm", 1.75), price_per_kg=number("price_per_kg"),
                    price_per_l=number("price_per_l"), power_w=power, price_kwh=price_kwh,
                    machine_per_hour=number("machine_per_hour"), failure_rate=number("failure_rate", 0.0),
                    waste_pct=number("waste_pct", 0.0), currency=settings.currency)
        elif action == "mesh_estimate":
            result = costs.mesh_print_estimate(number("volume_mm3", 0.0), number("area_mm2", 0.0),
                                               wall_mm=number("wall_mm", 1.2), infill=number("infill", 0.15))
        elif action == "filament_mass":
            density = materials.density(str(a.get("material") or "PLA"))
            if a.get("length_mm") is not None:
                mass = costs.filament_mass_g(number("length_mm"), number("diameter_mm", 1.75), density)
                result = {"mass_g": round(mass, 2), "length_mm": a["length_mm"], "density": density}
            else:
                length = costs.filament_length_mm(number("mass_g", 0.0), number("diameter_mm", 1.75), density)
                result = {"length_m": round(length / 1000, 3), "mass_g": a.get("mass_g"), "density": density}
        elif action == "esteps":
            result = calibration.esteps(number("current"), number("requested_mm", 100.0), number("measured_mm"))
        elif action == "rotation_distance":
            result = calibration.rotation_distance(number("current"), number("requested_mm", 100.0),
                                                   number("measured_mm"))
        elif action == "axis_steps":
            result = calibration.axis_steps(number("current"), number("requested_mm"), number("measured_mm"))
        elif action == "flow":
            result = calibration.flow(number("current", 100.0), number("expected_mm"), number("measured_mm"))
        elif action == "pressure_advance":
            result = calibration.pressure_advance(number("start", 0.0), number("step"), number("height_mm"))
        elif action == "tower":
            result = calibration.tower(number("start"), number("step"), int(a.get("count") or 0),
                                       number("band_height_mm"), number("first_z_mm", 0.0))
        elif action == "tower_value":
            result = calibration.value_at_height(number("start"), number("step"), number("band_height_mm"),
                                                 number("height_mm"), number("first_z_mm", 0.0))
        elif action == "shrinkage":
            result = calibration.shrinkage([float(v) for v in a.get("nominal") or []],
                                           [float(v) for v in a.get("measured") or []], number("current", 100.0))
        elif action == "resin_exposure":
            result = calibration.resin_exposure([float(v) for v in a.get("times_s") or []],
                                                [bool(v) for v in a.get("passed") or []])
        elif action == "split_plan":
            declared = declared or _machine(context, kind=str(a.get("technology") or "fdm")) or {}
            services: SettingsView = context.services
            volume = declared.get("size_mm") or services.settings.model3d.build_volume_mm
            result = printability.split_plan([float(v) for v in a.get("size_mm") or []], tuple(volume))
        elif action == "fit":
            technology = str(a.get("technology") or "fdm")
            fit = str(a.get("fit") or "slide")
            nominal = number("diameter_mm")
            if not nominal or nominal <= 0:
                raise FabricationError("give the nominal diameter_mm of the shaft / pin")
            clearance = FITS[technology][fit]
            result = {"technology": technology, "fit": fit, "nominal_mm": nominal,
                      "clearance_per_side_mm": clearance, "hole_mm": round(nominal + 2 * clearance, 3),
                      "pin_if_hole_is_nominal_mm": round(nominal - 2 * clearance, 3),
                      "note": "typical clearances for a calibrated printer: print a fit test (a few holes from "
                              "-0.1 to +0.4 mm) once and keep the value that works; FDM holes print smaller in XY, "
                              "horizontal holes print oval (use a teardrop shape)"}
        else:
            raise FabricationError(f"action must be one of {', '.join(COMPUTE_ACTIONS)}")
        return ToolResult(_json(result))
