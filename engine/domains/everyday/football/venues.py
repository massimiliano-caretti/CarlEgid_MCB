"""
Where each team of the archive plays at home (its city), and the weather of a match day there: the daily record of
Open-Meteo's archive (ERA5 reanalysis; free, no key; declared online use when refreshed), kept in
<data_dir>/football/weather/<city>.json.

  CITY            team -> its home city (Serie A and Serie B since 2013/14)
  weather(city, day)   {"temp_max", "temp_min", "rain_mm", "wind_max_kmh"} of that day, from the saved record
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

CITY = {
    "Alessandria": "Alessandria", "Arezzo": "Arezzo", "Ascoli": "Ascoli Piceno", "Atalanta": "Bergamo",
    "Avellino": "Avellino", "Bari": "Bari", "Benevento": "Benevento", "Bologna": "Bologna", "Brescia": "Brescia",
    "Cagliari": "Cagliari", "Carpi": "Carpi", "Carrarese": "Carrara", "Catania": "Catania", "Catanzaro": "Catanzaro",
    "Cesena": "Cesena", "Chievo": "Verona", "Cittadella": "Cittadella", "Como": "Como", "Cosenza": "Cosenza",
    "Cremonese": "Cremona", "Crotone": "Crotone", "Empoli": "Empoli", "FeralpiSalo": "Salo", "Fiorentina": "Firenze",
    "Foggia": "Foggia", "Frosinone": "Frosinone", "Genoa": "Genova", "Inter": "Milano", "Juve Stabia":
    "Castellammare di Stabia", "Juventus": "Torino", "Latina": "Latina", "Lazio": "Roma", "Lecce": "Lecce",
    "Lecco": "Lecco", "Livorno": "Livorno", "Mantova": "Mantova", "Milan": "Milano", "Modena": "Modena",
    "Monza": "Monza", "Napoli": "Napoli", "Novara": "Novara", "Padova": "Padova", "Palermo": "Palermo",
    "Parma": "Parma", "Perugia": "Perugia", "Pescara": "Pescara", "Pisa": "Pisa", "Pordenone": "Pordenone",
    "Pro Vercelli": "Vercelli", "Reggiana": "Reggio Emilia", "Reggina": "Reggio Calabria", "Roma": "Roma",
    "Salernitana": "Salerno", "Sampdoria": "Genova", "Sassuolo": "Reggio Emilia", "Siena": "Siena", "Spal": "Ferrara",
    "Spezia": "La Spezia", "Sudtirol": "Bolzano", "Ternana": "Terni", "Torino": "Torino", "Trapani": "Trapani",
    "Udinese": "Udine", "Varese": "Varese", "Venezia": "Venezia", "Verona": "Verona", "Vicenza": "Vicenza",
    "Virtus Entella": "Chiavari", "Virtus Lanciano": "Lanciano",
}
# Fixed coordinates (a name search found Como in the Comoros, Latina in Spain and Salo in Finland)
COORDINATES = {
    "Alessandria": (44.913, 8.615), "Arezzo": (43.463, 11.880), "Ascoli Piceno": (42.854, 13.575),
    "Avellino": (40.914, 14.790), "Bari": (41.117, 16.872), "Benevento": (41.130, 14.782), "Bergamo": (45.698, 9.677),
    "Bologna": (44.494, 11.343), "Bolzano": (46.498, 11.355), "Brescia": (45.541, 10.211), "Cagliari": (39.223, 9.122),
    "Carpi": (44.784, 10.885), "Carrara": (44.079, 10.098), "Castellammare di Stabia": (40.702, 14.487),
    "Catania": (37.502, 15.087), "Catanzaro": (38.910, 16.587), "Cesena": (44.139, 12.243), "Chiavari": (44.317, 9.322),
    "Cittadella": (45.648, 11.784), "Como": (45.808, 9.085), "Cosenza": (39.298, 16.254), "Cremona": (45.133, 10.022),
    "Crotone": (39.081, 17.127), "Empoli": (43.718, 10.948), "Ferrara": (44.838, 11.620), "Firenze": (43.770, 11.256),
    "Foggia": (41.462, 15.545), "Frosinone": (41.640, 13.341), "Genova": (44.407, 8.934), "La Spezia": (44.103, 9.824),
    "Lanciano": (42.231, 14.390), "Latina": (41.467, 12.904), "Lecce": (40.353, 18.175), "Lecco": (45.856, 9.397),
    "Livorno": (43.548, 10.311), "Mantova": (45.157, 10.791), "Milano": (45.464, 9.190), "Modena": (44.647, 10.925),
    "Monza": (45.584, 9.274), "Napoli": (40.852, 14.268), "Novara": (45.446, 8.622), "Padova": (45.407, 11.876),
    "Palermo": (38.116, 13.361), "Parma": (44.801, 10.328), "Perugia": (43.111, 12.389), "Pescara": (42.461, 14.216),
    "Pisa": (43.716, 10.402), "Pordenone": (45.956, 12.660), "Reggio Calabria": (38.111, 15.647),
    "Reggio Emilia": (44.698, 10.631), "Roma": (41.903, 12.496), "Salerno": (40.682, 14.768), "Salo": (45.607, 10.520),
    "Siena": (43.319, 11.331), "Terni": (42.563, 12.643), "Torino": (45.070, 7.687), "Trapani": (38.018, 12.514),
    "Udine": (46.071, 13.235), "Varese": (45.820, 8.825), "Venezia": (45.441, 12.316), "Vercelli": (45.322, 8.419),
    "Verona": (45.438, 10.992), "Vicenza": (45.545, 11.535),
}
PAUSE_S = 20.0                                       # between cities: the free archive's per-minute limit
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
DAILY = ("temperature_2m_max", "temperature_2m_min", "precipitation_sum", "wind_speed_10m_max")


def folder(data_folder: Path) -> Path:
    return Path(data_folder) / "weather"


def _file(data_folder: Path, city: str) -> Path:
    return folder(data_folder) / f"{city.replace(' ', '_')}.json"


_LOADED: dict[str, dict] = {}


def weather(data_folder: Path, city: str, day: date) -> dict | None:
    path = _file(data_folder, city)
    key = str(path)
    if key not in _LOADED:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            daily = raw["daily"]
            _LOADED[key] = {d: {"temp_max": tx, "temp_min": tn, "rain_mm": r, "wind_max_kmh": w}
                            for d, tx, tn, r, w in zip(daily["time"], *(daily[k] for k in DAILY))}
        except (OSError, ValueError, KeyError):
            _LOADED[key] = {}
    return _LOADED[key].get(day.isoformat())


async def download(data_folder: Path, start: date, end: date, client, pause_s: float = PAUSE_S) -> dict:
    """Saves the daily weather of every city between start and end (one request per city, a pause between them,
    the cities already saved skipped)."""
    import asyncio

    target = folder(data_folder)
    target.mkdir(parents=True, exist_ok=True)
    done, failed = [], []
    for city in sorted(set(CITY.values())):
        if _file(data_folder, city).exists():
            continue
        latitude, longitude = COORDINATES[city]
        try:
            response = await client.get(ARCHIVE_URL, params={
                "latitude": latitude, "longitude": longitude, "start_date": start.isoformat(),
                "end_date": end.isoformat(), "daily": ",".join(DAILY), "timezone": "Europe/Rome"})
            response.raise_for_status()
            _file(data_folder, city).write_text(response.text, encoding="utf-8")
            done.append(city)
        except Exception as exc:                      # one city's failure never stops the others
            failed.append(f"{city}: {str(exc)[:80]}")
        await asyncio.sleep(pause_s)
    _LOADED.clear()
    return {"saved": done, "failed": failed}


__all__ = ["CITY", "download", "folder", "weather"]
