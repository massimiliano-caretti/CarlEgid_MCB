"""
Interactive maps: a standalone HTML page (Leaflet) with the data inlined as GeoJSON, a background of OpenStreetMap
tiles (or none: a blank map for exercises), popups with the attributes, choropleth classes computed here, a legend
and a scale bar. Opening the page makes the BROWSER load Leaflet (unpkg.com) and the tiles (tile.openstreetmap.org):
the tool declares that online use (online.ensure_online) before writing the page; CarlEgid itself contacts nothing.

Geotagged photos: the EXIF GPS position (and time) of JPEG / TIFF / HEIC (pillow-heif) photos read with Pillow,
as point features for the map or a geographic file.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

from engine.domains.humanities.geography import GeographyError

LEAFLET = "https://unpkg.com/leaflet@1.9.4/dist"
# Subresource Integrity of leaflet@1.9.4's dist/leaflet.css (14,806 bytes) and dist/leaflet.js (147,552 bytes):
# base64 SHA-256 as jsDelivr's file index publishes them for that version (the same as Leaflet's 1.9.4 snippet).
# The browser refuses a CDN copy that differs; crossorigin="" makes the check possible on a cross-origin file.
LEAFLET_SRI = {"leaflet.css": "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=",
               "leaflet.js": "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="}
TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
PALETTES = {"YlOrRd": ("#ffffb2", "#fecc5c", "#fd8d3c", "#f03b20", "#bd0026"),
            "Blues": ("#eff3ff", "#bdd7e7", "#6baed6", "#3182bd", "#08519c"),
            "Greens": ("#edf8e9", "#bae4b3", "#74c476", "#31a354", "#006d2c"),
            "RdBu": ("#ca0020", "#f4a582", "#f7f7f7", "#92c5de", "#0571b0")}
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".heif", ".png", ".webp")


def quantile_classes(values: list[float], classes: int = 5) -> list[float]:
    """Class breaks (classes + 1 values, min .. max) by quantiles of the data."""
    ordered = sorted(values)
    if not ordered:
        raise GeographyError("no numeric values to classify")
    breaks = []
    for i in range(classes + 1):
        position = (len(ordered) - 1) * i / classes
        low = int(position)
        high = min(low + 1, len(ordered) - 1)
        breaks.append(ordered[low] + (ordered[high] - ordered[low]) * (position - low))
    return breaks


def choropleth(collection: dict, attribute: str, classes: int = 5, palette: str = "YlOrRd") -> dict:
    """Adds _fill to each feature from its numeric attribute; returns the legend (breaks, colours, counts)."""
    colours = PALETTES.get(palette) or PALETTES["YlOrRd"]
    classes = max(2, min(len(colours), int(classes)))
    colours = colours[:classes] if classes == len(colours) else tuple(
        colours[round(i * (len(colours) - 1) / (classes - 1))] for i in range(classes))
    numbers = []
    for feature in collection.get("features", []):
        value = (feature.get("properties") or {}).get(attribute)
        try:
            numbers.append(float(value))
        except (TypeError, ValueError):
            continue
    if not numbers:
        raise GeographyError(f"no feature has a numeric {attribute!r} attribute")
    breaks = quantile_classes(numbers, classes)
    counts = [0] * classes
    for feature in collection.get("features", []):
        props = feature.setdefault("properties", {})
        try:
            value = float(props.get(attribute))
        except (TypeError, ValueError):
            props["_fill"] = "#cccccc"
            continue
        index = next((i for i in range(classes) if value <= breaks[i + 1]), classes - 1)
        counts[index] += 1
        props["_fill"] = colours[index]
    return {"attribute": attribute, "method": "quantiles", "breaks": [round(b, 6) for b in breaks],
            "colours": list(colours), "counts": counts}


def _page(collection: dict, title: str, tiles: bool, legend: dict | None) -> str:
    data = json.dumps(collection, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    legend_html = ""
    if legend:
        rows = "".join(
            f'<div><i style="background:{c}"></i>{legend["breaks"][i]:g} – {legend["breaks"][i + 1]:g}</div>'
            for i, c in enumerate(legend["colours"]))
        legend_html = (f'<div class="legend"><b>{html.escape(str(legend["attribute"]))}</b>{rows}'
                       f'<small>quantile classes</small></div>')
    tile_layer = (f'L.tileLayer("{TILES}", {{maxZoom: 19, attribution: \'{ATTRIBUTION}\'}}).addTo(map);'
                  if tiles else "")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="{LEAFLET}/leaflet.css" integrity="{LEAFLET_SRI['leaflet.css']}" crossorigin="">
<style>html,body,#map{{height:100%;margin:0}}body{{font:14px system-ui,sans-serif;background:#f4f4f2}}
.legend{{position:absolute;bottom:24px;right:10px;z-index:1000;background:#fff;padding:8px 10px;border-radius:6px;
box-shadow:0 1px 4px rgba(0,0,0,.3);line-height:20px}}.legend i{{display:inline-block;width:16px;height:12px;
margin-right:6px;border:1px solid #999}}.title{{position:absolute;top:10px;left:54px;z-index:1000;background:#fff;
padding:4px 10px;border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,.3)}}</style></head>
<body><div id="map"></div><div class="title">{html.escape(title)}</div>{legend_html}
<script src="{LEAFLET}/leaflet.js" integrity="{LEAFLET_SRI['leaflet.js']}" crossorigin=""></script>
<script>
const data = {data};
const map = L.map("map");
{tile_layer}
L.control.scale().addTo(map);
function popup(p) {{
  const rows = Object.entries(p || {{}}).filter(([k]) => !k.startsWith("_"))
    .map(([k, v]) => "<tr><th>" + String(k).replace(/</g, "&lt;") + "</th><td>" +
         String(v).replace(/</g, "&lt;") + "</td></tr>").join("");
  return rows ? "<table>" + rows + "</table>" : "";
}}
const layer = L.geoJSON(data, {{
  style: f => ({{color: "#333", weight: 1.5, fillColor: (f.properties || {{}})._fill || "#3388ff",
                 fillOpacity: (f.properties || {{}})._fill ? 0.75 : 0.25}}),
  pointToLayer: (f, latlng) => L.circleMarker(latlng, {{radius: 6, color: "#222", weight: 1,
                 fillColor: (f.properties || {{}})._fill || "#e6550d", fillOpacity: 0.9}}),
  onEachFeature: (f, l) => {{ const h = popup(f.properties); if (h) l.bindPopup(h); }}
}}).addTo(map);
const bounds = layer.getBounds();
if (bounds.isValid()) map.fitBounds(bounds, {{padding: [20, 20]}}); else map.setView([0, 0], 2);
</script></body></html>
"""


def write_map(collection: dict, target: Path, title: str = "Map", tiles: bool = True,
              color_by: str = "", classes: int = 5, palette: str = "YlOrRd") -> dict:
    if not collection.get("features"):
        raise GeographyError("nothing to draw: no features")
    legend = choropleth(collection, color_by, classes, palette) if color_by else None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_page(collection, title, tiles, legend), encoding="utf-8")
    return {"features": len(collection["features"]), "legend": legend}


# --------------------------------------------------------------------------- #
# Geotagged photos
# --------------------------------------------------------------------------- #

def _ratio(value) -> float:
    try:
        return float(value)
    except TypeError:
        numerator, denominator = value
        return float(numerator) / float(denominator)


def photo_position(path: Path) -> dict | None:
    """{lat, lon, altitude_m, time} from a photo's EXIF GPS block; None when the photo has no position."""
    from PIL import Image

    try:
        import pillow_heif  # noqa: F401  (HEIC support when installed)
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            gps = exif.get_ifd(0x8825) if exif else {}
            when = exif.get_ifd(0x8769).get(0x9003) if exif else None
    except Exception:
        return None
    if not gps or 2 not in gps or 4 not in gps:
        return None
    try:
        lat = sum(_ratio(v) / 60 ** i for i, v in enumerate(gps[2]))
        lon = sum(_ratio(v) / 60 ** i for i, v in enumerate(gps[4]))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if str(gps.get(1, "N")).upper().startswith("S"):
        lat = -lat
    if str(gps.get(3, "E")).upper().startswith("W"):
        lon = -lon
    altitude = None
    if 6 in gps:
        try:
            altitude = _ratio(gps[6]) * (-1 if gps.get(5) in (1, b"\x01") else 1)
        except (TypeError, ValueError, ZeroDivisionError):
            altitude = None
    return {"lat": round(lat, 7), "lon": round(lon, 7), "altitude_m": altitude, "time": str(when or "") or None}


def photo_features(paths: list[Path], limit: int = 2000) -> tuple[dict, list[str]]:
    """A GeoJSON FeatureCollection of the geotagged photos, and the names of the photos without a position."""
    features, without = [], []
    for path in paths[:limit]:
        position = photo_position(path)
        if position is None:
            without.append(path.name)
            continue
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [position["lon"], position["lat"]]},
                         "properties": {"photo": path.name, "time": position["time"],
                                        "altitude_m": position["altitude_m"]}})
    return {"type": "FeatureCollection", "features": features}, without
