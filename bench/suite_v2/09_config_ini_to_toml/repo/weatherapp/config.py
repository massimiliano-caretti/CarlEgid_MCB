"""Configuration of weatherapp."""

from __future__ import annotations

import configparser
from dataclasses import dataclass, field
from pathlib import Path

UNITS = ("metric", "imperial")
DEFAULT_PATH = "settings.ini"


@dataclass(frozen=True)
class AppConfig:
    api_url: str = "https://api.example.invalid/v2/forecast"
    timeout_s: int = 10
    units: str = "metric"
    cities: list[str] = field(default_factory=lambda: ["Roma"])
    cache_enabled: bool = True


def load_config(path: str | Path = DEFAULT_PATH) -> AppConfig:
    parser = configparser.ConfigParser()
    if not parser.read(path, encoding="utf-8"):
        raise FileNotFoundError(path)
    section = parser["weather"] if parser.has_section("weather") else {}
    defaults = AppConfig()
    timeout = int(section.get("timeout_s", defaults.timeout_s))
    if timeout <= 0:
        raise ValueError("timeout_s must be positive")
    units = section.get("units", defaults.units)
    if units not in UNITS:
        raise ValueError(f"units must be one of {UNITS}")
    cities = [c.strip() for c in section["cities"].split(",") if c.strip()] if "cities" in section else defaults.cities
    cache = parser.getboolean("weather", "cache_enabled") if "cache_enabled" in section else defaults.cache_enabled
    return AppConfig(section.get("api_url", defaults.api_url), timeout, units, cities, cache)
