"""
Schema and operation catalogue of fab_compute (tools/compute.py): a FLAT tool (the arguments are first-level
properties next to `action`). PROPERTIES is the model-facing input schema; ACTION_SPECS names, per action, the
properties it reads, the ones it requires and the defaults the code applies for that action (an action-specific
default lives in the catalogue only, since the same property has another default, or none, elsewhere).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec

COMPUTE_ACTIONS = ("material", "materials", "feeds_speeds", "laser_settings", "print_cost", "job_cost",
                   "mesh_estimate", "filament_mass", "esteps", "rotation_distance", "axis_steps", "flow",
                   "pressure_advance", "tower", "tower_value", "shrinkage", "resin_exposure", "split_plan", "fit")
# radial clearance per side of printed fits (mm): FDM 0.4 mm nozzle / resin MSLA
FITS = {"fdm": {"press": 0.05, "tight": 0.1, "slide": 0.2, "loose": 0.35},
        "resin": {"press": 0.02, "tight": 0.05, "slide": 0.1, "loose": 0.2}}


def _num(text: str) -> dict:
    return {"type": "number", "description": text}


def _numbers(text: str) -> dict:
    return {"type": "array", "items": {"type": "number"}, "description": text}


PROPERTIES: dict = {
    "action": {"type": "string", "enum": list(COMPUTE_ACTIONS),
               "description": "The computation (each action's arguments: find_tools 'fab_compute <action>')"},
    "material": {"type": "string", "description": "Material name: filament (PLA, PETG...), resin (standard, "
                 "tough...) or CNC stock (plywood, MDF, aluminium...); action=materials lists them"},
    "machine": {"type": "string", "description": "Machine declared with fab_workshop; omitted: the only declared one "
                "of the needed kind"},
    "tool_diameter": {"type": "number", "exclusiveMinimum": 0, "maximum": 100, "description": "Cutter diameter, mm"},
    "flutes": {"type": "integer", "maximum": 12, "description": "Number of flutes (1-12; 0: 2)"},
    "tool_material": {"type": "string", "description": "Cutter material: carbide, or hss / hss-co / hsse (40% of the "
                      "carbide cutting speed)"},
    "rigidity": {"type": "string", "enum": ["light", "medium", "rigid"],
                 "description": "Machine rigidity (light: desktop 3018-style, medium: hobby router, rigid: steel "
                                "mill); omitted: the declared machine's, else medium"},
    "style": {"type": "string", "enum": ["slot", "adaptive", "finish", "pocket"], "description": "Cutting style"},
    "stepdown": _num("Axial depth of cut ap, mm (omitted: from the material's ratio)"),
    "stepover": _num("Radial engagement ae, mm (omitted: from the material's ratio)"),
    "power_w": _num("Power, W: laser optical power (laser_settings) or average machine draw (print_cost / job_cost); "
                    "omitted: the declared machine's"),
    "thickness_mm": _num("Sheet thickness, mm"),
    "operation": {"type": "string", "description": "Laser operation: cut or engrave (any other value: cut)"},
    "kind": {"type": "string", "description": "print_cost: fdm (filament) or resin (any other value: fdm)"},
    "hours": _num("Machine time, hours"),
    "length_mm": _num("Filament length, mm (e.g. from fab_gcode)"),
    "mass_g": _num("Filament mass, g"),
    "volume_ml": _num("Resin volume, ml"),
    "volume_mm3": _num("Solid volume of the mesh, mm3 (fab_model check gives it)"),
    "area_mm2": _num("Surface area of the mesh, mm2"),
    "wall_mm": _num("Shell (walls + top / bottom) thickness, mm"),
    "infill": {"type": "number", "minimum": 0, "maximum": 1, "description": "Infill as a fraction 0-1 (0.15 = 15%)"},
    "diameter_mm": _num("Diameter, mm: the filament's (print_cost, filament_mass) or the nominal shaft / pin (fit)"),
    "price_per_kg": _num("Filament price per kg, in the configured currency"),
    "price_per_l": _num("Resin price per litre, in the configured currency"),
    "material_cost": _num("Material cost of the job, in the configured currency"),
    "price_kwh": _num("Electricity price per kWh; omitted: the fabrication.electricity_price_kwh setting (energy "
                      "left out when unknown)"),
    "machine_per_hour": _num("Machine wear / depreciation per hour, in the configured currency"),
    "failure_rate": {"type": "number", "minimum": 0, "exclusiveMaximum": 0.9,
                     "description": "Share of failed jobs, a fraction from 0 to below 0.9 (the total is divided by 1 - rate)"},
    "waste_pct": _num("Material waste, percent (purge, supports, resin left in the vat)"),
    "current": _num("The value set now: steps/mm (esteps, axis_steps), rotation_distance mm, flow percent, slicer "
                    "scale percent (shrinkage)"),
    "requested_mm": _num("Distance commanded, mm (esteps / rotation_distance: filament length asked to extrude)"),
    "measured_mm": _num("Distance or wall thickness measured, mm"),
    "expected_mm": _num("Wall thickness expected (flow: single-wall cube), mm"),
    "start": _num("Value of the first tower band (or the pressure-advance tower's start)"),
    "step": _num("Value change per band (pressure_advance: factor per mm of height)"),
    "count": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Number of tower bands (1-100)"},
    "band_height_mm": _num("Height of each tower band, mm"),
    "first_z_mm": _num("Height where the first band starts, mm"),
    "height_mm": _num("Height measured on the printed tower, mm (the best-looking point)"),
    "nominal": _numbers("Nominal dimensions of the test part, mm (one per measured value)"),
    "measured": _numbers("Measured dimensions, mm, in the order of nominal"),
    "times_s": _numbers("Exposure times tested, s"),
    "passed": {"type": "array", "items": {"type": "boolean"}, "description": "Pass / fail of each exposure time"},
    "size_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3,
                "description": "Model size [x, y, z], mm (values after the third ignored)"},
    "fit": {"type": "string", "enum": ["press", "tight", "slide", "loose"], "description": "Kind of printed fit"},
    "technology": {"type": "string", "description": "Printing technology: fdm or resin"},
}

# action: (summary, required, optional, {property: action-specific overrides (default, description)})
_ACTIONS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], dict]] = {
    "material": ("Table entry of one material: temperatures, drying, density or cutting data (starting ranges)",
                 ("material",), (), {}),
    "materials": ("Names of the filaments, resins and CNC stock materials in the table", (), (), {}),
    "feeds_speeds": ("Spindle rpm, feed, plunge, chip load (chip thinning), stepdown / stepover, removal rate and "
                     "spindle power from machining charts: starting values for a test cut",
                     ("material",), ("machine", "tool_diameter", "flutes", "tool_material", "rigidity", "style",
                                     "stepdown", "stepover"),
                     {"tool_diameter": {"default": 3.175}, "flutes": {"default": 2},
                      "tool_material": {"default": "carbide"}, "style": {"default": "pocket"}}),
    "laser_settings": ("Diode / CO2 laser speed, passes and power share from an energy-per-length model fitted on "
                       "common charts (PVC, vinyl, ABS... refused)",
                       ("material",), ("machine", "power_w", "thickness_mm", "operation"),
                       {"thickness_mm": {"default": 3.0}, "operation": {"default": "cut"},
                        "material": {"description": "plywood, softwood, hardwood, MDF, acrylic, cardboard, paper, "
                                                    "leather, felt or foam"}}),
    "print_cost": ("Cost of a print: material (filament length / mass or resin volume), energy, machine wear, "
                   "waste and failures, every term shown; a missing price is left out and named",
                   (), ("kind", "hours", "length_mm", "mass_g", "volume_ml", "material", "diameter_mm",
                        "price_per_kg", "price_per_l", "power_w", "price_kwh", "machine", "machine_per_hour",
                        "failure_rate", "waste_pct"),
                   {"kind": {"default": "fdm"}, "hours": {"default": 0.0}, "diameter_mm": {"default": 1.75},
                    "failure_rate": {"default": 0.0}, "waste_pct": {"default": 0.0},
                    "material": {"description": "Filament or resin name (density); omitted: PLA (fdm) or "
                                                "standard (resin)"}}),
    "job_cost": ("Cost of any machine job from a known material cost: energy, machine wear, failures",
                 (), ("hours", "material_cost", "power_w", "price_kwh", "machine", "machine_per_hour", "failure_rate"),
                 {"hours": {"default": 0.0}, "failure_rate": {"default": 0.0}}),
    "mesh_estimate": ("Plastic of an FDM print before slicing: shell (area x wall) + infill share of the rest (a "
                      "rough estimate; the slicer gives the real value)",
                      ("volume_mm3", "area_mm2"), ("wall_mm", "infill"),
                      {"wall_mm": {"default": 1.2}, "infill": {"default": 0.15}}),
    "filament_mass": ("Filament mass from its length, or length from its mass (give length_mm or mass_g)",
                      (), ("length_mm", "mass_g", "diameter_mm", "material"),
                      {"diameter_mm": {"default": 1.75}, "material": {"default": "PLA"}}),
    "esteps": ("New extruder steps/mm = old x requested / extruded (Marlin M92 E)",
               ("current", "measured_mm"), ("requested_mm",),
               {"requested_mm": {"default": 100.0}, "current": {"description": "Current E steps/mm"},
                "measured_mm": {"description": "Filament length actually extruded, mm"}}),
    "rotation_distance": ("New Klipper rotation_distance = old x actual / requested",
                          ("current", "measured_mm"), ("requested_mm",),
                          {"requested_mm": {"default": 100.0},
                           "current": {"description": "Current rotation_distance, mm"},
                           "measured_mm": {"description": "Filament length actually extruded, mm"}}),
    "axis_steps": ("New steps/mm of any axis = old x commanded / measured (GRBL $100-$102, Marlin M92, LinuxCNC SCALE)",
                   ("current", "requested_mm", "measured_mm"), (), {}),
    "flow": ("New flow percent = old x expected / measured wall",
             ("expected_mm", "measured_mm"), ("current",),
             {"current": {"default": 100.0, "description": "Current flow, percent"}}),
    "pressure_advance": ("Pressure advance = start + best height x factor (Klipper TUNING_TOWER / Marlin K bands)",
                         ("step", "height_mm"), ("start",), {"start": {"default": 0.0}}),
    "tower": ("Bands of a calibration tower: height range -> value", ("start", "step", "count", "band_height_mm"),
              ("first_z_mm",), {"first_z_mm": {"default": 0.0}}),
    "tower_value": ("Value of the tower band at a measured height", ("start", "step", "band_height_mm", "height_mm"),
                    ("first_z_mm",), {"first_z_mm": {"default": 0.0}}),
    "shrinkage": ("Slicer scale from nominal vs measured dimensions (mean ratio)", ("nominal", "measured"),
                  ("current",), {"current": {"default": 100.0, "description": "Current slicer scale, percent"}}),
    "resin_exposure": ("Passing exposure times of a resin test and the middle of the passing range",
                       ("times_s", "passed"), (), {}),
    "split_plan": ("Pieces per axis and cut planes so a model fits the build volume (5 mm margin)",
                   ("size_mm",), ("machine", "technology"),
                   {"technology": {"default": "fdm", "description": "Machine kind looked up when no machine is "
                                   "named (build volume: the declared machine's, else the model3d.build_volume_mm "
                                   "setting)"}}),
    "fit": ("Hole / pin sizes of a printed fit from typical radial clearances (press, tight, slide, loose)",
            ("diameter_mm",), ("technology", "fit"),
            {"technology": {"default": "fdm", "enum": ["fdm", "resin"]}, "fit": {"default": "slide"}}),
}


def _spec(summary: str, required: tuple, optional: tuple, overrides: dict) -> OperationSpec:
    properties = {name: {**PROPERTIES[name], **overrides.get(name, {})} for name in (*required, *optional)}
    return OperationSpec(summary, obj(properties, required))


ACTION_SPECS: dict[str, OperationSpec] = {name: _spec(*entry) for name, entry in _ACTIONS.items()}
INPUT_SCHEMA = {"type": "object", "properties": PROPERTIES, "required": ["action"]}
