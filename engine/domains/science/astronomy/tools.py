"""
Tools of the Astronomy domain agent (engine/domains/science/astronomy/agent.py). Every number is COMPUTED by
engine/sandbox/helpers/astronomy_engine.py (astropy + numpy in the agent's Python, sandboxed, offline), never by the
model; each result states the ephemeris, the method notes and where the observer's place comes from.

  astro_compute            (read-only) Sun, Moon, seasons, time scales, calendars and Easter, coordinates, eclipses,
                           ephemerides, rise / set, "what can I see tonight", Kepler, Milankovitch, sundial design,
                           the Earth (WGS84, gravity, Foucault), latitude from Polaris, tides from given constants
  astro_export             (writes new files in the chat's outputs folder) sky charts, Sun-path / day-length /
                           analemma charts, sky animations, sundial drawings, .ics calendars, ephemeris CSV, eclipse
                           central line GeoJSON, Stellarium scripts, tide charts
  astro_satellite_passes   (read-only, online: CelesTrak TLE, declared) ISS and satellite passes with SGP4
  astro_tides              (read-only, online: NOAA CO-OPS constants, declared) harmonic tide prediction
  astro_small_body         (read-only, online: JPL Small-Body Database elements, declared) comets and asteroids:
                           position, magnitude, altitude, ephemeris (meteor showers: astro_compute meteor_showers)
  astro_plate_solve        a night-sky photo / FITS solved with astrometry.net or ASTAP when installed: centre,
                           scale, rotation, the stars and objects of the field
  astro_sky_today          (main loop, keyword-only) today's sunrise / sunset and Moon phase without delegating

The schemas (the observer's place, the operation catalogues of astro_compute / astro_export) are in tool_specs.py.
"""

from __future__ import annotations

import asyncio
import json  # noqa: F401
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import free_folder
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer
from engine.domains.science.astronomy.tool_specs import (COMPUTE_SPECS, EXPORT_SPECS, PLACE_PROPERTIES,  # noqa: F401
                                                        SMALL_BODY, TIDES)
from engine.domains.science.astronomy.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    RESULT_NOTE, AstroSkyTodayTool, _agent, _failure, _format, _require, compute)
from engine.core.service_views import SettingsView
from engine.core.platform import spawn


class AstroComputeTool(DomainTool):
    name = "astro_compute"
    group = "science"
    read_only = True                    # computes only (sandboxed, offline): no file written
    OPERATIONS = tuple(name for name in COMPUTE_SPECS if name != CATALOGUE)
    operations = COMPUTE_SPECS          # tool_specs.py: every operation's arguments
    description = (
        "Astronomy computed by CarlEgid's code with astropy (sandboxed, offline; the JPL ephemeris file of Settings "
        "when set and usable, else astropy's built-in one): use it instead of estimating. Sun and twilights, today's and "
        "tonight's sky, the Moon and its phases, eclipses, seasons, rise / transit / set, ephemerides, planets, "
        "coordinate frames, stars and deep-sky objects of an embedded list, time scales, equation of time, "
        "Gregorian / Julian calendars, Easter, day length over a year, sundial hour lines, Earth facts (WGS84, "
        "normal gravity, Foucault), latitude from Polaris, Milankovitch trends (polynomials), comets / asteroids "
        "from given elements (two-body), meteor-shower peaks. Each operation's arguments: operation='catalogue' "
        "with args {operation: '<name>'}. Times are ISO 8601, local to the place unless they end in Z. The place: "
        "latitude / longitude, else the home place of Settings, else the approximate IP-based place; sun, tonight, "
        "rise_set and day_length need one. Files (charts, .ics, CSV): astro_export; tides: astro_tides; a comet / "
        "asteroid by name (online): astro_small_body; satellites: astro_satellite_passes. Returns the values, "
        "method / precision notes and the place's source."
    )
    input_schema = operations_input_schema(COMPUTE_SPECS, tool_name="astro_compute", extra=PLACE_PROPERTIES)
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Astronomy computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        problem = _require(context, ["astropy", "numpy"])
        if problem:
            return ToolResult.failure(problem)
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        return await compute(context, operation, args, arguments,
                             needs_place=operation in ("sun", "tonight", "rise_set", "day_length"))


class AstroExportTool(DomainTool):
    name = "astro_export"
    group = "science"
    OPERATIONS = tuple(name for name in EXPORT_SPECS if name != CATALOGUE)
    operations = EXPORT_SPECS           # tool_specs.py: every operation's arguments
    description = (
        "Creates new files in the chat's outputs folder from astronomy computed by CarlEgid's code with astropy "
        "(sandboxed, offline; a free file name, nothing overwritten): sky charts, Sun-path, day-length and analemma "
        "charts (PNG / SVG / PDF, matplotlib), sky animations (GIF; MP4 with FFmpeg when installed), sundial "
        "drawings (SVG + hour-line CSV), .ics calendars of Moon phases, eclipses, seasons or rises / sets, "
        "ephemeris CSV, the GeoJSON central line of total / annular solar eclipses, Stellarium scripts (.ssc), tide "
        "charts from harmonic constituents. Each operation's arguments: operation='catalogue' with args "
        "{operation: '<name>'}; args.filename names the file. The place as for astro_compute (sky_chart, "
        "sun_path_chart, day_length_chart and sky_animation need one). Numbers without a file: astro_compute; "
        "satellite passes as .ics: astro_satellite_passes export_ics. Returns the computed summary and the files "
        "created."
    )
    input_schema = operations_input_schema(EXPORT_SPECS, tool_name="astro_export", extra=PLACE_PROPERTIES)
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Astronomy: create {operation} in the chat's outputs folder",
                   operation=str(arguments.get("operation") or "").replace("_", " "))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        keys = ["astropy", "numpy"]
        if operation in ("sky_chart", "sun_path_chart", "day_length_chart", "analemma_chart", "sky_animation",
                         "tide_chart"):
            keys.append("matplotlib")
        if operation == "sky_animation" and str(args.get("format") or "").lower() == "mp4":
            keys.append("ffmpeg")
        if operation == "calendar_ics" and args.get("source") == "satellite_passes":
            return ToolResult.failure("satellite passes: use astro_satellite_passes with export_ics=true (it fetches "
                                      "the orbital elements first)")
        problem = _require(context, keys)
        if problem:
            return ToolResult.failure(problem)
        return await compute(context, operation, args, arguments,
                             needs_place=operation in ("sky_chart", "sun_path_chart", "day_length_chart", "sky_animation"))


async def _declared(context: ToolContext, service_key: str, purpose: str) -> str:
    from engine.domains.framework import online

    service = next(s for s in _agent().online if s.key == service_key)
    return await online.ensure_online(context, service, purpose)


class AstroSatellitePassesTool(DomainTool):
    name = "astro_satellite_passes"
    group = "science"
    read_only = True                    # reads public orbital elements; files only with export_ics (outputs folder)
    # tle may also name a .tle / .3le / .txt file of the user (no schema change): read, so the path rules judge it
    path_scope = PATH_SCOPE_READ
    description = (
        "Passes of the ISS or another satellite over the place, computed by CarlEgid's code with SGP4 (sandboxed) "
        "from its orbital elements: the TLE is fetched from CelesTrak (a declared public online source, network) "
        "unless tle is given. Returns rise / highest / set times, altitudes and directions, and whether each pass "
        "is visible to the eye (sunlit while the sky is dark). Needs a place (latitude / longitude, else the home "
        "place of Settings, else the approximate IP-based place). export_ics=true writes an .ics calendar of the "
        "passes as a new file in the chat's outputs folder. Accuracy follows the age of the elements."
    )
    input_schema = {
        "type": "object",
        "properties": {"satellite": {"type": ["string", "integer"], "default": "ISS",
                                     "description": "ISS, Tiangong or Hubble by name; any satellite by its NORAD "
                                                    "catalogue number"},
                       "tle": {"type": "string", "description": "Two-line elements to use instead of fetching them "
                                                                "(no network then)"},
                       "start": {"type": "string", "description": "Start: ISO 8601 date / time (local to the place "
                                                                  "unless it ends in Z) or JD; now when absent"},
                       "days": {"type": "number", "default": 3, "description": "Days searched (clamped to 0.1-10)"},
                       "min_altitude": {"type": "number", "default": 10,
                                        "description": "Lowest altitude of a pass counted, deg (0 counts as unset)"},
                       "visible_only": {"type": "boolean", "default": False,
                                        "description": "Only the passes visible to the eye"},
                       "export_ics": {"type": "boolean", "default": False,
                                      "description": "Also write an .ics calendar of the passes"},
                       **PLACE_PROPERTIES},
        "required": [],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        from engine.domains.science.astronomy import tle_file_reference

        tle = str(arguments.get("tle") or "")
        return [resolve_target(tle.strip(), self.path_base(context))] if tle_file_reference(tle) else []

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.astronomy import (AstronomyError, fetch_tle, norad_number, tle_file_reference,
                                                      tle_from_file)

        problem = _require(context, ["astropy", "numpy", "sgp4"])
        if problem:
            return ToolResult.failure(problem)
        tle = str(arguments.get("tle") or "").strip()
        source = "the elements given"
        if tle_file_reference(tle):
            try:
                tle, source = tle_from_file(self.target_paths(arguments, context)[0], arguments.get("satellite"))
            except (AstronomyError, OSError) as exc:
                return ToolResult.failure(str(exc))
        if not tle:
            try:
                norad = norad_number(arguments.get("satellite"))
            except AstronomyError as exc:
                return ToolResult.failure(str(exc))
            refusal = await _declared(context, "celestrak", f"orbital elements (TLE) of NORAD {norad}")
            if refusal:
                return ToolResult.failure(refusal)
            try:
                services: SettingsView = context.services
                tle = await fetch_tle(services.settings, norad)
            except Exception as exc:
                return ToolResult.failure(f"orbital elements not fetched from CelesTrak: {exc}. The user can paste "
                                          "the TLE (tle argument).")
            source = f"CelesTrak (NORAD {norad}, fetched now)"
        args = {"tle": tle, "start": arguments.get("start"), "days": arguments.get("days") or 3,
                "min_altitude": arguments.get("min_altitude") or 10, "visible_only": bool(arguments.get("visible_only"))}
        operation = "calendar_ics" if arguments.get("export_ics") else "satellite_passes"
        if operation == "calendar_ics":
            args.update({"source": "satellite_passes", "filename": "satellite_passes"})
        result = await compute(context, operation, args, arguments, needs_place=True)
        if result.ok:
            result.output = f"Orbital elements: {source}.\n" + result.output
        return result


class AstroSmallBodyTool(DomainTool):
    name = "astro_small_body"
    group = "science"
    read_only = True                    # reads public orbital elements and computes: no file written
    description = (
        "Where a comet or asteroid is, computed by CarlEgid's code from its osculating orbital elements (two-body "
        "orbit, planetary perturbations ignored; comet magnitudes are forecasts): RA / Dec, constellation, "
        "distances from the Sun and the Earth, elongation, magnitude, altitude / azimuth from the place when one is "
        "known; one instant (time) or an ephemeris (start, stop | days, step_hours; at most 400 rows). The elements "
        "are fetched from the JPL Small-Body Database (a declared public online source, network) by name or "
        "designation, unless elements or mpc_line are given. Meteor showers: astro_compute meteor_showers."
    )
    input_schema = {
        "type": "object",
        "properties": {"object": {"type": "string", "description": "Name or designation (e.g. Ceres, 12P, C/2023 A3) "
                                                                   "when neither elements nor mpc_line is given"},
                       **SMALL_BODY, **PLACE_PROPERTIES},
        "required": [],
    }
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.astronomy import AstronomyError, fetch_small_body

        problem = _require(context, ["astropy", "numpy"])
        if problem:
            return ToolResult.failure(problem)
        elements = arguments.get("elements") if isinstance(arguments.get("elements"), dict) else None
        mpc_line = str(arguments.get("mpc_line") or "")
        source = "the elements given"
        if not elements and not mpc_line.strip():
            name = str(arguments.get("object") or "").strip()
            if not name:
                return ToolResult.failure("give the object's name or designation, its elements or an MPC line")
            refusal = await _declared(context, "jpl_sbdb", f"orbital elements of {name}")
            if refusal:
                return ToolResult.failure(refusal)
            try:
                elements = await fetch_small_body(name)
            except AstronomyError as exc:
                return ToolResult.failure(f"orbital elements not fetched: {exc}")
            except Exception as exc:
                return ToolResult.failure(f"orbital elements not fetched from the JPL Small-Body Database: {exc}. "
                                          "The user can give the elements or a line of the MPC files.")
            source = str(elements.pop("source", "") or "JPL Small-Body Database (fetched now)")
        args = {key: arguments.get(key) for key in ("time", "start", "stop", "days", "step_hours")
                if arguments.get(key) not in (None, "")}
        args["elements" if elements else "mpc_line"] = elements or mpc_line
        result = await compute(context, "small_body", args, arguments)
        if result.ok:
            result.output = f"Orbital elements: {source}.\n" + result.output
        return result


class AstroTidesTool(DomainTool):
    name = "astro_tides"
    group = "science"
    read_only = True
    description = (
        "Tide prediction computed by CarlEgid's code by the harmonic method (Doodson arguments, Schureman nodal "
        "corrections; surges, seiches and shallow-water effects not included): high and low waters and a level "
        "series for a station from its harmonic constants, given (constituents) or fetched from NOAA CO-OPS for a "
        "US station id (a declared public online source, network; amplitudes in metres). Other coasts: the "
        "constants of the national hydrographic office. A chart file: astro_export tide_chart."
    )
    input_schema = {
        "type": "object",
        "properties": {"noaa_station": {"type": ["string", "integer"],
                                        "description": "NOAA CO-OPS station id, digits (e.g. 9414290), when no "
                                                       "constituents are given"},
                       "constituents": TIDES["constituents"], "start": TIDES["start"], "hours": TIDES["hours"],
                       "datum_offset": TIDES["datum_offset"],
                       "timezone": {"type": "string", "description": "IANA time zone of start and of the times "
                                                                     "returned, e.g. Europe/Rome; when absent: the "
                                                                     "astronomy time zone of Settings, else the "
                                                                     "system's. Applied only when a place is known "
                                                                     "(home place or IP-based): else times are UTC"}},
        "required": [],
    }
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.astronomy import AstronomyError, fetch_tide_constants

        problem = _require(context, ["astropy", "numpy"])
        if problem:
            return ToolResult.failure(problem)
        constituents = arguments.get("constituents") or []
        source = "the constants given"
        if not constituents:
            station = str(arguments.get("noaa_station") or "").strip()
            if not station:
                return ToolResult.failure("give the harmonic constituents or a NOAA station id: for other coasts the "
                                          "constants come from the national hydrographic office (e.g. ISPRA in Italy)")
            refusal = await _declared(context, "noaa_tides", f"harmonic constants of station {station}")
            if refusal:
                return ToolResult.failure(refusal)
            try:
                constituents = await fetch_tide_constants(station)
            except (AstronomyError, ValueError) as exc:
                return ToolResult.failure(f"NOAA constants not fetched: {exc}")
            except Exception as exc:
                return ToolResult.failure(f"NOAA constants not fetched: {exc}")
            source = f"NOAA CO-OPS station {station} (harmonic constants fetched now)"
        args = {"constituents": constituents, "start": arguments.get("start"), "hours": arguments.get("hours") or 48,
                "datum_offset": arguments.get("datum_offset") or 0}
        result = await compute(context, "tides", args, {"timezone": arguments.get("timezone")})
        if result.ok:
            result.output = f"Constants: {source}.\n" + result.output
        return result


class AstroPlateSolveTool(DomainTool):
    name = "astro_plate_solve"
    group = "science"
    path_scope = PATH_SCOPE_READ          # the photo is only read: results go to the chat's outputs folder
    path_arguments = ("path",)
    description = (
        "Recognises where a night-sky photo or FITS image points by plate solving with astrometry.net (solve-field) "
        "or ASTAP, whichever is installed (availability: doctor / capability discovery); the solver runs as a local "
        "program, unsandboxed, with a time limit (astronomy.plate_solve_timeout_s), confirmed per the policy for "
        "code run on this computer. Returns "
        "the centre RA / Dec, field size, pixel scale and rotation (as the solver reports them), the constellation "
        "and the embedded-list bright stars / deep-sky objects in the field. The photo is only read; the solver's "
        "files go to a new folder in the chat's outputs folder. Hints (ra + dec, scale_low + scale_high) speed it "
        "up."
    )
    input_schema = {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "The sky photo (e.g. JPEG, PNG, TIFF) or FITS "
                                                                 "image"},
                       "ra": {"type": "number", "description": "Hint: approximate centre right ascension, deg "
                                                               "(with dec)"},
                       "dec": {"type": "number", "description": "Hint: approximate centre declination, deg (with ra)"},
                       "radius_deg": {"type": "number", "description": "Hint: search radius around ra / dec, deg (10 "
                                                                       "for astrometry.net, 30 for ASTAP when absent)"},
                       "scale_low": {"type": "number", "description": "Hint: lowest pixel scale, arcsec per pixel "
                                                                      "(with scale_high; astrometry.net only)"},
                       "scale_high": {"type": "number", "description": "Hint: highest pixel scale, arcsec per pixel "
                                                                       "(with scale_low; astrometry.net only)"}},
        "required": ["path"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # the solver runs on the computer itself and no sandbox exists here: every run asks
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Plate-solve the sky photo {path}", path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.science.astronomy import astronomy_settings

        source = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not source.is_file():
            return ToolResult.failure(f"file not found: {source}")
        agent = _agent()
        services: SettingsView = context.services
        statuses = {s.dependency.key: s for s in dependencies.check(
            [d for d in agent.dependencies if d.key in ("astrometry_net", "astap")], services.settings)}
        order = ("astap", "astrometry_net") if dependencies.current_os() != "linux" else ("astrometry_net", "astap")
        chosen = next((statuses[k] for k in order if k in statuses and statuses[k].installed), None)
        if chosen is None:
            missing = [statuses[k].dependency for k in order if k in statuses]
            return ToolResult.failure("No plate solver is installed:\n" + "\n".join(
                dependencies.missing_message(dep) for dep in missing))
        outputs = context.workspace / "outputs"
        folder = _free_folder(outputs, "platesolve_" + re.sub(r"[^\w\-]+", "_", source.stem)[:40])
        timeout = float(astronomy_settings(services.settings).plate_solve_timeout_s)
        await context.status(msg("Plate solving with {solver}", solver=chosen.dependency.label))
        try:
            solution = await asyncio.wait_for(_solve(chosen.dependency.key, chosen.found, source, folder, arguments),
                                              timeout=timeout)
        except asyncio.TimeoutError:
            return ToolResult.failure(f"{chosen.dependency.label} did not solve the image within {timeout:g} s "
                                      "(astronomy.plate_solve_timeout_s): give hints (ra, dec, scale)")
        if not solution.get("solved"):
            return ToolResult.failure(f"{chosen.dependency.label} could not solve the image: "
                                      f"{solution.get('detail', '')[-500:]}")
        field = max(float(solution.get("field_deg") or 1.0), 0.2)
        stars = await compute(context, "stars_in_field", {"ra": solution["ra"], "dec": solution["dec"],
                                                          "radius_deg": field / 2 * 1.2}, {})
        text = (f"Solved with {chosen.dependency.label} ({chosen.found}). Centre RA {solution['ra']:.5f}°, "
                f"Dec {solution['dec']:.5f}°; " + ", ".join(f"{k} {v}" for k, v in solution.items()
                                                          if k not in ("solved", "ra", "dec", "detail")))
        text += "\nOutputs: " + str(folder)
        text += "\n" + (stars.output if stars.ok else f"(field objects not listed: {stars.output})")
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars),
                          files=[p for p in folder.iterdir() if p.is_file()][:10])


def _free_folder(parent: Path, stem: str) -> Path:
    return free_folder(parent, stem)


async def _run(command: list[str]) -> tuple[int, str]:
    """
    Runs a plate solver; on the time limit (asyncio.wait_for cancels it) or a stopped turn the WHOLE process tree goes
    (solve-field starts astrometry-engine and image2xy as children) and is waited for, so no orphan keeps the CPU.
    """
    from engine.core.platform.os_support import kill_tree

    try:
        process = await spawn.start(*command, stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        return 127, f"{Path(command[0]).name} could not start: {exc}"
    try:
        output, _ = await process.communicate()
    except asyncio.CancelledError:
        try:
            kill_tree(process.pid)
        except (ProcessLookupError, PermissionError):
            pass
        await asyncio.shield(process.wait())
        raise
    return process.returncode or 0, output.decode("utf-8", errors="replace")


async def _solve(solver: str, program: str, source: Path, folder: Path, hints: dict) -> dict:
    """Runs the solver (results only in `folder`) and reads its solution."""
    if solver == "astrometry_net":
        command = [program, "--no-plots", "--dir", str(folder), "--new-fits", "none", "--corr", "none",
                   "--rdls", "none", "--match", "none", "--index-xyls", "none", "--temp-axy"]
        if hints.get("ra") is not None and hints.get("dec") is not None:
            command += ["--ra", str(hints["ra"]), "--dec", str(hints["dec"]),
                        "--radius", str(hints.get("radius_deg") or 10)]
        if hints.get("scale_low") and hints.get("scale_high"):
            command += ["--scale-units", "arcsecperpix", "--scale-low", str(hints["scale_low"]),
                        "--scale-high", str(hints["scale_high"])]
        code, output = await _run(command + [str(source)])
        return parse_solve_field(output)
    command = [program, "-f", str(source), "-o", str(folder / source.stem)]
    if hints.get("ra") is not None and hints.get("dec") is not None:
        command += ["-ra", str(float(hints["ra"]) / 15), "-spd", str(float(hints["dec"]) + 90),
                    "-r", str(hints.get("radius_deg") or 30)]
    code, output = await _run(command)
    ini = folder / (source.stem + ".ini")
    return parse_astap_ini(ini.read_text(encoding="utf-8", errors="replace") if ini.exists() else "", output)


def parse_solve_field(output: str) -> dict:
    """The solution printed by astrometry.net's solve-field."""
    centre = re.search(r"Field center: \(RA,Dec\) = \(([-\d.]+), ([-\d.]+)\) deg", output)
    if not centre:
        return {"solved": False, "detail": output}
    out = {"solved": True, "ra": float(centre.group(1)), "dec": float(centre.group(2)), "detail": ""}
    size = re.search(r"Field size: ([\d.]+) x ([\d.]+) (degrees|arcminutes|arcseconds)", output)
    if size:
        factor = {"degrees": 1, "arcminutes": 1 / 60, "arcseconds": 1 / 3600}[size.group(3)]
        out["field_deg"] = round(max(float(size.group(1)), float(size.group(2))) * factor, 4)
        out["field_size"] = f"{size.group(1)} x {size.group(2)} {size.group(3)}"
    rotation = re.search(r"Field rotation angle: up is ([-\d.]+) degrees (E|W) of N", output)
    if rotation:
        out["rotation"] = f"up is {rotation.group(1)}° {rotation.group(2)} of N"
    scale = re.search(r"pixel scale ([\d.]+) arcsec/pix", output)
    if scale:
        out["pixel_scale_arcsec"] = float(scale.group(1))
    return out


def parse_astap_ini(ini: str, output: str = "") -> dict:
    """The solution ASTAP writes in <name>.ini (PLTSOLVD, CRVAL1/2, CDELT1/2, CROTA2)."""
    values = dict(re.findall(r"^\s*([A-Z0-9_]+)\s*=\s*([^\n]+?)\s*$", ini, flags=re.MULTILINE))
    if values.get("PLTSOLVD", "F").upper().startswith("F") or "CRVAL1" not in values:
        return {"solved": False, "detail": (values.get("ERROR") or output)}
    out = {"solved": True, "ra": float(values["CRVAL1"]), "dec": float(values["CRVAL2"]), "detail": ""}
    if "CDELT1" in values:
        out["pixel_scale_arcsec"] = round(abs(float(values["CDELT1"])) * 3600, 3)
    if "CROTA2" in values:
        out["rotation"] = f"{float(values['CROTA2']):.2f}°"
    if "CDELT1" in values and values.get("NAXIS1"):
        out["field_deg"] = round(abs(float(values["CDELT1"])) * float(values["NAXIS1"]), 4)
    return out
