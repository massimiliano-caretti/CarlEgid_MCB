"""Mission files: GMAT scripts, CZML and KML ground tracks."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from engine.domains.engineering.astronautics.formats.common import FormatError

# --------------------------------------------------------------------------- #
# GMAT
# --------------------------------------------------------------------------- #

def gmat_script(name: str = "Sat", epoch: str = "01 Jan 2000 11:59:28.000", a_km: float = 7000.0, e: float = 0.001,
                i_deg: float = 51.6, raan_deg: float = 0.0, argp_deg: float = 0.0, ta_deg: float = 0.0,
                dry_mass_kg: float = 100.0, drag_area_m2: float = 1.0, cd: float = 2.2, duration_days: float = 1.0,
                gravity_degree: int = 4, drag: bool = True, report: str = "report.txt", step_s: float = 60.0) -> str:
    """A GMAT script: one spacecraft (Keplerian state), a force model (Earth gravity field, optional drag with
    JacchiaRoberts, Sun / Moon point masses), a propagation for a duration and a report of the state."""
    sat = re.sub(r"\W", "", name) or "Sat"
    gmat_epoch = _gmat_epoch(epoch)
    drag_lines = ("ForceModel.Drag.AtmosphereModel = JacchiaRoberts;\n" if drag else "")
    return f"""%----------------------------------------
% GMAT script written by CarlEgid (edit freely; run: GmatConsole --run <this file>)
%----------------------------------------
Create Spacecraft {sat};
{sat}.DateFormat = UTCGregorian;
{sat}.Epoch = '{gmat_epoch}';
{sat}.CoordinateSystem = EarthMJ2000Eq;
{sat}.DisplayStateType = Keplerian;
{sat}.SMA = {a_km:.6f};
{sat}.ECC = {e:.9f};
{sat}.INC = {i_deg:.6f};
{sat}.RAAN = {raan_deg:.6f};
{sat}.AOP = {argp_deg:.6f};
{sat}.TA = {ta_deg:.6f};
{sat}.DryMass = {dry_mass_kg:g};
{sat}.Cd = {cd:g};
{sat}.DragArea = {drag_area_m2:g};

Create ForceModel ForceModel;
ForceModel.CentralBody = Earth;
ForceModel.PrimaryBodies = {{Earth}};
ForceModel.PointMasses = {{Sun, Luna}};
ForceModel.GravityField.Earth.Degree = {int(gravity_degree)};
ForceModel.GravityField.Earth.Order = {int(gravity_degree)};
{drag_lines}
Create Propagator Prop;
Prop.FM = ForceModel;
Prop.Type = RungeKutta89;
Prop.InitialStepSize = {step_s:g};
Prop.Accuracy = 1e-11;

Create ReportFile Report;
Report.Filename = '{report}';
Report.Add = {{{sat}.UTCGregorian, {sat}.EarthMJ2000Eq.X, {sat}.EarthMJ2000Eq.Y, {sat}.EarthMJ2000Eq.Z, \
{sat}.Earth.Altitude, {sat}.Earth.SMA, {sat}.Earth.ECC}};

BeginMissionSequence;
Propagate Prop({sat}) {{{sat}.ElapsedDays = {duration_days:g}}};
"""


def _gmat_epoch(epoch: str) -> str:
    text = str(epoch or "").strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", text):
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        moment = moment.astimezone(timezone.utc) if moment.tzinfo else moment   # UTCGregorian (review 2026-10-29)
        return moment.strftime("%d %b %Y %H:%M:%S.") + f"{moment.microsecond // 1000:03d}"
    return text


def summarise_gmat(text: str) -> dict:
    """Objects created and the mission sequence commands of a GMAT script."""
    created: dict[str, list[str]] = {}
    commands: list[str] = []
    in_sequence = False
    for raw in str(text or "").splitlines():
        line = raw.split("%", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"Create\s+(\w+)\s+(.+?);?$", line)
        if match:
            created.setdefault(match.group(1), []).extend(n.strip(" ;") for n in match.group(2).split())
            continue
        if line.startswith("BeginMissionSequence"):
            in_sequence = True
            continue
        if in_sequence:
            commands.append(line.rstrip(";"))
    if not created:
        raise FormatError("no 'Create' statement: not a GMAT script")
    return {"objects": created, "mission_sequence": commands[:200]}


# --------------------------------------------------------------------------- #
# CZML / KML ground tracks
# --------------------------------------------------------------------------- #

def czml_track(points: list[dict], name: str = "Satellite", epoch: str = "") -> str:
    """CZML document (Cesium) with the time-tagged sub-satellite track [{t_s, lat_deg, lon_deg, altitude_km}]."""
    if not points:
        raise FormatError("no points")
    start = epoch or points[0].get("time") or "2000-01-01T12:00:00Z"
    stop_s = points[-1]["t_s"]
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    stop = (begin + timedelta(seconds=stop_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cartographic: list[float] = []
    for p in points:
        cartographic += [round(p["t_s"], 3), round(p["lon_deg"], 6), round(p["lat_deg"], 6),
                         round(p.get("altitude_km", 0.0) * 1e3, 1)]
    document = [{"id": "document", "name": name, "version": "1.0",
                 "clock": {"interval": f"{start}/{stop}", "currentTime": start, "multiplier": 60}},
                {"id": re.sub(r"\W", "_", name) or "sat", "name": name, "availability": f"{start}/{stop}",
                 "label": {"text": name, "font": "12pt sans-serif", "horizontalOrigin": "LEFT", "pixelOffset":
                           {"cartesian2": [8, 0]}},
                 "point": {"pixelSize": 6, "color": {"rgba": [255, 200, 0, 255]}},
                 "path": {"width": 1.5, "leadTime": 0, "trailTime": stop_s, "resolution": 60,
                          "material": {"solidColor": {"color": {"rgba": [255, 200, 0, 200]}}}},
                 "position": {"epoch": start, "cartographicDegrees": cartographic}}]
    return json.dumps(document, indent=1)


def track_geodata(points: list[dict], name: str = "Ground track"):
    """GeoData of a ground track, one segment per pass between antimeridian crossings (engine/formats/geodata writers)."""
    from engine.formats.geodata.model import GeoData, Track, TrackPoint

    segments: list[list] = [[]]
    previous = None
    for p in points:
        if previous is not None and abs(p["lon_deg"] - previous) > 180:
            segments.append([])
        segments[-1].append(TrackPoint(lat=p["lat_deg"], lon=p["lon_deg"], ele=p.get("altitude_km", 0) * 1e3))
        previous = p["lon_deg"]
    return GeoData(source_format="astronautics", name=name,
                   tracks=[Track(name=name, kind="track", segments=[s for s in segments if len(s) > 1])])
