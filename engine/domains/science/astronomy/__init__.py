"""
Engine side of the Astronomy agent (engine/domains/science/astronomy/agent.py): where the observer is, how the
computations run, and the online sources it may use.

  - the place: the coordinates given in the call, else the home place of Settings (astronomy.latitude / longitude /
    timezone), else the approximate place of the public IP already known to CarlEgid (location awareness: nothing is
    requested for this), always said in the result; the time zone defaults to the system's;
  - the computations: engine/sandbox/helpers/astronomy_engine.py in the AGENT's Python (agent.python_executable, where
    astropy / numpy / matplotlib / sgp4 live), in the task sandbox with the network OFF, nothing of the user's
    readable except the ephemeris and star-catalogue files of the settings, results written only into the chat's
    outputs folder (never overwriting);
  - online (declared to the user, engine/domains/framework/online.py): satellite elements (TLE) from CelesTrak, tide
    harmonic constants from NOAA CO-OPS and the orbital elements of comets / asteroids from the JPL Small-Body
    Database, fetched by the engine (bounded size, timeout) and handed to the helper as data. Nothing else goes online: positions, eclipses and ephemerides are computed offline.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.service_views import Presence, SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "astronomy_engine.py"
MARKER = "CARLEGID_ASTRO_RESULT "
TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR={norad}&FORMAT=TLE"
NOAA_HARCON_URL = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations/{station}/harcon.json?units=metric"
SBDB_URL = "https://ssd-api.jpl.nasa.gov/sbdb.api?sstr={query}&phys-par=1"
MAX_ONLINE_BYTES = 512 * 1024
ONLINE_TIMEOUT_S = 20.0
# Well-known satellites by name (NORAD catalogue numbers)
SATELLITES = {"iss": 25544, "zarya": 25544, "stazione spaziale": 25544, "space station": 25544, "tiangong": 48274,
              "css": 48274, "hubble": 20580, "hst": 20580}


class AstronomyError(RuntimeError):
    """A computation or a fetch that did not succeed (the message is for the model / the user)."""


def astronomy_settings(settings: Any):
    from engine.core.settings import AstronomySettings
    return getattr(settings, "astronomy", None) or AstronomySettings()


# --------------------------------------------------------------------------- #
# The place
# --------------------------------------------------------------------------- #

def system_timezone() -> str:
    """The IANA time zone of this computer ("" when it cannot be named: then UTC)."""
    from zoneinfo import ZoneInfo

    candidates = [os.environ.get("TZ", "")]
    try:
        candidates.append(os.path.realpath("/etc/localtime").split("zoneinfo/")[-1])
    except OSError:
        pass
    for name in candidates:
        name = (name or "").lstrip(":")
        if name and "/" in name:
            try:
                ZoneInfo(name)
                return name
            except Exception:
                continue
    return ""


@dataclass
class ResolvedPlace:
    data: dict | None                 # what the helper reads (latitude, longitude, elevation, timezone, name)
    source: str = ""                  # where it comes from, said in the result
    notes: list[str] = field(default_factory=list)


def resolve_place(arguments: dict, services: Presence) -> ResolvedPlace:
    """The observer: the call's coordinates, else Settings' home place, else the IP-based place already known."""
    options = astronomy_settings(services.settings)
    latitude, longitude = arguments.get("latitude"), arguments.get("longitude")
    elevation = arguments.get("elevation_m")
    name = str(arguments.get("place_name") or "")
    zone = str(arguments.get("timezone") or "")
    source = "the coordinates given"
    if latitude is None or longitude is None:
        if options.latitude is not None and options.longitude is not None:
            latitude, longitude = options.latitude, options.longitude
            elevation = options.elevation_m if elevation is None else elevation
            name = name or options.place_name or "home"
            zone = zone or options.timezone
            source = "the home place of Settings (astronomy)"
        else:
            # Location awareness keeps the last IP geolocation in memory: reused, never requested from here
            report = getattr(getattr(services, "location", None), "_report", None)
            if report is not None and getattr(report, "latitude", None) is not None:
                latitude, longitude = report.latitude, report.longitude
                name = name or ", ".join(p for p in (report.city, report.country) if p)
                source = ("the APPROXIMATE place of this computer's public IP (city level: give the exact "
                          "coordinates or set the home place in Settings for precise times)")
    if latitude is None or longitude is None:
        return ResolvedPlace(None, "", ["no place known: give latitude and longitude, or set the home place in "
                                        "Settings (astronomy.latitude / astronomy.longitude)"])
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return ResolvedPlace(None, "", [f"invalid coordinates {latitude!r}, {longitude!r}"])
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 360):
        return ResolvedPlace(None, "", [f"coordinates out of range: latitude {latitude:g} (-90..90), longitude "
                                        f"{longitude:g} (-180..180)"])
    if longitude > 180:
        longitude -= 360                              # 0..360 east longitudes as -180..180
    zone = zone or options.timezone or system_timezone()
    return ResolvedPlace({"latitude": latitude, "longitude": longitude, "elevation": float(elevation or 0),
                          "timezone": zone, "name": name}, source)


# --------------------------------------------------------------------------- #
# The helper, sandboxed
# --------------------------------------------------------------------------- #

def _existing(path_text: str) -> Path | None:
    if not path_text:
        return None
    path = Path(os.path.expanduser(str(path_text)))
    return path if path.exists() else None


async def run_helper(context: Any, operation: str, args: dict, place: dict | None,
                     timeout_s: float | None = None, extra_readable: list[Path] | None = None) -> dict:
    """
    Runs one operation of the helper in the agent's Python, sandboxed (network off). Returns the helper's answer
    ({"ok", "result", "files", "notes", "ephemeris", "error", "missing"}); AstronomyError when it could not run.
    """
    from engine.core.platform.program_paths import which
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    options = astronomy_settings(settings)
    python = Path(str(settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    ephemeris = _existing(options.ephemeris_file)
    catalogue = _existing(options.star_catalogue)
    ffmpeg = which("ffmpeg") if operation == "sky_animation" else None
    readable = [HELPER.parent, python_prefix(python)] + [p for p in (ephemeris, catalogue) if p is not None]
    if ffmpeg:
        readable.append(Path(ffmpeg).resolve().parent)
    readable += list(extra_readable or [])
    request = {"operation": operation, "args": args, "place": place, "outputs": str(outputs),
               "ephemeris_file": str(ephemeris or ""), "star_catalogue": str(catalogue or ""),
               "ffmpeg": str(ffmpeg or "")}
    limit = float(timeout_s or options.timeout_s)
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, cwd=context.workspace, network=False,
                    include_project=False, timeout_s=limit)
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              context.workspace, limit, workspace=context.workspace, label=f"astronomy {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise AstronomyError(f"the computation took longer than {limit:g} s (astronomy.timeout_s) and was stopped: "
                             "ask for a shorter interval or a larger step")
    raise AstronomyError(f"the agent's Python ({python}) could not run the computation (exit {run.code}): "
                         f"{run.output.strip()[-600:]}" + (f"\n{run.note()}" if run.note() else ""))


# --------------------------------------------------------------------------- #
# Online sources (the caller declares / asks first: online.ensure_online)
# --------------------------------------------------------------------------- #

async def fetch_text(url: str, max_bytes: int | None = None, user_agent: str = "") -> str:
    """A small public document (bounded size and time; the Geography agent passes its own limit and user agent)."""
    import httpx

    from engine.core.platform.bounded_download import DownloadTooLarge, read_limited

    limit = int(max_bytes or MAX_ONLINE_BYTES)
    headers = {"User-Agent": user_agent or "CarlEgid/1.0 (local assistant; astronomy data)"}
    async with httpx.AsyncClient(timeout=ONLINE_TIMEOUT_S, follow_redirects=True, headers=headers) as client:
        async with client.stream("GET", url) as response:
            if response.status_code >= 400:
                raise AstronomyError(f"{url} answered HTTP {response.status_code}")
            try:
                body = await read_limited(response, limit)
            except DownloadTooLarge:
                raise AstronomyError(f"{url}: answer too large") from None
    return body.decode("utf-8", errors="replace")


def norad_number(satellite: str | int | None) -> int:
    """The NORAD catalogue number of a satellite given by number or by a known name (default: the ISS)."""
    text = str(satellite or "iss").strip().lower()
    if re.fullmatch(r"\d{1,9}", text):
        return int(text)
    for name, number in SATELLITES.items():
        if name in text:
            return number
    raise AstronomyError(f"unknown satellite {satellite!r}: give its NORAD catalogue number (e.g. 25544 for the ISS) "
                         "or its TLE")


TLE_FILE_SUFFIXES = (".tle", ".3le", ".txt")
MAX_TLE_FILE_BYTES = 4 * 1024 * 1024


def tle_file_reference(text: str) -> bool:
    """True when the tle argument names a file (one line ending in .tle / .3le / .txt) instead of holding elements."""
    text = str(text or "").strip()
    return bool(text) and "\n" not in text and not text.startswith(("1 ", "2 ")) and \
        text.lower().endswith(TLE_FILE_SUFFIXES)


def tle_from_file(path: Path, satellite: str | int | None = None) -> tuple[str, str]:
    """
    (the element set, where it came from) of a TLE / 3LE file (a CelesTrak group file holds hundreds): the one of
    the satellite asked (NORAD number, or a name contained in the set's name line), else the first one.
    """
    path = Path(path)
    if not path.is_file():
        raise AstronomyError(f"TLE file not found: {path}")
    if path.stat().st_size > MAX_TLE_FILE_BYTES:
        raise AstronomyError(f"{path.name} is larger than {MAX_TLE_FILE_BYTES // 1024 // 1024} MB: not a TLE file")
    lines = [line.rstrip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    sets = []
    for k in range(len(lines) - 1):
        if lines[k].startswith("1 ") and lines[k + 1].startswith("2 "):
            name = lines[k - 1].strip() if k > 0 and not lines[k - 1].startswith(("1 ", "2 ")) else ""
            sets.append((name.lstrip("0 ").strip(), lines[k][2:7].strip(), [*([name] if name else []), lines[k],
                                                                             lines[k + 1]]))
    if not sets:
        raise AstronomyError(f"{path.name}: no two-line element set (lines starting with '1 ' and '2 ')")
    wanted = str(satellite or "").strip().lower()
    chosen = sets[0]
    if wanted:
        if re.fullmatch(r"\d{1,9}", wanted):
            match = [s for s in sets if s[1].lstrip("0") == wanted.lstrip("0")]
        else:
            match = [s for s in sets if wanted in s[0].lower()]
            if not match and wanted in SATELLITES:
                match = [s for s in sets if s[1].lstrip("0") == str(SATELLITES[wanted])]
        if not match:
            raise AstronomyError(f"{path.name}: no element set of {satellite!r} among its {len(sets)} sets")
        chosen = match[0]
    label = chosen[0] or f"NORAD {chosen[1]}"
    return "\n".join(chosen[2]) + "\n", f"the file {path.name} ({label}; {len(sets)} sets in the file)"


async def fetch_tle(settings: Any, norad: int) -> str:
    options = astronomy_settings(settings)
    text = await fetch_text(str(options.tle_url or TLE_URL).format(norad=int(norad)))
    if "1 " not in text or "2 " not in text:
        raise AstronomyError(f"no element set for NORAD {norad} (the source answered: {text.strip()[:120]!r})")
    return text


async def fetch_tide_constants(station: str) -> list[dict]:
    """Harmonic constants of a NOAA tide station (amplitude in metres, phase_GMT = Greenwich phase lag)."""
    if not re.fullmatch(r"\d{5,9}", str(station or "").strip()):
        raise AstronomyError("NOAA station ids are numbers (e.g. 9414290 San Francisco)")
    data = json.loads(await fetch_text(NOAA_HARCON_URL.format(station=str(station).strip())))
    rows = data.get("HarmonicConstituents") or []
    constituents = [{"name": str(r.get("name") or "").upper(), "amplitude": float(r.get("amplitude") or 0),
                     "phase": float(r.get("phase_GMT") or 0)} for r in rows if r.get("name")]
    if not constituents:
        raise AstronomyError(f"NOAA station {station}: no harmonic constants published")
    return constituents


def parse_sbdb(data: dict) -> dict:
    """
    The osculating elements of a JPL Small-Body Database answer, in the helper's form (carlegid_astro_small):
    {name, kind, e, q | a, i, node, peri, tp | m + epoch (JD TDB), H, G | M1, K1, source}.
    """
    if not isinstance(data, dict):
        raise AstronomyError("the Small-Body Database answered something unexpected")
    if data.get("list"):
        names = ", ".join(str(item.get("name") or item.get("pdes") or "") for item in data["list"][:10])
        raise AstronomyError(f"several objects match: {names}. Ask which one (or give its designation).")
    orbit = data.get("orbit") or {}
    values: dict[str, float] = {}
    for item in orbit.get("elements") or []:
        try:
            values[str(item.get("name"))] = float(item.get("value"))
        except (TypeError, ValueError):
            continue
    if not {"e", "i", "om", "w"} <= values.keys() or not ("q" in values or "a" in values):
        raise AstronomyError(str(data.get("message") or "no orbital elements in the answer (unknown object?)"))
    obj = data.get("object") or {}
    kind = str(obj.get("kind") or "")
    out: dict[str, Any] = {"name": str(obj.get("fullname") or obj.get("des") or "object").strip(),
                           "kind": "comet" if kind.startswith("c") else "asteroid", "e": values["e"],
                           "i": values["i"], "node": values["om"], "peri": values["w"]}
    if "q" in values:
        out["q"] = values["q"]
    else:
        out["a"] = values["a"]
    if "tp" in values:
        out["tp"] = values["tp"]
    elif "ma" in values and orbit.get("epoch"):
        out["m"], out["epoch"] = values["ma"], float(orbit["epoch"])
    for item in data.get("phys_par") or []:
        if item.get("name") in ("H", "G", "M1", "K1"):
            try:
                out[str(item["name"])] = float(item.get("value"))
            except (TypeError, ValueError):
                pass
    out["source"] = (f"JPL Small-Body Database, solution {orbit.get('orbit_id') or '?'}, epoch JD "
                     f"{orbit.get('epoch') or '?'} TDB")
    return out


async def fetch_small_body(query: str) -> dict:
    """Orbital elements of a comet or asteroid by name or designation ("Ceres", "12P", "C/2023 A3")."""
    from urllib.parse import quote

    text = str(query or "").strip()
    if not text or len(text) > 80:
        raise AstronomyError("give the name or designation of the comet / asteroid")
    return parse_sbdb(json.loads(await fetch_text(SBDB_URL.format(query=quote(text)))))
