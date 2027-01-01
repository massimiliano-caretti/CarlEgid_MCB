"""
Places and statistical indicators.

  GeoNames (offline)   a GeoNames dump the user downloaded (cities15000 / cities5000 / cities1000 / cities500 .txt
                       or .zip, or a country file such as IT.txt; CC BY 4.0): searched line by line (names, ASCII
                       names, alternate names, accent-insensitive), ranked by exact match then population; reverse
                       search = the nearest place. Nothing leaves the computer.
  Nominatim (online)   OpenStreetMap's geocoder when no dump is installed or nothing is found offline (public,
                       anonymous: the place name typed is what is sent; usage policy: one request at a time, a
                       user agent naming the application; data © OpenStreetMap contributors, ODbL).
  World Bank (online)  World Development Indicators (population, GDP, life expectancy...; CC BY 4.0) by country
                       and year range.
"""

from __future__ import annotations

import io
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import quote, urlencode

from engine.domains.humanities.geography import GeographyError

NOMINATIM_URL = "https://nominatim.openstreetmap.org"
WORLD_BANK_URL = "https://api.worldbank.org/v2"
WORLD_BANK_MAX_PAGES = 10          # 2000 rows a page
FEATURE_CLASSES = {"A": "country / region", "H": "water", "L": "area / park", "P": "populated place", "R": "road",
                   "S": "building / spot", "T": "mountain / hill", "U": "undersea", "V": "forest / heath"}


def fold(text: str) -> str:
    """Lower-case, accents removed (Città -> citta)."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def _lines(path: Path):
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            member = next((n for n in archive.namelist() if n.endswith(".txt") and "readme" not in n.lower()), None)
            if member is None:
                raise GeographyError(f"{path.name}: no GeoNames .txt inside")
            with archive.open(member) as raw:
                yield from io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
        return
    with open(path, encoding="utf-8", errors="replace") as handle:
        yield from handle


def _row(parts: list[str]) -> dict:
    return {"name": parts[1], "latitude": float(parts[4]), "longitude": float(parts[5]),
            "feature": FEATURE_CLASSES.get(parts[6], parts[6]), "feature_code": parts[7], "country": parts[8],
            "admin1": parts[10], "admin2": parts[11], "population": int(parts[14] or 0),
            "elevation_m": int(parts[16]) if parts[16].lstrip("-").isdigit() and parts[16] != "-9999" else None,
            "timezone": parts[17], "geonameid": int(parts[0])}


def geonames_search(path: Path, name: str, country: str = "", limit: int = 10) -> list[dict]:
    wanted = fold(name)
    if not wanted:
        raise GeographyError("give a place name")
    country = str(country or "").strip().upper()
    found: list[tuple[int, int, dict]] = []
    for line in _lines(Path(path)):
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 19 or (country and parts[8] != country):
            continue
        names = (parts[1], parts[2])
        if wanted in (fold(parts[1]), fold(parts[2])):
            rank = 0
        elif wanted in {fold(a) for a in parts[3].split(",") if a}:
            rank = 1
        elif any(fold(n).startswith(wanted) for n in names):
            rank = 2
        else:
            continue
        row = _row(parts)
        found.append((rank, -row["population"], row))
    found.sort(key=lambda item: (item[0], item[1]))
    return [row for _, _, row in found[:max(1, int(limit))]]


def geonames_nearest(path: Path, lat: float, lon: float, limit: int = 5) -> list[dict]:
    from engine.formats.geodata.measure import haversine_m

    best: list[tuple[float, dict]] = []
    for line in _lines(Path(path)):
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 19:
            continue
        try:
            distance = haversine_m(lat, lon, float(parts[4]), float(parts[5]))
        except ValueError:
            continue
        if len(best) < limit or distance < best[-1][0]:
            best.append((distance, parts))
            best.sort(key=lambda item: item[0])
            del best[limit:]
    return [{**_row(parts), "distance_km": round(d / 1000, 3)} for d, parts in best]


def nominatim_search_url(name: str, country: str = "", limit: int = 5, base: str = NOMINATIM_URL) -> str:
    query = {"q": name, "format": "jsonv2", "limit": max(1, min(20, int(limit))), "addressdetails": 1}
    if country:
        query["countrycodes"] = str(country).lower()
    return f"{base.rstrip('/')}/search?{urlencode(query)}"


def nominatim_reverse_url(lat: float, lon: float, base: str = NOMINATIM_URL) -> str:
    return f"{base.rstrip('/')}/reverse?{urlencode({'lat': f'{lat:.6f}', 'lon': f'{lon:.6f}', 'format': 'jsonv2'})}"


def parse_nominatim(data) -> list[dict]:
    rows = data if isinstance(data, list) else [data] if isinstance(data, dict) and data.get("lat") else []
    return [{"name": r.get("display_name"), "latitude": float(r["lat"]), "longitude": float(r["lon"]),
             "category": r.get("category") or r.get("class"), "type": r.get("type"),
             "osm": f"{r.get('osm_type')}/{r.get('osm_id')}", "bounding_box": r.get("boundingbox"),
             "address": r.get("address")} for r in rows if r.get("lat") and r.get("lon")]


def world_bank_url(countries: str, indicator: str, start: int | None = None, end: int | None = None,
                   base: str = WORLD_BANK_URL) -> str:
    codes = ";".join(c.strip().upper() for c in str(countries or "").replace(",", ";").split(";") if c.strip())
    if not codes or not indicator:
        raise GeographyError("world bank: countries (ISO codes such as ITA;FRA or 'all') and an indicator code "
                             "(e.g. SP.POP.TOTL population, NY.GDP.PCAP.CD GDP per head, SP.DYN.LE00.IN life "
                             "expectancy)")
    query = {"format": "json", "per_page": 2000}
    if start or end:
        query["date"] = f"{int(start or end)}:{int(end or start)}"
    return f"{base}/country/{quote(codes, safe=';')}/indicator/{quote(str(indicator).strip())}?{urlencode(query)}"


def parse_world_bank(data) -> dict:
    if not isinstance(data, list) or len(data) < 2:
        message = data[0].get("message") if isinstance(data, list) and data and isinstance(data[0], dict) else data
        raise GeographyError(f"World Bank: no data ({str(message)[:200]})")
    rows = [{"country": (r.get("country") or {}).get("value"), "iso3": r.get("countryiso3code"),
             "year": r.get("date"), "value": r.get("value")} for r in data[1] or []]
    indicator = ((data[1] or [{}])[0].get("indicator") or {}).get("value", "") if data[1] else ""
    result = {"indicator": indicator, "rows": [r for r in rows if r["value"] is not None],
              "missing_years": sum(1 for r in rows if r["value"] is None),
              "source": "World Bank, World Development Indicators (CC BY 4.0)"}
    # the pages not fetched are said, never dropped silently (review 2026-10-29)
    meta = data[0] if isinstance(data[0], dict) else {}
    pages, read = _int(meta.get("pages")), _int(meta.get("fetched_pages") or meta.get("page") or 1)
    if pages > read:
        result["truncated"] = (f"only {read} of {pages} pages ({len(rows)} of {meta.get('total')} rows) were "
                               "fetched: narrow the countries or the years")
    return result


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


async def fetch_world_bank(url: str, fetch, max_pages: int = WORLD_BANK_MAX_PAGES):
    """The pages of a World Bank answer (up to max_pages, each through fetch(url)) merged into the first one."""
    data = await fetch(url)
    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[0], dict):
        return data
    pages = _int(data[0].get("pages"))
    rows = list(data[1] or [])
    read = 1
    for page in range(2, min(pages, max_pages) + 1):
        more = await fetch(f"{url}&page={page}")
        if not isinstance(more, list) or len(more) < 2:
            break
        rows += list(more[1] or [])
        read = page
    return [dict(data[0], fetched_pages=read), rows]
