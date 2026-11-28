from __future__ import annotations

from weatherapp.config import load_config


def describe(path: str | None = None) -> str:
    config = load_config(path) if path else load_config()
    unit = "°C" if config.units == "metric" else "°F"
    return f"{len(config.cities)} cities ({', '.join(config.cities)}), {unit}, timeout {config.timeout_s}s"
