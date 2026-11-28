"""
Argument schemas of mech_plot (operation catalogue: the computation each chart draws, from the functions'
signatures) and mech_drawing (views, dimensions, title block: the keys engine/domains/engineering/mechanics/drawing.py
reads). mech_compute's catalogue is ComputeCatalogue in tools.py.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec

POINT = {"type": "array", "items": {"type": "number"}, "minItems": 2}
SERIES = {"type": "array", "description": "Series to draw", "items": {"type": "object", "properties": {
    "x": {"type": "array", "items": {"type": "number"}, "description": "x values"},
    "y": {"type": "array", "items": {"type": "number"}, "description": "y values"},
    "label": {"type": "string", "description": "Legend label"},
    "style": {"type": "string", "description": "'points' draws markers, anything else a line", "default": "line"}},
    "required": ["x", "y"]}}


def plot_catalogue() -> LazyCatalogue:
    """mech_plot: each chart and the computation it draws (its arguments: the function's signature)."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.mechanics import dynamics, fluids, mechanisms, practice, strength, structures

        def chart(summary, function):
            return OperationSpec(summary, from_signature(function).args)

        return {
            "beam": chart("Shear, moment and deflection diagrams", structures.beam),
            "four_bar": chart("Four-bar angles, velocities and coupler curve over a revolution", mechanisms.four_bar),
            "slider_crank": chart("Slider position, velocity and acceleration", mechanisms.slider_crank),
            "cam": chart("Follower displacement, velocity, acceleration", mechanisms.cam),
            "trajectory": chart("Joint trajectory q, dq/dt, d²q/dt²", dynamics.trajectory),
            "pump": chart("Pump and system curves with the operating point", fluids.pump_point),
            "haigh": chart("Haigh diagram (Goodman, Gerber, Soderberg, Langer) with the load point", strength.fatigue),
            "mohr": chart("Mohr's circle (plane stress)", strength.stress_state),
            "weibull": chart("Weibull plot of failure times (median ranks)", practice.weibull),
            "control_chart": chart("X-bar control chart", practice.xbar_r),
            "xy": OperationSpec("Any x-y series", obj({
                "series": SERIES, "title": {"type": "string", "description": "Chart title"},
                "xlabel": {"type": "string", "description": "x axis label"},
                "ylabel": {"type": "string", "description": "y axis label"}}, ("series",))),
        }
    return LazyCatalogue(build, with_catalogue=False)


VIEWS = {"type": "array", "description": "Views of the part (none: the frame and title block only)", "items": {"type": "object", "properties": {
    "name": {"type": "string", "description": "View name (dimensions refer to it)"},
    "origin": {**POINT, "description": "Where the part origin goes on the sheet [x, y], mm"},
    "scale": {"type": ["string", "number"], "description": "View scale, '1:2' or 0.5", "default": 1},
    "entities": {"type": "array", "description": "create_dxf entities in part mm (layers OUTLINE when absent, "
                                                 "HIDDEN, CENTER, TEXT)",
                 "items": {"type": "object", "properties": {
                     "type": {"type": "string", "description": "line, polyline, rectangle, circle, arc, text..."},
                     "layer": {"type": "string", "description": "Layer"}}, "required": ["type"]}},
    "label": {"type": "boolean", "description": "Write the view name under it", "default": True},
    "label_offset": {"type": "number", "description": "Vertical shift of the view name, mm", "default": 0}}}}
DIMENSIONS = {"type": "array", "description": "Dimensions; values are computed from the part coordinates",
              "items": {"type": "object", "properties": {
                  "view": {"type": ["string", "integer"], "description": "View name or index"},
                  "type": {"type": "string", "enum": ["linear", "diameter", "radius"], "description": "Kind"},
                  "from": {**POINT, "description": "linear: first point, part mm"},
                  "to": {**POINT, "description": "linear: second point, part mm"},
                  "offset": {"type": "number", "description": "linear: offset on the sheet, mm (+ = left of "
                                                             "from -> to)"},
                  "orientation": {"type": "string", "description": "linear: 'horizontal', 'vertical', anything else aligned", "default": "aligned"},
                  "center": {**POINT, "description": "diameter / radius: centre, part mm"},
                  "radius": {"type": "number", "description": "diameter / radius: radius, part mm"},
                  "angle": {"type": "number", "description": "diameter / radius: leader angle, degrees"},
                  "text": {"type": "string", "description": "Label instead of the computed value"}}}}
TITLE = {"type": "object", "description": "Title block fields", "properties": {
    "title": {"type": "string", "description": "Drawing title"},
    "number": {"type": "string", "description": "Drawing number"},
    "material": {"type": "string", "description": "Material"},
    "scale": {"type": "string", "description": "Scale shown"},
    "projection": {"type": "string", "description": "Projection method", "default": "first angle (ISO E)"},
    "tolerances": {"type": "string", "description": "General tolerances", "default": "ISO 2768-mK"},
    "author": {"type": "string", "description": "Drawn by", "default": "CarlEgid"},
    "date": {"type": "string", "format": "date", "description": "Date (today when absent)"},
    "checked": {"type": "string", "description": "Checked by", "default": "not checked by an engineer"},
    "sheet": {"type": "string", "description": "Sheet", "default": "1/1"},
    "revision": {"type": "string", "description": "Revision", "default": "A"}}}
