"""
Engine side of the Geography agent (engine/domains/humanities/geography/agent.py): Earth geography, cartography / GIS,
terrain, climate, geology and seismology, meteorology. Every number is COMPUTED here (or by the optional libraries
the agent's run_python scripts use), never by the model.

  coords.py    DMS, UTM and MGRS conversions (WGS84, Krüger series), geodesic distance / bearing / destination
               (Vincenty), geodesic polygon areas, time zone of a point (timezonefinder when installed)
  climate.py   Köppen-Geiger classification from monthly normals, monthly normals from daily series
  meteo.py     meteorological calculations (dew point, humidity, heat index, wind chill, humidex, sea-level pressure,
               standard atmosphere, cloud base, Beaufort, potential temperature) and the Open-Meteo client
  seismo.py    magnitudes, seismic moment and energy; the USGS earthquake catalogue client
  geotime.py   the geologic time scale (ICS chart): what an age falls in, and the bounds of a named unit
  raster.py    DEMs and imagery read without GDAL (ESRI ASCII grid, SRTM .hgt, simple GeoTIFF through Pillow):
               statistics, point elevation, profiles, slope / aspect, hillshade, NDVI
  spatial.py   spatial statistics (global Moran's I with a permutation test)
  places.py    place search: the GeoNames dump offline when the user has it, else Nominatim online (declared);
               the World Bank indicators client
  webmap.py    interactive HTML maps (Leaflet + OpenStreetMap tiles, loaded by the browser when the page is opened),
               choropleths, geotagged photos (EXIF GPS)

The observer's / place's coordinates are SHARED with the Astronomy agent: engine.domains.science.astronomy.resolve_place (the call's
coordinates, else the home place of Settings > astronomy, else the IP place already known). Online fetches go through
engine.domains.science.astronomy.fetch_text (bounded size and time); the tools declare each use first (online.ensure_online).
"""

from __future__ import annotations

from typing import Any

USER_AGENT = "CarlEgid/1.0 (local assistant; geography data)"


class GeographyError(RuntimeError):
    """A computation, a file or a fetch that did not succeed (the message is for the model / the user)."""


def geography_settings(settings: Any):
    from engine.core.settings import GeographySettings
    return getattr(settings, "geography", None) or GeographySettings()


async def fetch_json(url: str, max_bytes: int | None = None) -> Any:
    """A public JSON document (bounded size and time), with CarlEgid's geography user agent."""
    import json

    from engine.domains.science.astronomy import AstronomyError, fetch_text

    try:
        text = await fetch_text(url, max_bytes=max_bytes, user_agent=USER_AGENT)
    except AstronomyError as exc:
        raise GeographyError(str(exc)) from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise GeographyError(f"{url}: the answer is not JSON ({text.strip()[:120]!r})") from exc
