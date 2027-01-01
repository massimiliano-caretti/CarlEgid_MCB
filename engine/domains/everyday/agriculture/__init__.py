"""
Engine side of the Agriculture & Garden agent (engine/domains/everyday/agriculture/agent.py): orchard, vegetable
garden, fields, olive grove and vineyard. Every number is COMPUTED here from cited tables and the user's data, never
by the model; every result names its equation, table or source.

  et0.py         FAO-56 Penman-Monteith reference evapotranspiration (daily, monthly, hourly), the FAO-56 auxiliary
                 equations (pressure, vapour pressure, extraterrestrial and net radiation, wind height), Hargreaves
  crops.py       FAO-56 crop tables: Kc (Table 12), stage lengths (Table 11), rooting depth and depletion fraction
                 (Table 22), the Kc curve and its climate adjustment (eq. 62 / 65 / 66)
  water.py       soil water (Table 19), TAW / RAW, the daily root-zone water balance (FAO-56 ch. 8), irrigation need
  thermal.py     growing degree days (three methods), Winkler and Huglin indices, chilling hours, frost statistics
  risk.py        weather-driven risk rules: grapevine downy mildew primary infection (3-10 rule), olive fly
                 climatic suitability, spraying windows
  weather.py     Open-Meteo requests and the daily aggregation of hourly data for ET0; weather station exports
                 (Ecowitt, Weather Underground, Davis WeatherLink, generic CSV)
  treatments.py  dose per hectare / per tank, pre-harvest intervals, the organic-farming list (EU 2021/1165
                 Annex I, versioned), quarantine pests (EU 2019/1702 priority pests)
  soil.py        soil analysis reports (CSV / PDF text), unit conversions, fertiliser balance and manure equivalents
  wine.py        must and wine maths (Brix / SG / Oechsle / Baumé, potential alcohol, SO2, acidity), olive oil yield,
                 maturity indices
  phenology.py   BBCH growth stages (general scale, grapevine, olive)
  garden.py      bed layouts to scale (SVG / DXF), crop rotation by botanical family, companion tables, seeds and
                 germination tests, iCalendar files
  records.py     the field register (quaderno di campagna), seed inventory, hive inspections, costs and yields, the
                 season report (CSV in the data folder, exports to .xlsx / .csv)
  identify.py    plant / disease identification with a LOCAL classifier (ONNX) or Pl@ntNet (consent), quarantine
                 warnings on every match
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class AgricultureError(RuntimeError):
    """A computation, a file or a fetch that did not succeed (the message is for the model / the user)."""


def agriculture_settings(settings: Any):
    from engine.core.settings import AgricultureSettings
    return getattr(settings, "agriculture", None) or AgricultureSettings()


def data_folder(settings: Any) -> Path:
    """<paths.data_dir>/agriculture, or the folder of the agriculture.data_dir setting."""
    import os

    options = agriculture_settings(settings)
    if str(options.data_dir or "").strip():
        return Path(os.path.expanduser(str(options.data_dir)))
    return Path(settings.paths.data_dir) / "agriculture"


def number(value: Any, name: str) -> float:
    """A float from a number or a numeric text (decimal comma accepted); AgricultureError otherwise."""
    if isinstance(value, bool) or value is None:
        raise AgricultureError(f"{name}: a number is needed")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    try:
        return float(text)
    except ValueError:
        raise AgricultureError(f"{name}: {value!r} is not a number") from None
