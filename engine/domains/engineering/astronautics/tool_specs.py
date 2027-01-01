"""
Operation catalogues of the astronautics tools (engine/domains/engineering/astronautics/tools/), read by the strict
argument check and by find_tools / operation="catalogue" (engine/tools/framework/operations.py). Each operation calls
one Python function with **args, so its arguments come from the signature (orbit functions take **elements: open);
the keys the tool reads itself are added here.
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec

SERIES = {"type": "array", "description": "Series to draw", "items": {"type": "object", "properties": {
    "x": {"type": "array", "items": {"type": "number"}, "description": "x values"},
    "y": {"type": "array", "items": {"type": "number"}, "description": "y values"},
    "label": {"type": "string", "description": "Legend label"},
    "style": {"type": "string", "description": "'points' draws markers, anything else a line", "default": "line"}},
    "required": ["x", "y"]}}
OBJECT_META = {"object_name": {"type": "string", "description": "Object name in the CCSDS header"},
               "object_id": {"type": "string", "description": "Object id (international designator)"}}


def plot_catalogue() -> LazyCatalogue:
    """space_plot: the computation each chart draws."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.astronautics import interplanetary, orbits, rockets, spacecraft

        return {
            "orbit": OperationSpec("x-y and x-z projections of a propagated orbit", from_signature(orbits.propagate).args),
            "ground_track": OperationSpec("Ground track on a plain lat / lon map",
                                          from_signature(orbits.ground_track).args),
            "porkchop": OperationSpec("Departure C3 and arrival v-infinity heat maps, optimum marked",
                                      from_signature(interplanetary.porkchop).args),
            "ascent": OperationSpec("Ascent profile, speed and flight-path angle", from_signature(rockets.ascent).args),
            "decay": OperationSpec("Orbit decay (static mean atmosphere: order of magnitude)",
                                   from_signature(orbits.decay).args),
            "reentry": OperationSpec("Re-entry altitude vs speed, deceleration and heat flux",
                                     from_signature(spacecraft.reentry).args),
            "xy": OperationSpec("Any x-y series", obj({
                "series": SERIES, "title": {"type": "string", "description": "Chart title"},
                "xlabel": {"type": "string", "description": "x axis label"},
                "ylabel": {"type": "string", "description": "y axis label"}}, ("series",))),
        }
    return LazyCatalogue(build, with_catalogue=False)


def write_catalogue() -> LazyCatalogue:
    """space_write: the arguments of each format."""
    def build() -> dict[str, OperationSpec]:
        from engine.domains.engineering.astronautics import formats, orbits

        track = from_signature(orbits.ground_track).args
        return {
            "tle": OperationSpec("Two-line element set (checksums computed)", from_signature(formats.format_tle).args),
            "oem": OperationSpec("CCSDS OEM ephemeris of a propagated orbit (propagate arguments)", {
                **from_signature(orbits.propagate).args, "properties": {
                    **from_signature(orbits.propagate).args["properties"], **OBJECT_META}}),
            "opm": OperationSpec("CCSDS OPM state (state_from_elements arguments + epoch)", {
                "type": "object", "properties": {
                    "body": {"type": "string", "description": "Central body", "default": "earth"},
                    "epoch": {"type": "string", "description": "Epoch, ISO 8601 UTC",
                              "default": "2000-01-01T12:00:00Z"},
                    "mass_kg": {"type": "number", "description": "Spacecraft mass, kg"}, **OBJECT_META}}),
            "eng": OperationSpec("RASP .eng motor file", from_signature(formats.write_eng).args),
            "gmat": OperationSpec("GMAT mission script", from_signature(formats.gmat_script).args),
            "czml": OperationSpec("Cesium CZML ground track (ground_track arguments + name)", {
                **track, "properties": {**track["properties"], "name": {"type": "string",
                                                                        "description": "Satellite name",
                                                                        "default": "Satellite"}}}),
            "kml": OperationSpec("Google Earth KML ground track (ground_track arguments + name)", {
                **track, "properties": {**track["properties"], "name": {"type": "string",
                                                                        "description": "Satellite name",
                                                                        "default": "Satellite"}}}),
            "sysml": OperationSpec("SysML v2 requirements package", obj({
                "requirements": {"type": "array", "description": "Requirements", "items": {
                    "type": "object", "properties": {
                        "id": {"type": "string", "description": "Requirement id (REQ-001... when absent)"},
                        "name": {"type": "string", "description": "Short name"},
                        "text": {"type": "string", "description": "Requirement text"},
                        "verification": {"type": "string", "description": "Verification method"}}}},
                "package": {"type": "string", "description": "Package name", "default": "MissionRequirements"}})),
        }
    return LazyCatalogue(build, with_catalogue=False)
