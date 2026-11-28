"""
Helper run in the agent's Python environment (not in the engine): the computations of the Astronomy agent's tools
(engine/domains/science/astronomy/tools.py). astropy, numpy, matplotlib and sgp4 live in the agent environment, so the engine
runs this script in the task sandbox (network off, nothing of the user's readable except the files named in the
request) with one JSON request and reads one JSON answer back. The science is in pylib/carlegid_astro/ (also
importable by run_python), the charts in pylib/carlegid_astro_plot.py.

Request: {"operation": ..., "args": {...}, "place": {latitude, longitude, elevation, timezone, name} | null,
          "ephemeris_file": path | "", "star_catalogue": path | "", "outputs": folder for the files, "ffmpeg": path}
Answer (last stdout line): "CARLEGID_ASTRO_RESULT {json}" = {"ok", "result", "notes", "files", "ephemeris", "error",
          "missing"}

Operations: see COMPUTE and EXPORT below. Files are written only into "outputs" and never overwrite (a free name).

Usage:
    python astronomy_engine.py '<json request>'
"""

from __future__ import annotations

import json
import os
import re
import sys

MARKER = "CARLEGID_ASTRO_RESULT "
PYLIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")
if PYLIB not in sys.path:
    sys.path.insert(0, PYLIB)

COMPUTE = ("earth", "sun", "day_length", "seasons", "equation_of_time", "time", "calendar", "easter", "coordinates",
           "polaris_latitude", "moon", "moon_phases", "eclipses", "ephemeris", "rise_set", "tonight", "planets",
           "milankovitch", "sundial", "star", "tides", "satellite_passes", "today", "stars_in_field",
           "small_body", "meteor_showers")
EXPORT = ("sky_chart", "sun_path_chart", "day_length_chart", "analemma_chart", "sky_animation", "sundial_drawing",
          "calendar_ics", "ephemeris_csv", "eclipse_path", "stellarium_script", "tide_chart")
NEEDS_PLACE = {"sun", "day_length", "rise_set", "tonight", "satellite_passes", "sky_chart", "sun_path_chart",
               "day_length_chart", "sky_animation"}


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


def clean(value):
    """JSON-safe copy without the private keys (astropy Times) of carlegid_astro's results."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def free_path(folder: str, stem: str, suffix: str) -> str:
    os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^\w\-]+", "_", stem).strip("_")[:60] or "astronomy"
    candidate, number = os.path.join(folder, stem + suffix), 2
    while os.path.exists(candidate):
        candidate, number = os.path.join(folder, f"{stem}_{number}{suffix}"), number + 1
    return candidate


def _float(args: dict, key: str, default=None):
    value = args.get(key, default)
    return None if value is None or value == "" else float(value)


def _year(args: dict) -> int:
    import datetime as dt
    return int(args.get("year") or dt.date.today().year)


def _range(args: dict, place, days_default: float = 31.0):
    import astropy.units as u
    import carlegid_astro as ga

    zone = place.timezone if place else ""
    start = ga.parse_time(args.get("start") or args.get("time"), zone)
    stop = ga.parse_time(args["stop"], zone) if args.get("stop") else start + float(args.get("days") or days_default) * u.day
    if stop <= start:
        raise ga.AstroError("stop must be after start")
    return start, stop


def compute(operation: str, args: dict, place):
    """The result of one COMPUTE operation (dicts / lists, private keys kept for the exports)."""
    import astropy.units as u
    import carlegid_astro as ga

    if operation in NEEDS_PLACE and place is None:
        raise ga.AstroError("this needs a place: latitude and longitude (and the time zone), or the home place set "
                            "in Settings (astronomy.latitude / longitude)")
    zone = place.timezone if place else ""
    if operation == "earth":
        return ga.earth_facts(_float(args, "latitude", place.latitude if place else 45.0), _float(args, "height_m", 0.0))
    if operation == "sun":
        return ga.sun_day(place, args.get("date") or "")
    if operation == "day_length":
        return {"place": place.describe(), "rows": ga.day_length_year(place, _year(args), int(args.get("step_days") or 7))}
    if operation == "seasons":
        return ga.seasons(_year(args), place)
    if operation == "equation_of_time":
        if args.get("time"):
            t = ga.parse_time(args["time"], zone)
            return {"time": ga.stamp(t, place), "equation_of_time_minutes": round(ga.equation_of_time(t), 3),
                    "meaning": "sundial (apparent solar time) minus clock mean solar time"}
        return {"year": _year(args), "rows": ga.equation_of_time_year(_year(args), int(args.get("step_days") or 7))}
    if operation == "time":
        return ga.time_scales(args.get("time"), place)
    if operation == "calendar":
        return ga.convert_calendar(str(args.get("date") or ""), str(args.get("calendar") or "gregorian").lower())
    if operation == "easter":
        first = _year(args)
        last = int(args.get("to_year") or first)
        if last - first > 200:
            raise ga.AstroError("at most 200 years at a time")
        return [ga.easter(y) for y in range(first, last + 1)]
    if operation == "coordinates":
        return ga.convert_coordinates(args, place)
    if operation == "polaris_latitude":
        longitude = _float(args, "longitude", place.longitude if place else None)
        if longitude is None or args.get("altitude") is None:
            raise ga.AstroError("give the measured altitude of Polaris, the time and the longitude")
        return ga.latitude_from_polaris(float(args["altitude"]), args.get("time"), longitude,
                                        bool(args.get("refraction_corrected", False)))
    if operation == "moon":
        return ga.moon_info(args.get("time"), place)
    if operation == "moon_phases":
        start, stop = _range(args, place)
        if (stop - start).to_value(u.day) > 800:
            raise ga.AstroError("at most about two years of phases at a time")
        return ga.moon_phases(start, stop, place)
    if operation == "eclipses":
        start, stop = _range(args, place, 366.0)
        kinds = tuple(args.get("kinds") or ("solar", "lunar"))
        return ga.eclipses(start, stop, place, kinds)
    if operation == "ephemeris":
        start, stop = _range(args, place, 7.0)
        return {"object": args.get("object"), "rows": ga.ephemeris(args.get("object") or "", start, stop,
                                                                  float(args.get("step_hours") or 24), place)}
    if operation == "rise_set":
        start, stop = _range(args, place, 1.0)
        if (stop - start).to_value(u.day) > 62:
            raise ga.AstroError("at most 62 days at a time")
        name = args.get("object") or "sun"
        events = ga.rise_set(name, place, start, stop) + ga.transits(name, place, start, stop)
        events.sort(key=lambda e: e["_t"].jd)
        return {"object": name, "place": place.describe(), "events": events}
    if operation == "tonight":
        return ga.tonight(place, args.get("date") or "", float(args.get("min_altitude") or 15),
                          float(args.get("magnitude_limit") or 2.5))
    if operation == "planets":
        t = ga.parse_time(args.get("time"), zone)
        return {"time": ga.stamp(t, place), "planets": [{"planet": name.title(), **ga.body_state(name, t, place)}
                                                         for name in ga.PLANETS]}
    if operation == "milankovitch":
        return ga.milankovitch(float(args.get("year") or 2000))
    if operation == "sundial":
        if place is None and args.get("latitude") is None:
            raise ga.AstroError("a sundial needs the place's latitude and longitude")
        latitude = _float(args, "latitude", place.latitude if place else None)
        longitude = _float(args, "longitude", place.longitude if place else 0.0)
        hours = args.get("hours") or (6, 18)
        design = ga.sundial(latitude, longitude, str(args.get("kind") or "horizontal"),
                            float(args.get("wall_azimuth") or 180), _float(args, "zone_meridian"),
                            (int(hours[0]), int(hours[1])), float(args.get("gnomon_height") or 1.0))
        design["equation_of_time_table"] = ga.equation_of_time_year(_year(args), 15)
        return design
    if operation == "star":
        star = ga.find_star(str(args.get("name") or args.get("object") or ""))
        if star is None:
            raise ga.AstroError(f"{args.get('name')!r} is not in the embedded list of bright stars and deep-sky objects")
        out = dict(star)
        if place is not None:
            out["position"] = ga.convert_coordinates({"object": star["name"], "time": args.get("time")}, place)
        return out
    if operation == "tides":
        constituents = args.get("constituents") or []
        if not constituents:
            raise ga.AstroError("give the harmonic constituents: [{name, amplitude, phase (Greenwich phase lag G, deg)}]")
        return ga.tide_prediction(constituents, args.get("start") or args.get("time"), float(args.get("hours") or 48),
                                  float(args.get("step_minutes") or 10), float(args.get("datum_offset") or 0), zone)
    if operation == "today":
        moon = ga.moon_info(args.get("time") or args.get("date"), place)
        keep = ("phase", "illuminated_percent", "age_days", "next_phases", "rise_set_today", "time")
        out = {"moon": {k: moon[k] for k in keep if k in moon}}
        if place is not None:
            sun = ga.sun_day(place, args.get("date") or "")
            out["sun"] = {k: sun.get(k) for k in ("place", "date", "sunrise", "sunset", "solar_noon", "day_length",
                                                  "twilight", "polar")}
        return out
    if operation == "stars_in_field":
        from astropy.coordinates import SkyCoord, get_constellation
        import astropy.units as u

        centre = SkyCoord(float(args["ra"]) * u.deg, float(args["dec"]) * u.deg, frame="icrs")
        radius = float(args.get("radius_deg") or 2.0)
        rows = ga.star_table()
        coords = SkyCoord([r["ra"] for r in rows] * u.deg, [r["dec"] for r in rows] * u.deg, frame="icrs")
        separation = centre.separation(coords).deg
        inside = [{**{k: rows[i][k] for k in ("name", "kind", "constellation", "mag", "notes")},
                   "offset_deg": round(float(separation[i]), 3)} for i in range(len(rows)) if separation[i] <= radius]
        return {"centre_constellation": str(get_constellation(centre)), "radius_deg": radius,
                "objects": sorted(inside, key=lambda r: r["mag"])}
    if operation == "satellite_passes":
        if not args.get("tle"):
            raise ga.AstroError("no TLE given")
        return ga.satellite_passes(args["tle"], place, args.get("start") or args.get("time"),
                                   float(args.get("days") or 3), float(args.get("min_altitude") or 10),
                                   bool(args.get("visible_only", False)))
    if operation == "small_body":
        import carlegid_astro_small as gs

        elements = args.get("elements") or args.get("mpc_line")
        if not elements:
            raise ga.AstroError("give the orbital elements (elements {e, q|a, i, node, peri, tp | m + epoch}) or one "
                                "line of MPCORB.DAT / CometEls.txt (mpc_line)")
        return gs.small_body(elements, args, place)
    if operation == "meteor_showers":
        import carlegid_astro_small as gs

        return gs.meteor_showers(_year(args), place, str(args.get("shower") or ""))
    raise ga.AstroError(f"unknown operation {operation!r}")


def _events_for_ics(source: str, result, place) -> list[dict]:
    """Calendar events from the result of moon_phases / eclipses / seasons / satellite_passes / rise_set."""
    where = (place.name or f"{place.latitude:.3f}, {place.longitude:.3f}") if place else ""
    events = []
    if source == "moon_phases":
        for e in result:
            events.append({"title": e["event"].title(), "start": e["utc"], "description": "Computed by CarlEgid (astropy)"})
    elif source == "seasons":
        for e in result["events"]:
            events.append({"title": e["event"].title(), "start": e["utc"], "description": "Computed by CarlEgid (astropy)"})
    elif source == "eclipses":
        for e in result:
            title = f"{e['kind'].title()} {e['type']} eclipse"
            description = f"Greatest eclipse {e['greatest_eclipse']['utc']}"
            start, end = e["greatest_eclipse"]["utc"], None
            local = e.get("local")
            if local and local.get("contacts"):
                contacts = list(local["contacts"].values())
                start, end = contacts[0]["utc"], contacts[-1]["utc"]
                description += f"; at {where}: {local['kind_at_place']}, magnitude {local['magnitude']}"
            elif e.get("contacts"):
                contacts = list(e["contacts"].values())
                start, end = contacts[0]["utc"], contacts[-1]["utc"]
            events.append({"title": title, "start": start, "end": end, "description": description, "location": where})
    elif source == "satellite_passes":
        for p in result["passes"]:
            events.append({"title": f"{result['satellite']} pass (max {p['culmination']['altitude']}°)",
                           "start": p["rise"]["utc"], "end": p["set"]["utc"], "location": where,
                           "description": f"Rises {p['rise']['direction']}, highest {p['culmination']['direction']} at "
                                          f"{p['culmination']['altitude']}°, sets {p['set']['direction']}; "
                                          f"visible to the eye: {'yes' if p['visible_to_the_eye'] else 'no'}"})
    elif source == "rise_set":
        for e in result["events"]:
            events.append({"title": f"{str(result['object']).title()} {e['event']}", "start": e["utc"],
                           "location": where})
    else:
        import carlegid_astro as ga
        raise ga.AstroError("calendar_ics: source is moon_phases, eclipses, seasons, satellite_passes or rise_set")
    return events


def export(operation: str, args: dict, place, outputs: str, ffmpeg: str = "") -> tuple[dict, list[str]]:
    """Files: charts (PNG / SVG / PDF), animations (GIF / MP4), .ics, .csv, GeoJSON, Stellarium .ssc."""
    import csv
    import carlegid_astro as ga

    if operation in NEEDS_PLACE and place is None:
        raise ga.AstroError("this needs a place: latitude and longitude (and the time zone)")
    name = str(args.get("filename") or operation)
    fmt = str(args.get("format") or "png").lower().lstrip(".")
    if operation in ("sky_chart", "sun_path_chart", "day_length_chart", "analemma_chart", "tide_chart") \
            and fmt not in ("png", "svg", "pdf"):
        raise ga.AstroError("format: png, svg or pdf")
    if operation == "sky_chart":
        import carlegid_astro_plot as plot
        path = free_path(outputs, name, "." + fmt)
        return plot.sky_chart(place, args.get("time"), path, float(args.get("magnitude_limit") or 4.5)), [path]
    if operation == "sun_path_chart":
        import carlegid_astro_plot as plot
        path = free_path(outputs, name, "." + fmt)
        return plot.sun_path_chart(place, _year(args), path), [path]
    if operation == "day_length_chart":
        import carlegid_astro_plot as plot
        path = free_path(outputs, name, "." + fmt)
        return plot.day_length_chart(place, _year(args), path), [path]
    if operation == "analemma_chart":
        import carlegid_astro_plot as plot
        path = free_path(outputs, name, "." + fmt)
        return plot.analemma_chart(_year(args), path), [path]
    if operation == "sky_animation":
        import carlegid_astro_plot as plot
        if fmt not in ("gif", "mp4"):
            fmt = "gif"
        if fmt == "mp4" and not ffmpeg:
            raise ga.AstroError("MP4 needs FFmpeg, which was not found: use format gif")
        path = free_path(outputs, name, "." + fmt)
        return plot.sky_animation(place, args.get("start") or args.get("time"), float(args.get("hours") or 8), path,
                                  int(args.get("frames") or 48), ffmpeg), [path]
    if operation == "sundial_drawing":
        design = compute("sundial", args, place)
        path = free_path(outputs, name, ".svg")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(ga.sundial_svg(design))
        table = free_path(outputs, name + "_hour_lines", ".csv")
        with open(table, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time", "angle_deg_from_noon_line"])
            for line in design["hour_lines"]:
                writer.writerow([line["time"], "" if line.get("angle_deg") is None else line["angle_deg"]])
        return design, [path, table]
    if operation == "calendar_ics":
        source = str(args.get("source") or "")
        result = compute(source, args, place) if source in COMPUTE else None
        events = _events_for_ics(source, result, place)
        if not events:
            return {"events": 0, "note": "nothing to put in the calendar"}, []
        path = free_path(outputs, name, ".ics")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(ga.ics(events, str(args.get("calendar_name") or "CarlEgid astronomy")))
        return {"events": len(events), "first": events[0], "computed": clean(result)}, [path]
    if operation == "ephemeris_csv":
        result = compute("ephemeris", args, place)
        rows = result["rows"]
        path = free_path(outputs, name, ".csv")
        keys = list(dict.fromkeys(k for row in rows for k in row))
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys)
            writer.writeheader()
            writer.writerows(rows)
        return {"rows": len(rows), "first": rows[0] if rows else None, "last": rows[-1] if rows else None}, [path]
    if operation == "eclipse_path":
        start, stop = _range(args, place, 366.0)
        found = [e for e in ga.eclipses(start, stop, None, ("solar",)) if e.get("_central")]
        if not found:
            return {"eclipses": 0, "note": "no central solar eclipse in the interval"}, []
        files, summary = [], []
        for eclipse in found:
            points = ga.central_line(eclipse, float(args.get("step_minutes") or 2))
            label = f"{eclipse['kind']}_solar_eclipse_{eclipse['greatest_eclipse']['utc'][:10]}"
            feature = {"type": "Feature", "properties": {"name": label.replace("_", " "), "kind": eclipse["kind"],
                                                           "greatest_eclipse_utc": eclipse["greatest_eclipse"]["utc"],
                                                           "gamma": eclipse["gamma"], "magnitude": eclipse["magnitude"],
                                                           "times_utc": [p[2] for p in points]},
                       "geometry": {"type": "LineString", "coordinates": [[p[1], p[0]] for p in points]}}
            point = {"type": "Feature", "properties": {"name": "greatest eclipse"},
                     "geometry": {"type": "Point", "coordinates": [eclipse["greatest_point"]["longitude"],
                                                                   eclipse["greatest_point"]["latitude"]]}}
            path = free_path(outputs, args.get("filename") or label, ".geojson")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"type": "FeatureCollection", "features": [feature, point]}, handle, indent=1)
            files.append(path)
            summary.append({**clean(eclipse), "central_line_points": len(points),
                            "path_start": points[0] if points else None, "path_end": points[-1] if points else None})
        ga.note("eclipse path: the central line only (where the shadow axis meets the WGS84 ellipsoid); the limits of "
                "the umbra / antumbra are not drawn")
        return {"eclipses": summary}, files
    if operation == "stellarium_script":
        path = free_path(outputs, name, ".ssc")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(ga.stellarium_script(place, args.get("time"), str(args.get("object") or ""),
                                              float(args.get("fov") or 60)))
        return {"script": os.path.basename(path)}, [path]
    if operation == "tide_chart":
        import carlegid_astro_plot as plot
        result = compute("tides", args, place)
        path = free_path(outputs, name, "." + fmt)
        plot.tide_chart(result["_times"], result["_level"], path)
        return {k: v for k, v in result.items() if k != "series"}, [path]
    raise ga.AstroError(f"unknown export {operation!r}")


def main(raw: str) -> dict:
    request = json.loads(raw)
    operation = str(request.get("operation") or "")
    try:
        import numpy  # noqa: F401
        import astropy  # noqa: F401
    except ImportError as exc:
        return {"ok": False, "missing": exc.name, "error": str(exc)}
    import carlegid_astro as ga

    ga.take_notes()
    try:
        ephemeris = ga.setup(str(request.get("ephemeris_file") or ""))
        if request.get("star_catalogue"):
            try:
                ga.load_catalogue(str(request["star_catalogue"]))
            except Exception as exc:                      # the embedded list still works
                ga.note(f"star catalogue not read ({exc}): the embedded bright-star list is used")
        place = ga.place_from(request.get("place"))
        args = request.get("args") or {}
        files: list[str] = []
        if operation in COMPUTE:
            result = compute(operation, args, place)
        elif operation in EXPORT:
            result, files = export(operation, args, place, str(request.get("outputs") or "."), str(request.get("ffmpeg") or ""))
        else:
            raise ga.AstroError(f"unknown operation {operation!r}")
        return {"ok": True, "result": clean(result), "files": files, "notes": ga.take_notes(),
                "ephemeris": ga.ephemeris_label() if ephemeris else ""}
    except ImportError as exc:
        return {"ok": False, "missing": exc.name, "error": str(exc)}
    except (ga.AstroError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "error": str(exc), "notes": ga.take_notes()}


if __name__ == "__main__":
    try:
        reply(main(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()))
    except Exception as exc:                              # never a traceback without the marker
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
