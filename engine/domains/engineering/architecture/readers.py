"""
Readers of the survey, model and cost files of the field (pure Python; IfcOpenShell when installed):

  read_gsi           Leica GSI-8 / GSI-16 (point ids, Hz, V, distances, coordinates, heights; units from the word
                     info: gon / degrees, mm / 1/10 mm / 1/100 mm / feet)
  read_landxml       LandXML <CgPoint> points (northing easting elevation, as the schema orders them)
  read_rinex         RINEX 2 / 3 observation header: marker, receiver, antenna, approximate position (ECEF and
                     latitude / longitude), interval, first observation, observation types, epochs (RINEX 3)
  read_las           LAS 1.0-1.4 point cloud header: version, point format and count, scale, offset, bounds
  ifc_summary        IFC 2x3 / 4 (.ifc, .ifczip): schema, project, entity counts, storeys with elevations, spaces;
                     IfcOpenShell adds the quantities of the spaces; without it the STEP text is scanned
  read_price_list    a price list (CSV / Excel): code, description, unit, price columns found by their headers,
                     rows matching a search

Files are read only; nothing is written.
"""

from __future__ import annotations

import csv
import io
import re
import struct
import zipfile
from pathlib import Path
from typing import Any

from engine.domains.engineering.architecture import ArchitectureError
from engine.formats.common.budget import check_size

MAX_TEXT_BYTES = 200 * 1024 * 1024
GSI_WORDS = {"11": "point", "21": "hz", "22": "v", "31": "slope_distance", "32": "horizontal_distance",
             "33": "height_difference", "71": "code", "81": "E", "82": "N", "83": "H", "84": "station_E",
             "85": "station_N", "86": "station_H", "87": "target_height", "88": "instrument_height"}
GSI_ANGLE_UNITS = {"2": ("gon", 1e-5), "3": ("deg", 1e-5), "5": ("mil", 1e-4)}
GSI_LENGTH_UNITS = {"0": 1e-3, "1": 1e-3 * 0.3048, "6": 1e-4, "7": 1e-4 * 0.3048, "8": 1e-5}


def _text(path: Path) -> str:
    check_size(path, MAX_TEXT_BYTES, ArchitectureError, "{name} is larger than {mb} MB")
    return path.read_text(encoding="utf-8", errors="replace")


def read_gsi(path: Path) -> dict:
    records, units = [], set()
    for line_no, line in enumerate(_text(path).splitlines(), 1):
        words = line.strip().lstrip("*").split()
        if not words:
            continue
        record: dict[str, Any] = {}
        for word in words:
            if len(word) < 8:
                continue
            code, info, sign, data = word[:2], word[2:6], word[6], word[7:]
            name = GSI_WORDS.get(code)
            if name is None:
                continue
            if name in ("point", "code"):
                record[name] = data.lstrip("0") or "0"
                continue
            if not data.strip().isdigit():
                continue
            raw = int(data) * (-1 if sign == "-" else 1)
            unit = info[-1]
            if name in ("hz", "v"):
                if unit == "4":                           # sexagesimal degrees packed as DDDMMSSs (0.1")
                    packed = abs(raw)
                    value = (packed // 100000 + (packed // 1000 % 100) / 60
                             + (packed % 1000) / 10 / 3600)
                    record[name] = -value if raw < 0 else value
                    units.add("deg")
                    continue
                label, factor = GSI_ANGLE_UNITS.get(unit, ("gon", 1e-5))
                record[name] = raw * factor
                units.add(label)
            else:
                record[name] = raw * GSI_LENGTH_UNITS.get(unit, 1e-3)
        if record:
            record["line"] = line_no
            records.append(record)
    if not records:
        raise ArchitectureError(f"{path.name}: no GSI words found")
    return {"format": "Leica GSI", "records": len(records), "angle_units": sorted(units) or ["gon"],
            "observations": records[:2000], "truncated": len(records) > 2000,
            "note": "lengths in metres; angles in the unit of the file (feed them to the polar survey)"}


def read_landxml(path: Path) -> dict:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(path.read_bytes())
    except UnsafeDocument as exc:
        raise ArchitectureError(f"LandXML refused: {exc}") from exc
    except Exception as exc:              # ParseError and friends
        raise ArchitectureError(f"not a valid XML file: {exc}") from exc
    points = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] != "CgPoint":
            continue
        parts = (element.text or "").split()
        if len(parts) < 2:
            continue
        try:
            n, e = float(parts[0]), float(parts[1])
            h = float(parts[2]) if len(parts) > 2 else None
        except ValueError:
            continue
        points.append({"name": element.get("name") or element.get("pntRef") or "", "E": e, "N": n, "H": h,
                       "code": element.get("code") or element.get("desc") or ""})
    units = next((el.attrib for el in root.iter() if el.tag.rsplit("}", 1)[-1] in ("Metric", "Imperial")), {})
    return {"format": "LandXML", "points": points[:5000], "count": len(points), "units": dict(units),
            "note": "LandXML stores northing before easting: already swapped to E, N here"}


def read_rinex(path: Path) -> dict:
    from engine.domains.engineering.architecture.survey import from_ecef

    header: dict[str, Any] = {}
    observation_types: list[str] = []
    epochs = 0
    in_header = True
    with open(path, encoding="ascii", errors="replace") as handle:
        for line in handle:
            if in_header:
                label = line[60:80].strip()
                value = line[:60]
                if label == "RINEX VERSION / TYPE":
                    header["version"] = value[:9].strip()
                    header["type"] = value[20:21]
                    header["system"] = value[40:41]
                elif label == "MARKER NAME":
                    header["marker"] = value.strip()
                elif label == "REC # / TYPE / VERS":
                    header["receiver"] = " ".join(value[20:60].split())
                elif label == "ANT # / TYPE":
                    header["antenna"] = " ".join(value[20:40].split())
                elif label == "APPROX POSITION XYZ":
                    xyz = [float(v) for v in value.split()[:3]]
                    header["approx_xyz_m"] = xyz
                    if any(xyz):
                        lat, lon, h = from_ecef(*xyz)
                        header["approx_lat_lon_h"] = [lat, lon, h]
                elif label == "ANTENNA: DELTA H/E/N":
                    header["antenna_delta_h_e_n_m"] = [float(v) for v in value.split()[:3]]
                elif label == "INTERVAL":
                    header["interval_s"] = float(value.split()[0])
                elif label == "TIME OF FIRST OBS":
                    header["first_observation"] = " ".join(value.split()[:6]) + " " + value[48:51].strip()
                elif label in ("# / TYPES OF OBSERV", "SYS / # / OBS TYPES"):
                    # v2: "<count> C1 L1 ..."; v3: "<system> <count> C1C L1C ..." (continuation lines too)
                    observation_types += [t for t in value.split() if not t.isdigit() and len(t) in (2, 3)]
                elif label == "END OF HEADER":
                    in_header = False
            elif line.startswith(">"):
                epochs += 1
    if "version" not in header:
        raise ArchitectureError(f"{path.name}: not a RINEX file (no 'RINEX VERSION / TYPE' line)")
    header["observation_types"] = sorted(set(observation_types))
    if header["version"].startswith("3") or header["version"].startswith("4"):
        header["epochs"] = epochs
    header["format"] = "RINEX"
    header["note"] = ("position from the header only (the receiver's approximation): post-processing needs RTKLIB "
                      "or a CORS network service")
    return header


def read_las(path: Path) -> dict:
    with open(path, "rb") as handle:
        head = handle.read(375)
    if len(head) < 227 or head[:4] != b"LASF":
        raise ArchitectureError(f"{path.name}: not a LAS file (no LASF signature)")
    major, minor = head[24], head[25]
    header_size, = struct.unpack_from("<H", head, 94)
    offset_points, = struct.unpack_from("<I", head, 96)
    vlrs, = struct.unpack_from("<I", head, 100)
    point_format, = struct.unpack_from("<B", head, 104)
    record_length, = struct.unpack_from("<H", head, 105)
    count, = struct.unpack_from("<I", head, 107)
    scale = struct.unpack_from("<3d", head, 131)
    offset = struct.unpack_from("<3d", head, 155)
    max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<6d", head, 179)
    if (major, minor) >= (1, 4) and len(head) >= 255:
        count = max(count, struct.unpack_from("<Q", head, 247)[0])
    software = head[42:74].split(b"\0")[0].decode("ascii", "replace")
    compressed = point_format >= 128 or path.suffix.lower() == ".laz"
    return {"format": "LAZ (compressed LAS)" if compressed else "LAS", "version": f"{major}.{minor}",
            "point_format": point_format & 0x3F, "points": count, "record_length": record_length,
            "header_size": header_size, "offset_to_points": offset_points, "vlr_count": vlrs, "scale": scale,
            "offset": offset, "bounds": {"x": [min_x, max_x], "y": [min_y, max_y], "z": [min_z, max_z]},
            "extent_m": [max_x - min_x, max_y - min_y, max_z - min_z], "software": software,
            "note": "header only: point processing (classification, sections, volumes) with CloudCompare or "
                    "PDAL / laspy"}


def _step_args(text: str) -> list[str]:
    """Top-level arguments of a STEP entity instance (inside the outer parentheses)."""
    args, depth, current, quoted = [], 0, [], False
    for char in text:
        if char == "'":
            quoted = not quoted
        if not quoted:
            if char == "(":
                depth += 1
                if depth == 1:
                    continue
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            elif char == "," and depth == 1:
                args.append("".join(current).strip())
                current = []
                continue
        if depth >= 1:
            current.append(char)
    args.append("".join(current).strip())
    return args


def _unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] == "'" else ("" if value == "$" else value)


def _ifc_text(path: Path) -> str:
    if path.suffix.lower() == ".ifczip":
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.lower().endswith(".ifc")]
            if not names:
                raise ArchitectureError(f"{path.name}: no .ifc inside the archive")
            info = archive.getinfo(names[0])
            if info.file_size > MAX_TEXT_BYTES:
                raise ArchitectureError("the IFC model is too large to scan")
            return archive.read(names[0]).decode("utf-8", errors="replace")
    return _text(path)


def ifc_summary(path: Path, use_ifcopenshell: bool = True) -> dict:
    if use_ifcopenshell and path.suffix.lower() == ".ifc":
        try:
            import ifcopenshell
            import ifcopenshell.util.element as element_util
        except ImportError:
            ifcopenshell = None
        if ifcopenshell is not None:
            model = ifcopenshell.open(str(path))
            counts: dict[str, int] = {}
            for entity in model:
                if entity.is_a("IfcProduct"):
                    counts[entity.is_a()] = counts.get(entity.is_a(), 0) + 1
            storeys = [{"name": s.Name, "elevation": s.Elevation} for s in model.by_type("IfcBuildingStorey")]
            spaces = []
            for s in model.by_type("IfcSpace")[:500]:
                quantities = element_util.get_psets(s, qtos_only=True)
                area = next((v.get("NetFloorArea") or v.get("GrossFloorArea") for v in quantities.values()
                             if isinstance(v, dict) and (v.get("NetFloorArea") or v.get("GrossFloorArea"))), None)
                spaces.append({"name": s.Name, "long_name": s.LongName, "floor_area_m2": area})
            projects = model.by_type("IfcProject")
            return {"format": "IFC", "engine": "IfcOpenShell", "schema": model.schema,
                    "project": projects[0].Name if projects else None, "products": dict(sorted(counts.items())),
                    "storeys": storeys, "spaces": spaces}
    text = _ifc_text(path)
    if "ISO-10303-21" not in text[:200]:
        raise ArchitectureError(f"{path.name}: not an IFC STEP file (ISO-10303-21 header missing)")
    schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text)
    counts = {}
    storeys, spaces, project = [], [], None
    for match in re.finditer(r"#\d+\s*=\s*(IFC[A-Z0-9]+)\s*(\(.*?\));\s*$", text, re.MULTILINE | re.DOTALL):
        name = match.group(1)
        counts[name] = counts.get(name, 0) + 1
        if name in ("IFCBUILDINGSTOREY", "IFCSPACE", "IFCPROJECT"):
            args = _step_args(match.group(2))
            if name == "IFCPROJECT" and len(args) > 2:
                project = _unquote(args[2])
            elif name == "IFCBUILDINGSTOREY" and len(args) > 9:
                try:
                    elevation = float(args[9])
                except ValueError:
                    elevation = None
                storeys.append({"name": _unquote(args[2]), "elevation": elevation})
            elif name == "IFCSPACE" and len(args) > 7 and len(spaces) < 500:
                spaces.append({"name": _unquote(args[2]), "long_name": _unquote(args[7])})
    building = {k: v for k, v in counts.items() if k in (
        "IFCWALL", "IFCWALLSTANDARDCASE", "IFCSLAB", "IFCBEAM", "IFCCOLUMN", "IFCDOOR", "IFCWINDOW", "IFCSTAIR",
        "IFCROOF", "IFCSPACE", "IFCBUILDINGSTOREY", "IFCFOOTING", "IFCPILE", "IFCRAILING", "IFCCOVERING",
        "IFCPLATE", "IFCMEMBER", "IFCCURTAINWALL", "IFCFURNISHINGELEMENT", "IFCFLOWTERMINAL", "IFCRAMP")}
    return {"format": "IFC", "engine": "STEP text scan (IfcOpenShell not installed: quantities not read)",
            "schema": schema.group(1) if schema else None, "project": project, "building_elements": building,
            "entity_types": len(counts), "entities": sum(counts.values()), "storeys": storeys, "spaces": spaces}


_HEADERS = {"code": ("codice", "code", "cod", "articolo", "voce", "tariffa", "item"),
            "description": ("descrizione", "description", "desc", "lavorazione"),
            "unit": ("u.m.", "um", "unità", "unita", "unità di misura", "unit", "uom"),
            "price": ("prezzo", "price", "importo", "euro", "€", "prezzo unitario", "unit price")}


def _columns(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for index, cell in enumerate(header):
        text = str(cell or "").strip().lower()
        # the longest matching name wins: "unit price" is a price column, not a unit column
        matches = [(len(n), key) for key, names in _HEADERS.items() if key not in found
                   for n in names if text == n or text.startswith(n)]
        if matches:
            found[max(matches)[1]] = index
    return found


def _price(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace("€", "").replace(" ", "").strip()
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def read_price_list(path: Path, search: str = "", limit: int = 50) -> dict:
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl

        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows = [list(r) for r in workbook.worksheets[0].iter_rows(values_only=True)]
        workbook.close()
    elif suffix in (".csv", ".txt", ".tsv"):
        text = _text(path)
        # Italian lists use ";" (the comma is the decimal separator): the most frequent separator wins
        head = text.splitlines()[:30]
        delimiter = max((";", "\t", ","), key=lambda d: sum(line.count(d) for line in head))
        try:
            rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)]
        except csv.Error as exc:                 # a field over the csv limit, a NUL byte...
            raise ArchitectureError(f"{path.name}: unreadable price list ({exc})") from None
    else:
        raise ArchitectureError("price lists as CSV or Excel (.xlsx); export PDF / XPWE lists to one of them first")
    header_index = next((i for i, r in enumerate(rows[:30]) if len(_columns([str(c) for c in r])) >= 3), None)
    if header_index is None:
        raise ArchitectureError("no header row with code / description / unit / price columns in the first 30 rows")
    columns = _columns([str(c) for c in rows[header_index]])
    words = [w for w in re.split(r"\s+", search.lower()) if w]
    items, total = [], 0
    for r in rows[header_index + 1:]:
        cells = list(r) + [None] * 4
        item = {key: cells[index] for key, index in columns.items()}
        if not any(item.values()):
            continue
        item["price"] = _price(item.get("price"))
        total += 1
        haystack = " ".join(str(v or "") for v in item.values()).lower()
        if words and not all(w in haystack for w in words):
            continue
        if len(items) < limit:
            items.append({k: (str(v).strip() if k != "price" and v is not None else v) for k, v in item.items()})
    return {"format": "price list", "columns": list(columns), "rows": total, "matches": items,
            "note": "prices as written in the list (check its year and region; VAT excluded unless it says so)"}
