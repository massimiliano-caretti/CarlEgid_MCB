"""
Operation catalogues of the naval tools (engine/domains/engineering/naval/tools/): the arguments of every operation
of naval_compute, naval_plot and naval_files, read by the strict argument check and by find_tools / operation=
"catalogue" (engine/tools/framework/operations.py). The hull operations read their `args` dict themselves (extra keys
are ignored), so their schemas stay open; the other compute operations are Python functions called with **args, so
their schemas come from the signatures (no other key accepted, as the call itself refuses it).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj, signature_specs
from engine.tools.framework.operations import OperationSpec

QTY = ["number", "string"]


def qty(text: str, **extra) -> dict:
    """A quantity: a number (SI) or a string with its unit."""
    return {"type": QTY, "description": text, **extra}


POINTS_3D = {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
             "description": "Points [x, y, z] in metres"}

HULL = {
    "type": "object",
    "description": ("The hull: a generated form {type, ...} or an offsets table {offsets, unit}. x from the aft end, "
                    "z from the baseline, y half-breadth. Not needed when the tool's `path` gives an offsets CSV "
                    "(then only demihulls / spacing / unit are read)"),
    "properties": {
        "type": {"type": "string", "enum": ["box", "parametric", "wigley", "chine"],
                 "description": "Generated hull form (wigley = parametric with p = q = 2)"},
        "length": qty("Length, e.g. '8.5 m'"), "beam": qty("Beam (chine form: used when chine_beam is absent)"),
        "draft": qty("Design draft (parametric / wigley)"),
        "depth": qty("Depth to the deck (parametric: 2 x draft when absent)"),
        "p": {"type": "number", "description": "Parametric waterline exponent (both ends)", "default": 2},
        "q": {"type": "number", "description": "Parametric section exponent", "default": 2},
        "p_aft": {"type": "number", "description": "Parametric exponent of the aft body (else p)"},
        "p_fwd": {"type": "number", "description": "Parametric exponent of the forward body (else p)"},
        "chine_beam": qty("Chine beam (chine form)"),
        "deadrise_aft": qty("Deadrise at the transom (chine form), degrees", default=18),
        "deadrise_bow": qty("Deadrise at the bow (chine form), degrees", default=40),
        "keel_rise_bow": qty("Keel rise at the bow (chine form; 0.5 x depth when absent)"),
        "entry_start": {"type": "number", "description": "Fraction of length where the entry starts (chine form)",
                        "default": 0.5},
        "forefoot_start": {"type": "number", "description": "Fraction of length where the forefoot starts "
                                                            "(chine form)", "default": 0.6},
        "flare": qty("Topside flare (chine form), degrees", default=0),
        "stations": {"type": "integer", "description": "Stations of a generated hull", "default": 41},
        "waterlines": {"type": "integer", "description": "Waterlines of a generated hull", "default": 41},
        "demihulls": {"type": "integer", "enum": [1, 2], "description": "1 monohull, 2 catamaran", "default": 1},
        "spacing": qty("Distance between the demihull centrelines (catamaran)"),
        "offsets": {"description": "Offsets table: {x: [...], z: [...], y: [[...]]} or rows [[x, z, y], ...]",
                    "type": ["object", "array"]},
        "unit": {"type": "string", "description": "Length unit of the offsets", "default": "m"},
        "name": {"type": "string", "description": "Name of the hull"}},
}
WATER = {"type": QTY, "description": "Water: 'sea' (1025 kg/m³), 'fresh' (1000) or a density", "default": "sea"}
HULL_COMMON = {"hull": HULL, "water": WATER,
               "offsets_unit": {"type": "string", "description": "Length unit of the `path` offsets CSV when "
                                                             "hull.unit is absent", "default": "m"}}
DRAFTS = {"drafts": {"type": "array", "items": {"type": QTY}, "description": "Drafts with units"},
          "max_draft": qty("Deepest draft of the range (0.8 x depth when absent)"),
          "count": {"type": "integer", "minimum": 2, "maximum": 60, "description": "Drafts in the range",
                    "default": 10}}
WEIGHT = {"displacement": qty("Displacement (mass), e.g. '2.4 t'"), "lcg": qty("Longitudinal centre of gravity "
                                                                               "from the aft end"),
          "kg": qty("Vertical centre of gravity above the baseline")}
ANGLES = {"angles": {"type": "array", "items": {"type": "number"}, "description": "Heel angles, degrees"},
          "max_angle": {"type": "number", "minimum": 10, "maximum": 180, "description": "Last heel angle, degrees",
                        "default": 90},
          "step": {"type": "number", "exclusiveMinimum": 0, "maximum": 30, "description": "Heel step, degrees",
                   "default": 5},
          "downflooding_angle": {"type": "number", "description": "Downflooding angle, degrees (limits the IMO "
                                                                  "areas)"}}
ITEMS = {"type": "array", "description": "Weight items", "items": {"type": "object", "properties": {
    "name": {"type": "string", "description": "Item name"}, "mass": qty("Mass"),
    "lcg": qty("Longitudinal position from the aft end", default=0), "vcg": qty("Height above the baseline",
                                                                                default=0),
    "tcg": qty("Transverse position", default=0),
    "tank": {"type": "object", "description": "Slack tank: its free-surface moment is added",
             "properties": {"length": qty("Tank length"), "breadth": qty("Tank breadth"),
                            "density": qty("Liquid density"),
                            "slack": {"type": "boolean", "description": "False: a full tank (no free surface)",
                                      "default": True}}}},
    "required": ["mass"]}}
COMPARTMENTS = {"type": "array", "description": "Flooded compartments", "items": {"type": "object", "properties": {
    "from": qty("Aft end of the compartment from the aft end of the hull"), "to": qty("Forward end"),
    "permeability": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.95,
                     "description": "Permeability (SOLAS: 0.95 accommodation / void, 0.85 machinery)"}},
    "required": ["from", "to"]}}
LINES = {"buttocks": {"type": "array", "items": {"type": "number"}, "description": "Buttock offsets y, metres"},
         "waterlines": {"type": "array", "items": {"type": "number"}, "description": "Waterline heights z, metres"}}


def _hull_spec(summary: str, properties: dict | None = None, required: tuple[str, ...] = ()) -> OperationSpec:
    return OperationSpec(summary, obj({**HULL_COMMON, **(properties or {})}, required))


HULL_SPECS = {
    "hull": _hull_spec("The hull's summary and offsets table (metres)"),
    "hydrostatics": _hull_spec("Hydrostatics at a draft and trim (displacement, KB, KM, LCB, LCF, TPC, MCT, areas)",
                               {"draft": qty("Draft amidships"), "trim": qty("Trim (by the stern positive)",
                                                                             default=0)}, ("draft",)),
    "curves": _hull_spec("Hydrostatic curves over a range of drafts, even keel", DRAFTS),
    "bonjean": _hull_spec("Bonjean curves (sectional areas vs height)", {"drafts": DRAFTS["drafts"]}),
    "equilibrium": _hull_spec("Free-floating draft and trim for a displacement and LCG (with GM when kg is given)",
                              {**WEIGHT, "kg": qty("Vertical centre of gravity (optional: adds GMt / GMl)")},
                              ("displacement", "lcg")),
    "gz": _hull_spec("GZ righting-arm curve; IMO 2008 IS Code 2.2 criteria when the curve reaches 40 degrees",
                     {**WEIGHT, "tcg": qty("Transverse centre of gravity", default=0), **ANGLES},
                     ("displacement", "lcg", "kg")),
    "loading": _hull_spec("A loading condition from weight items (free surface of slack tanks), with the GZ curve",
                          {"items": ITEMS, "gz": {"type": "boolean", "description": "Also the GZ curve",
                                                  "default": True},
                           "downflooding_angle": ANGLES["downflooding_angle"]}, ("items",)),
    "damage": _hull_spec("Damaged condition by lost buoyancy of flooded compartments",
                         {**WEIGHT, "compartments": COMPARTMENTS,
                          "gz": {"type": "boolean", "description": "Also the damaged GZ curve", "default": False}},
                         ("displacement", "lcg", "kg", "compartments")),
    "lines": _hull_spec("Lines plan polylines: sections, waterlines, buttocks, keel and sheer (metres)", LINES),
}

SUMMARIES = {
    "free_surface": "Free-surface moment of a slack rectangular tank (rho l b^3 / 12, or rho i_t)",
    "holtrop": "Resistance of a displacement ship, Holtrop & Mennen 1982 (or 1984) empirical regression",
    "savitsky": "Planing hull trim, resistance and power, Savitsky 1964 (simple case), with validity limits",
    "friction": "ITTC-57 frictional resistance",
    "hull_speed": "Froude number, speed-length ratio and the 1.34 sqrt(LWL ft) 'hull speed' rule of thumb",
    "froude_scale": "Model <-> ship Froude scaling with the ITTC-57 friction correction",
    "power_chain": "Effective -> delivered -> brake power through efficiencies and margins; actuator-disc bound",
    "crouch": "Planing speed or power by Crouch's empirical formula (constant by boat type)",
    "electric": "Electric boat battery energy, endurance, range and solar yield per day",
    "sail_ratios": "SA/D, D/L, ballast ratio, comfort ratio, capsize screening, hull speed",
    "rig": "Sail areas from the rig dimensions I, J, P, E",
    "sail_balance": "Centre of effort vs centre of lateral resistance, lead in % of LWL",
    "plate": "Plate thickness under uniform pressure (Roark's coefficients, interpolated on the aspect ratio)",
    "stiffener": "Required section modulus and web shear area of a stiffener",
    "ply": "Unidirectional ply properties by the rule of mixtures (textbook fibre / resin values)",
    "laminate": "Classical laminate theory: ABD matrix, moduli, ply stresses and failure indices",
    "wave_spectrum": "Pierson-Moskowitz or JONSWAP spectrum from Hs and Tp (DNV-RP-C205 form)",
    "encounter": "Encounter frequency of waves at a speed and heading",
    "natural_periods": "Roll, heave and pitch natural periods",
    "accelerations": "Accelerations at a point from roll, pitch and heave amplitudes and periods",
    "anchor": "All-chain rode catenary: length for a load, or load for a length; tension at the bow",
    "wind_load": "Wind force 0.5 rho Cd A V^2",
    "tonnage": "Gross and net tonnage, International Tonnage Convention 1969",
    "rcd_category": "Design categories A-D of the EU Recreational Craft Directive 2013/53/EU",
    "weights": "Weight table: total, centre of gravity, design margin",
    "ownership": "Yearly and total cost of ownership from the purchase price and running costs",
    "develop": "Development of a ruled panel between two 3D edges into a flat outline (twist checked)",
    "nest": "Shelf nesting of flat parts on sheets (bounding rectangles)",
}


def compute_catalogue(plain_operations) -> LazyCatalogue:
    """naval_compute: the hull operations and every plain operation (its signature), plus "catalogue"."""
    return LazyCatalogue(lambda: {**HULL_SPECS, **signature_specs(plain_operations(), SUMMARIES)})


def plot_catalogue() -> LazyCatalogue:
    """naval_plot: each chart and the arguments of the computation it draws."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.naval import practice, resistance

        holtrop = from_signature(resistance.holtrop).args
        savitsky = from_signature(resistance.savitsky).args
        method = {"method": {"type": "string", "default": "holtrop",
                             "description": "'savitsky', anything else holtrop; the other keys are that method's arguments, with "
                                            "at least two speeds"}}
        return {
            "curves": OperationSpec("Hydrostatic curves vs draft (one PNG per quantity)", HULL_SPECS["curves"].args),
            "bonjean": OperationSpec("Bonjean curves", HULL_SPECS["bonjean"].args),
            "gz": OperationSpec("GZ curve with the GM tangent and the downflooding angle", HULL_SPECS["gz"].args),
            "resistance": OperationSpec(
                "Resistance and effective power vs speed (holtrop: its arguments; savitsky: its arguments)",
                {"type": "object", "properties": {**method, **holtrop["properties"], **savitsky["properties"]}}),
            "spectrum": OperationSpec("Wave spectrum", from_signature(practice.wave_spectrum).args),
            "lines": OperationSpec("Body plan, half-breadth plan and profile", HULL_SPECS["lines"].args),
            "xy": OperationSpec("Any x-y series", obj({
                "series": SERIES, "title": {"type": "string", "description": "Chart title"},
                "xlabel": {"type": "string", "description": "x axis label"},
                "ylabel": {"type": "string", "description": "y axis label"}}, ("series",))),
        }
    return LazyCatalogue(build, with_catalogue=False)


SERIES = {"type": "array", "description": "Series to draw", "items": {"type": "object", "properties": {
    "x": {"type": "array", "items": {"type": "number"}, "description": "x values"},
    "y": {"type": "array", "items": {"type": "number"}, "description": "y values"},
    "label": {"type": "string", "description": "Legend label"},
    "style": {"type": "string", "description": "'points' draws markers, anything else a line", "default": "line"}},
    "required": ["x", "y"]}}

PANEL = {"type": "object", "description": "A curved panel to develop", "properties": {
    "name": {"type": "string", "description": "Panel name", "default": "panel"},
    "edge_a": POINTS_3D, "edge_b": POINTS_3D,
    "points": {"type": "integer", "description": "Points along each edge", "default": 40},
    "pairing": {"type": "string", "default": "arc",
                "description": "'given': the points of the two edges are paired as listed; anything else: by arc length"},
    "count": {"type": "integer", "description": "Copies to nest"}}, "required": ["edge_a", "edge_b"]}
PART = {"type": "object", "description": "A flat part", "properties": {
    "name": {"type": "string", "description": "Part name"},
    "outline": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                "description": "Closed outline [[x, y], ...] in metres"},
    "count": {"type": "integer", "description": "Copies to nest", "default": 1}}, "required": ["outline"]}

FILES_SPECS = {
    "lines": OperationSpec("Lines plan DXF (mm; layers SECTIONS, WATERLINES, BUTTOCKS, PROFILE) + offsets CSV",
                           obj({**HULL_COMMON, **LINES})),
    "offsets": OperationSpec("Offsets table CSV of the hull", obj(HULL_COMMON)),
    "plates": OperationSpec(
        "Panels developed flat and / or flat parts nested on sheets: one DXF (CUT / TEXT / SHEET) + a true-scale SVG "
        "per sheet", obj({
            "panels": {"type": "array", "items": PANEL, "description": "Curved panels to develop"},
            "parts": {"type": "array", "items": PART, "description": "Flat parts"},
            "sheet_width": qty("Sheet width"), "sheet_height": qty("Sheet height"),
            "gap": qty("Gap between parts", default="5 mm")}, ("sheet_width", "sheet_height"))),
}
