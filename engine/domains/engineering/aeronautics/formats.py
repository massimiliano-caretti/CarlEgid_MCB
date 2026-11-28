"""
Which aeronautical file a path is, and the readers that have no better home: JSBSim aircraft / script XML and AVL
geometry files (summaries); the other formats live with their computations (airfoils, logs, navigation).

  detect(path, head)   airfoil .dat | xfoil_polar | ulog | dataflash | tlog | igc | openair | mission | avl |
                       avl_output | jsbsim | metar | taf | vsp3 | su2_cfg | su2_mesh | cgns | unknown
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any

from engine.domains.engineering.aeronautics import AeroError
from engine.domains.engineering.aeronautics.logs import DF_HEAD, ULOG_MAGIC

MAX_XML_BYTES = 20 * 1024 * 1024


def detect(path: Path, head: bytes) -> str:
    suffix = path.suffix.lower()
    if head.startswith(ULOG_MAGIC) or suffix == ".ulg":
        return "ulog"
    if head.startswith(DF_HEAD) or suffix == ".bin":
        return "dataflash"
    if suffix == ".tlog":
        return "tlog"
    if suffix == ".vsp3":
        return "vsp3"
    if suffix == ".cgns":
        return "cgns"
    if suffix == ".su2":
        return "su2_mesh"
    text = head.decode("utf-8", "replace")
    if suffix == ".igc" or re.search(r"^B\d{6}\d{7}[NS]\d{8}[EW]", text, re.M):
        return "igc"
    if suffix in (".plan", ".waypoints") or text.lstrip().startswith("QGC WPL") or '"fileType": "Plan"' in text:
        return "mission"
    if suffix == ".avl":
        return "avl"
    if suffix == ".cfg" and re.search(r"^\s*SOLVER\s*=", text, re.M):
        return "su2_cfg"
    if suffix == ".xml" or text.lstrip().startswith("<?xml") or "<fdm_config" in text or "<runscript" in text:
        return "jsbsim" if ("<fdm_config" in text or "<runscript" in text) else "xml"
    if re.search(r"^\s*alpha\s+CL\s+CD", text, re.M):
        return "xfoil_polar"
    if re.search(r"CLtot\s*=|Xnp\s*=", text):
        return "avl_output"
    if re.search(r"^\s*AC\s+\w", text, re.M) and re.search(r"^\s*(?:DP|DC|AN)\s", text, re.M):
        return "openair"
    if re.search(r"^\s*TAF\b", text, re.M):
        return "taf"
    if re.search(r"^\s*(?:METAR|SPECI)?\s*[A-Z]{4}\s+\d{6}Z\s", text, re.M):
        return "metar"
    if suffix == ".dat" or re.fullmatch(r"[^\n]*\n(\s*-?\d*\.\d+\s+-?\d*\.\d+\s*\n){5,}[\s\S]*", text[:4000]):
        return "airfoil"
    return "unknown"


def _text(node, path: str, default: Any = None) -> Any:
    found = node.find(path)
    if found is None or found.text is None:
        return default
    value = found.text.strip()
    unit = found.get("unit")
    try:
        number = float(value)
        return f"{number:g} {unit}" if unit else number
    except ValueError:
        return value


def jsbsim_summary(text: str) -> dict:
    if len(text) > MAX_XML_BYTES:
        raise AeroError("XML file too large")
    if "<!ENTITY" in text or "<!DOCTYPE" in text and "[" in text.split("<!DOCTYPE", 1)[1][:200]:
        raise AeroError("XML with entity declarations is refused (safety)")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise AeroError(f"not well-formed XML: {exc}") from None
    if root.tag == "fdm_config":
        metrics = root.find("metrics")
        mass = root.find("mass_balance")
        engines = [{"file": e.get("file"), "thruster": (e.find("thruster").get("file")
                                                         if e.find("thruster") is not None else None)}
                   for e in root.iter("engine")]
        return {"kind": "JSBSim aircraft", "name": root.get("name"),
                "release": root.get("release"),
                "metrics": {key: _text(metrics, key) for key in ("wingarea", "wingspan", "chord", "htailarea",
                                                                   "htailarm", "vtailarea", "vtailarm")}
                if metrics is not None else {},
                "mass_balance": {key: _text(mass, key) for key in ("emptywt", "ixx", "iyy", "izz")}
                if mass is not None else {},
                "point_masses": len(list(root.iter("pointmass"))), "engines": engines,
                "ground_contacts": len(list(root.iter("contact"))),
                "aerodynamic_functions": len(list(root.iter("function"))),
                "systems": [s.get("name") or s.get("file") for s in root.iter("system")][:30]}
    if root.tag == "runscript":
        use = root.find("use")
        run = root.find("run")
        return {"kind": "JSBSim script", "name": root.get("name"),
                "aircraft": use.get("aircraft") if use is not None else None,
                "initialize": use.get("initialize") if use is not None else None,
                "start_s": run.get("start") if run is not None else None,
                "end_s": run.get("end") if run is not None else None,
                "dt_s": run.get("dt") if run is not None else None,
                "events": [e.get("name") for e in root.iter("event")][:50]}
    return {"kind": f"XML ({root.tag})", "note": "not a JSBSim aircraft or script"}


def avl_summary(text: str) -> dict:
    lines = [ln.split("!")[0].split("#")[0].strip() for ln in str(text).splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) < 5:
        raise AeroError("not an AVL geometry file")
    surfaces: list[dict] = []
    i = 0
    while i < len(lines):
        word = lines[i].upper()[:4]
        if word == "SURF" and i + 1 < len(lines):
            surfaces.append({"name": lines[i + 1], "sections": 0, "duplicated": False})
            i += 2
            continue
        if word == "SECT" and surfaces:
            surfaces[-1]["sections"] += 1
        if word == "YDUP" and surfaces:
            surfaces[-1]["duplicated"] = True
        i += 1
    numbers = []
    for line in lines[1:5]:
        try:
            numbers.append([float(v) for v in line.split()])
        except ValueError:
            numbers.append([])
    out: dict[str, Any] = {"kind": "AVL geometry", "name": lines[0], "surfaces": surfaces}
    if len(numbers) >= 4 and len(numbers[2]) >= 3:
        out.update({"mach": numbers[0][0] if numbers[0] else None,
                    "Sref": numbers[2][0], "Cref": numbers[2][1], "Bref": numbers[2][2],
                    "reference_point": numbers[3][:3] if len(numbers[3]) >= 3 else None})
    return out
