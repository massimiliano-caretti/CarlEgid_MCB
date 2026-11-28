"""The weather by part of the day, computed by CarlEgid in the person's language (live 2026-10-24, chat 00000000)."""

from __future__ import annotations

from engine.integrations.weather import Forecast
from engine.integrations.weather.summary import beaufort, summary

# The hours of Oxford on 2026-10-24 16:00 -> 25 18:00 as Open-Meteo gave them (temp, rain, rain%, wind, gusts,
# direction degrees, WMO code)
ROWS = [
    ("2026-10-24T16:00", 11, 2.5, 100, 31.3, 57.6, 180, 63), ("2026-10-24T17:00", 11.7, 1.8, 100, 35.3, 65.2, 180, 61),
    ("2026-10-24T18:00", 12.2, 1.7, 100, 35.6, 65.5, 180, 61), ("2026-10-24T19:00", 13.4, 1.4, 100, 32.4, 59.8, 200, 61),
    ("2026-10-24T20:00", 14.6, 0.2, 100, 32, 59.4, 225, 51), ("2026-10-24T21:00", 14.7, 1.1, 100, 24.5, 45.4, 225, 55),
    ("2026-10-24T22:00", 13.1, 2.2, 98, 37.4, 68.4, 270, 61), ("2026-10-24T23:00", 12, 0.1, 82, 33.8, 62.6, 250, 51),
    *[(f"2026-10-25T{h:02d}:00", 9.6, 0, 10, 31, 57, 250, 0) for h in range(0, 6)],
    *[(f"2026-10-25T{h:02d}:00", 11, 0, 3, 43.9, 81.7, 270, 1) for h in range(6, 19)],
]


def _forecast():
    keys = ("temperature", "precipitation", "precipitation_probability", "wind", "gusts", "wind_direction", "weather")
    hourly = {key: [row[i + 1] for row in ROWS] for i, key in enumerate(keys)}
    return Forecast("Europe/London", 3600, [row[0] for row in ROWS], hourly,
                    {"temperature": "°C", "wind": "km/h"}, [], {}, {"time": "2026-10-24T16:45"}, 7)


def test_parts_of_the_day_in_italian_with_the_real_words():
    lines = summary(_forecast(), "it")
    assert lines[0].startswith("oggi, pomeriggio (16:00-18:00): 11-11.7 °C; pioggia moderata, pioggia debole")
    evening = lines[1]
    assert evening.startswith("oggi, sera (18:00-24:00): 12-14.7 °C") and "pioggerella leggera" in evening
    assert "grandine" not in " ".join(lines)
    tomorrow = [line for line in lines if line.startswith("domani, pomeriggio")][0]
    assert "fino a 43.9 km/h (vento fresco)" in tomorrow and "raffiche fino a 81.7 km/h (burrasca forte)" in tomorrow


def test_english_and_beaufort():
    assert summary(_forecast(), "en")[0].startswith("today, afternoon (16:00-18:00): 11-11.7 °C; moderate rain")
    assert beaufort(10) == "light breeze" and beaufort(68) == "gale" and beaufort(120) == "hurricane force"


def test_one_temperature_when_it_does_not_change_and_no_repeated_sky():
    lines = summary(_forecast(), "it")
    assert "domani, notte (00:00-06:00): 9.6 °C; sereno;" in lines[2]
    assert lines[1].count("pioggia debole") == 1


def test_imperial_units_rain_in_mm_and_beaufort_from_mph():
    """The line says "mm" and Beaufort is in km/h: inches and mp/h are converted for them (review 2026-10-29)."""
    forecast = _forecast()
    forecast.hourly_units.update({"wind": "mp/h", "precipitation": "inch", "temperature": "°F"})
    forecast.hourly["precipitation"] = [0.1] * len(forecast.times)
    forecast.hourly["wind"] = [27.0] * len(forecast.times)          # 27 mph = 43.5 km/h: strong, not moderate, breeze
    first = summary(forecast, "en")[0]
    assert "rain 5.1 mm" in first and "up to 27 mp/h (strong breeze)" in first
