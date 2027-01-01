"""
Operation catalogues and argument schemas of the aeronautics tools (engine/domains/engineering/aeronautics/tools/),
read by the strict argument check and by find_tools / operation="catalogue" (engine/tools/framework/operations.py).
Operations that call one Python function with **args take their arguments from its signature; the others list the
keys the tool reads (extra keys are ignored there, so those schemas stay open).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec

QTY = ["number", "string"]


def qty(text: str, **extra) -> dict:
    return {"type": QTY, "description": text, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


NUMBERS = {"type": "array", "items": {"type": "number"}}
FILENAME = {"filename": text("File name without extension")}
AIRFOIL = {"naca": text("NACA 4- or 5-digit code, e.g. '2412'"),
           "airfoil": {"type": ["array", "string", "object"],
                       "description": "Coordinates [[x, y], ...] in Selig order, .dat text, or {name, coords}"}}
SECTION = {"type": "object", "description": "A wing section", "properties": {
    "xle": qty("Leading edge x", default=0), "yle": qty("Leading edge y", default=0),
    "zle": qty("Leading edge z", default=0), "chord": qty("Chord"),
    "ainc": {"type": "number", "description": "Incidence, degrees", "default": 0},
    "naca": text("NACA code of the section"), "afile": text("Airfoil file name (instead of naca)"),
    "controls": {"type": "array", "description": "Control surfaces", "items": {"type": "object", "properties": {
        "name": text("Control name", default="flap"), "gain": {"type": "number", "description": "Gain", "default": 1},
        "xhinge": {"type": "number", "description": "Hinge x/c", "default": 0.75},
        "sign": {"type": "number", "description": "Sign of duplication", "default": 1}}}}},
    "required": ["chord"]}
SURFACE = {"type": "object", "description": "An AVL surface (at least two sections)", "properties": {
    "name": text("Surface name", default="Wing"),
    "n_chord": {"type": "integer", "description": "Chordwise vortices", "default": 8},
    "n_span": {"type": "integer", "description": "Spanwise vortices", "default": 12},
    "component": {"type": "integer", "description": "Component index"},
    "yduplicate": {"type": "boolean", "description": "Mirror about y = 0", "default": True},
    "angle": {"type": "number", "description": "Incidence of the whole surface, degrees"},
    "translate": {"type": "array", "items": {"type": QTY}, "description": "Offset [dx, dy, dz]"},
    "sections": {"type": "array", "items": SECTION, "description": "Sections from root to tip"}},
    "required": ["sections"]}
AVL = {"name": text("Aircraft name", default="aircraft"), "sref": qty("Reference area"),
       "cref": qty("Reference chord"), "bref": qty("Reference span"),
       "surfaces": {"type": "array", "items": SURFACE, "description": "Lifting surfaces"},
       "mach": {"type": "number", "description": "Mach number", "default": 0},
       "xref": {"type": "array", "items": {"type": QTY}, "description": "Moment reference point [x, y, z]"},
       "cdp": {"type": "number", "description": "Parasite drag coefficient", "default": 0}}
LOG_TABLE = {"topic": text("Log topic (aero_file lists them)"),
             "fields": {"type": "array", "items": {"type": "string"}, "description": "Fields of the topic (all "
                                                                                     "when absent)"}}
SERIES = {"type": "array", "description": "Series to draw", "items": {"type": "object", "properties": {
    "x": {**NUMBERS, "description": "x values"}, "y": {**NUMBERS, "description": "y values"},
    "label": text("Legend label"), "style": text("'points' draws markers, anything else a line", default="line")},
    "required": ["x", "y"]}}

# aero_file: the keys of `args` (the kind decides which are read)
FILE_ARGS = {
    "type": "object",
    "description": "Optional settings of the file kind",
    "properties": {
        "kind": text("Force the file kind instead of detecting it: airfoil, xfoil_polar, ulog, dataflash, igc, "
                     "openair, mission, avl, avl_output, jsbsim, metar, taf, csv, polar_table"),
        "topic": text("Flight log: one topic's columns and statistics"),
        "fields": LOG_TABLE["fields"],
        "parameters": {"type": "array", "items": {"type": "string"}, "description": "Flight log: parameter names"},
        "linear_range_deg": {**NUMBERS, "description": "Polar: [low, high] alpha range of the lift slope, degrees "
                                                       "(-4..6 when absent)"},
        "speed": qty("Mission: ground speed", default="10 m/s"), "power": qty("Mission: electric power"),
        "battery_energy": qty("Mission: battery energy"),
        "columns": {"type": "object", "description": "Wind-tunnel CSV: column names", "properties": {
            "alpha": text("Angle of attack column"), "CL": text("Lift coefficient column"),
            "CD": text("Drag coefficient column"), "Cm": text("Moment coefficient column")}},
        "aspect_ratio": {"type": "number", "description": "Wind-tunnel CSV: model aspect ratio"},
        "naca": text("Wind-tunnel CSV: NACA code to compare with")},
}

WRITE_SPECS = {
    "airfoil_dat": OperationSpec("Airfoil coordinates .dat", obj({
        **AIRFOIL, "points": {"type": "integer", "description": "Points of a NACA airfoil", "default": 81},
        "format": text("Coordinate order: 'lednicer', anything else selig", default="selig"), **FILENAME})),
    "avl": OperationSpec("AVL geometry .avl", obj({**AVL, **FILENAME}, ("surfaces",))),
    "mission": OperationSpec("QGroundControl mission .plan or .waypoints", obj({
        "waypoints": {"type": "array", "items": {"type": "array", "items": {"type": "number"}},
                      "description": "[[lat, lon, alt?], ...]"},
        "altitude": qty("Default altitude of the waypoints", default="50 m"),
        "home": {"type": "array", "items": {"type": "number"}, "description": "Home [lat, lon, alt]"},
        "format": text("File format: 'waypoints', anything else plan", default="plan"),
        "takeoff": {"type": "boolean", "description": "Start with a take-off item", "default": True},
        "return_to_launch": {"type": "boolean", "description": "End with return to launch", "default": True},
        "speed": qty("Cruise speed"), **FILENAME}, ("waypoints",))),
    "kml": OperationSpec("GPS track of the IGC / .ulg / .bin file given as path, as KML", obj(FILENAME)),
    "csv": OperationSpec("One topic of the .ulg / .bin log given as path, as CSV", obj({**LOG_TABLE, **FILENAME},
                                                                                     ("topic",))),
}

RUN_SPECS = {
    "xfoil": OperationSpec("XFOIL viscous polar (clmax, stall, drag, best L/D)", obj({
        **AIRFOIL, "reynolds": {"type": "number", "description": "Reynolds number", "default": 1e6},
        "mach": {"type": "number", "description": "Mach number", "default": 0},
        "alpha_start": {"type": "number", "description": "First angle, degrees", "default": -4},
        "alpha_end": {"type": "number", "description": "Last angle, degrees", "default": 14},
        "alpha_step": {"type": "number", "description": "Angle step, degrees", "default": 0.5},
        "ncrit": {"type": "number", "description": "Transition criterion", "default": 9},
        "iterations": {"type": "integer", "description": "Viscous iterations", "default": 200},
        "linear_range_deg": FILE_ARGS["properties"]["linear_range_deg"]})),
    "avl": OperationSpec("AVL: forces, induced drag, span efficiency, stability derivatives, neutral point", obj({
        **AVL, "alpha_deg": {"type": "number", "description": "Angle of attack, degrees", "default": 4.0}})),
    "jsbsim": OperationSpec("JSBSim script run (path: the script XML; root: the JSBSim root)", obj({
        "end_time": {"type": "number", "description": "End time of the simulation, seconds"}})),
}


def plot_catalogue() -> LazyCatalogue:
    """aero_plot: each chart and the arguments of what it draws."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.aeronautics import airfoils, design, performance, rotors, stability, wings

        lifting = from_signature(wings.lifting_line).args
        vlm = from_signature(wings.vlm).args
        return {
            "airfoil": OperationSpec("Airfoil shape", obj({
                **AIRFOIL, "points": {"type": "integer", "description": "Points of a NACA airfoil", "default": 101}})),
            "cp": OperationSpec("Pressure distribution (inviscid panel method)", from_signature(airfoils.panel).args),
            "polar": OperationSpec("Lift curve, drag polar, L/D (an XFOIL polar file as path, or the arrays)", obj({
                "alpha": {**NUMBERS, "description": "Angles of attack, degrees"},
                "CL": {**NUMBERS, "description": "Lift coefficients"},
                "CD": {**NUMBERS, "description": "Drag coefficients"}})),
            "lift_distribution": OperationSpec("Spanwise lift coefficient (lifting_line or vlm arguments)", {
                "type": "object", "properties": {
                    "method": text("Wing method: 'vlm', anything else lifting_line", default="lifting_line"),
                    **vlm["properties"], **lifting["properties"]}}),
            "constraint": OperationSpec("Constraint diagram", from_signature(design.constraint_diagram).args),
            "power_curve": OperationSpec("Power required / available vs speed",
                                         from_signature(performance.level_flight).args),
            "climb": OperationSpec("Rate of climb vs speed", from_signature(performance.climb).args),
            "vn": OperationSpec("V-n diagram", from_signature(performance.vn_diagram).args),
            "rotor_power": OperationSpec("Rotor power vs airspeed", from_signature(rotors.forward_flight).args),
            "log": OperationSpec("Channels of one topic of the .ulg / .bin log given as path", obj(LOG_TABLE,
                                                                                                  ("topic",))),
            "track": OperationSpec("Track of the IGC / .ulg / .bin / mission file given as path", obj({})),
            "pid": OperationSpec("Closed-loop step response", from_signature(stability.pid_step).args),
            "xy": OperationSpec("Any x-y series", obj({
                "series": SERIES, "title": text("Chart title"), "xlabel": text("x axis label"),
                "ylabel": text("y axis label")}, ("series",))),
        }
    return LazyCatalogue(build, with_catalogue=False)
