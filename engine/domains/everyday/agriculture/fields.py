"""
Field maps: parcels read from the user's geographic files (GeoJSON, KML / KMZ, GPX, Shapefile through engine/formats/geodata,
the same readers as the Geography agent) with their geodesic areas, and the Sentinel-2 scene search of the
Copernicus Data Space Ecosystem for NDVI (only when the user enables it: consent).

  parcels()          one row per polygon (outer ring minus holes) or per closed walk (a GPX track / KML line whose
                     ends are within close_m metres is closed into a polygon, and the result says so): name,
                     area m2 / ha, perimeter; areas on the authalic sphere (engine.domains.humanities.geography.coords)
  copernicus_url()   the OData query of Sentinel-2 L2A products over a point or a bbox, a period and a cloud limit
  parse_products()   name, date, cloud cover, size and id of the products found
The bands (B04 red, B08 near infrared, 10 m) are downloaded by the user with their free Copernicus account; the NDVI
is computed by the Geography agent's raster tool (geo_raster ndvi, Rouse et al. 1974).
"""

from __future__ import annotations

from urllib.parse import quote

from engine.domains.everyday.agriculture import AgricultureError

CATALOGUE = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"


def _ring_area(ring) -> tuple[float, float]:
    from engine.domains.humanities.geography import coords

    points = [(float(c[0]), float(c[1])) for c in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3:
        return 0.0, 0.0
    area = coords.polygon_area_m2(points)
    perimeter = sum(coords.inverse(a[1], a[0], b[1], b[0])["distance_m"]
                    for a, b in zip(points, points[1:] + points[:1]) if a != b)
    return area, perimeter


def parcels(data, close_m: float = 15.0) -> dict:
    """Parcels of a GeoData (engine.formats.geodata.model) with their areas."""
    from engine.domains.humanities.geography import coords

    if getattr(data, "planar", False):
        raise AgricultureError("the file is in projected coordinates (e.g. Gauss-Boaga / UTM): convert it to WGS84 "
                               "first (convert_geo_file)")
    rows, notes = [], []

    def add(name, rings, origin):
        outer, perimeter = _ring_area(rings[0])
        holes = sum(_ring_area(r)[0] for r in rings[1:])
        area = max(outer - holes, 0.0)
        rows.append({"name": name or f"parcel {len(rows) + 1}", "area_m2": round(area, 1),
                     "area_ha": round(area / 1e4, 4), "perimeter_m": round(perimeter, 1), "from": origin,
                     **({"holes_m2": round(holes, 1)} if holes else {})})

    for feature in data.features:
        if feature.kind == "Polygon":
            add(feature.name, feature.coords, "polygon")
        elif feature.kind == "MultiPolygon":
            for i, polygon in enumerate(feature.coords, 1):
                add(f"{feature.name or 'parcel'} part {i}", polygon, "polygon")
        elif feature.kind == "LineString" and len(feature.coords) >= 4:
            first, last = feature.coords[0], feature.coords[-1]
            gap = coords.inverse(first[1], first[0], last[1], last[0])["distance_m"]
            if gap <= close_m:
                add(feature.name, [list(feature.coords)], f"line closed (ends {gap:.1f} m apart)")
    for track in getattr(data, "tracks", []) or []:
        points = track.points
        if len(points) < 4:
            continue
        gap = coords.inverse(points[0].lat, points[0].lon, points[-1].lat, points[-1].lon)["distance_m"]
        if gap <= close_m:
            add(track.name, [[(p.lon, p.lat) for p in points]], f"walked track closed (ends {gap:.1f} m apart)")
        else:
            notes.append(f"track {track.name or '?'} is open (ends {gap:.0f} m apart): not an area")
    if not rows:
        raise AgricultureError("no polygon (or closed walk) in the file: draw the parcels or walk their boundary "
                               "with a GPS track that comes back to the start")
    total = sum(r["area_m2"] for r in rows)
    notes.append("areas on the authalic sphere (spherical excess), within ~0.1 % of the ellipsoid: the cadastral "
                 "area (Agenzia delle Entrate) is the legal one")
    return {"parcels": rows, "total_m2": round(total, 1), "total_ha": round(total / 1e4, 4), "notes": notes}


def copernicus_url(start: str, end: str, lat: float | None = None, lon: float | None = None,
                   bbox: list[float] | None = None, max_cloud: float = 20.0, top: int = 10) -> str:
    if bbox:
        if len(bbox) != 4:
            raise AgricultureError("bbox: [west, south, east, north]")
        w, s, e, n = (float(v) for v in bbox)
        area = f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"
    elif lat is not None and lon is not None:
        area = f"POINT({float(lon)} {float(lat)})"
    else:
        raise AgricultureError("give the parcel's latitude / longitude or a bbox")
    flt = (f"Collection/Name eq 'SENTINEL-2' and contains(Name,'MSIL2A') and "
           f"OData.CSC.Intersects(area=geography'SRID=4326;{area}') and "
           f"ContentDate/Start gt {start}T00:00:00.000Z and ContentDate/Start lt {end}T23:59:59.999Z and "
           f"Attributes/OData.CSC.DoubleAttribute/any(att:att/Name eq 'cloudCover' and "
           f"att/OData.CSC.DoubleAttribute/Value le {float(max_cloud):g})")
    return (f"{CATALOGUE}?$filter={quote(flt, safe='')}&$orderby={quote('ContentDate/Start desc')}"
            f"&$top={max(1, min(50, int(top)))}&$expand=Attributes")


def parse_products(data: dict) -> list[dict]:
    rows = []
    for item in data.get("value") or []:
        cloud = next((a.get("Value") for a in item.get("Attributes") or [] if a.get("Name") == "cloudCover"), None)
        rows.append({"name": item.get("Name"), "date": str((item.get("ContentDate") or {}).get("Start", ""))[:10],
                     "cloud_percent": cloud, "size_mb": round(float(item.get("ContentLength") or 0) / 1e6, 1),
                     "id": item.get("Id"),
                     "browser": "https://browser.dataspace.copernicus.eu"})
    return rows
