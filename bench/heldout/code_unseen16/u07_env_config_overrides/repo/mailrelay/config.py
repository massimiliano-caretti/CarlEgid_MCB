"""Settings: the defaults, then the TOML file."""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path

from mailrelay.defaults import DEFAULTS


class ConfigError(ValueError):
    pass


def _check_type(where: str, value, default):
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{where}: expected true or false, got {value!r}")
        return value
    if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if type(value) is not type(default):
        raise ConfigError(f"{where}: expected {type(default).__name__}, got {value!r}")
    return value


def merge_file(settings: dict, data: dict, source: str) -> None:
    for section, values in data.items():
        if section not in settings or not isinstance(values, dict):
            raise ConfigError(f"{source}: unknown section [{section}]")
        for key, value in values.items():
            if key not in settings[section]:
                raise ConfigError(f"{source}: unknown key {section}.{key}")
            settings[section][key] = _check_type(f"{source}: {section}.{key}", value, DEFAULTS[section][key])


def load(path: str | Path | None = None) -> dict:
    settings = copy.deepcopy(DEFAULTS)
    if path is not None:
        with open(path, "rb") as handle:
            merge_file(settings, tomllib.load(handle), str(path))
    return settings
