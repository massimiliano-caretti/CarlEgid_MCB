"""The SpaceWriteTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.engineering.astronautics import tool_specs
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import _call

from engine.domains.engineering.astronautics.tools.common import _errors, _result


WRITE_FORMATS = ("tle", "oem", "opm", "eng", "gmat", "czml", "kml", "sysml")
SUFFIXES = {"tle": ".tle", "oem": ".oem", "opm": ".opm", "eng": ".eng", "gmat": ".script", "czml": ".czml",
            "kml": ".kml", "sysml": ".sysml"}


def _write(fmt: str, args: dict, folder: Path, stem: str) -> tuple[list[Path], dict, list[str]]:
    from engine.domains.engineering.astronautics import formats, orbits
    from engine.domains.engineering.mechanics import units
    from engine.formats.scientific_files.plot import unique_output

    info: dict = {}
    with units.recording() as inputs:
        if fmt == "tle":
            text = formats.format_tle(**args)
            info = formats.parse_tle(text)[0]
        elif fmt == "oem":
            meta = {k: args.pop(k) for k in ("object_name", "object_id") if k in args}
            data = _call(orbits.propagate, args)
            text = formats.write_oem(data["_rows"], **meta)
            info = {"states": len(data["_rows"]), "method": data["method"]}
        elif fmt == "opm":
            meta = {k: args.pop(k) for k in ("object_name", "object_id", "mass_kg") if k in args}
            body = str(args.get("body") or "earth")
            state = _call(orbits.state_from_elements, args)
            r = np.array(state["r_km"]) * 1e3
            v = np.array(state["v_km_s"]) * 1e3
            elements = orbits.elements_from_state([f"{c} m" for c in r], [f"{c} m/s" for c in v], body)
            from engine.domains.engineering.astronautics.bodies import iso_date, julian_date
            epoch = iso_date(julian_date(args.get("epoch") or "2000-01-01T12:00:00Z"))
            text = formats.write_opm(epoch, state["r_km"], state["v_km_s"], elements=elements, **meta)
            info = {"epoch": epoch, **{k: elements[k] for k in ("a_km", "e", "i_deg")}}
        elif fmt == "eng":
            text = formats.write_eng(**args)
            info = {k: v for k, v in formats.parse_eng(text)[0].items() if k != "points"}
        elif fmt == "gmat":
            text = formats.gmat_script(**args)
            info = formats.summarise_gmat(text)
        elif fmt in ("czml", "kml"):
            name = str(args.pop("name", "") or "Satellite")
            data = _call(orbits.ground_track, args)
            info = {"points": data["points"], "epoch": data["epoch"], "method": data["method"]}
            if fmt == "kml":
                from engine.formats.geodata.files import write_geo
                written, notes = write_geo(formats.track_geodata(data["_points"], name),
                                           "kml", unique_output(folder, stem, ".kml"))
                info["notes"] = notes
                return written, info, list(inputs)
            text = formats.czml_track(data["_points"], name, data["epoch"])
        elif fmt == "sysml":
            text = formats.sysml_requirements(args.get("requirements") or [], str(args.get("package") or
                                                                                  "MissionRequirements"))
            info = formats.summarise_sysml(text)
        else:
            raise ValueError(f"unknown format {fmt!r}")
    target = unique_output(folder, stem, SUFFIXES[fmt])
    target.write_text(text, encoding="utf-8")
    return [target], info, list(inputs)


class SpaceWriteTool(DomainTool):
    name = "space_write"
    group = "documents"
    read_only = False                   # writes a NEW file in the chat's outputs folder (never overwrites)
    description = (
        "Writes a file of the field as a new file in the chat's outputs folder (an existing name gets a numbered "
        "suffix): tle (checksums computed), oem (CCSDS ephemeris of a propagated orbit), opm (CCSDS state), eng "
        "(RASP motor), gmat (GMAT mission script, runnable with space_gmat), czml / kml (Cesium / Google Earth "
        "ground track), sysml (SysML v2 requirements). Each format's arguments: find_tools "
        "'space_write <format>'. Reading files: space_read.")
    input_schema = {"type": "object", "properties": {
        "format": {"type": "string", "enum": list(WRITE_FORMATS), "description": "The file format"},
        "args": {"type": "object", "description": "What to write"},
        "filename": {"type": "string", "description": "File name without extension (space_<format> when absent)"}},
        "required": ["format", "args"]}
    operation_key = "format"
    operations = tool_specs.write_catalogue()
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Astronautics file ({format}) in the chat's outputs folder",
                   format=str(arguments.get("format") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        fmt = str(arguments.get("format") or "").strip().lower()
        if fmt not in WRITE_FORMATS:
            return ToolResult.failure(f"unknown format {fmt!r}: one of {', '.join(WRITE_FORMATS)}")
        args = dict(arguments.get("args") or {}) if isinstance(arguments.get("args"), dict) else {}
        stem = str(arguments.get("filename") or f"space_{fmt}")
        try:
            files, info, inputs = await asyncio.to_thread(_write, fmt, args, context.workspace / "outputs", stem)
        except _errors() as exc:
            return ToolResult.failure(f"not written: {exc}")
        return _result(f"astronautics file {fmt}", info, inputs, files)
