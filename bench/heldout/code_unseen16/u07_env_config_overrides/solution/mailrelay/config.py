"""Settings: the defaults, then the TOML file, then MAILRELAY_<SECTION>__<KEY> environment variables."""

from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path

from mailrelay.defaults import DEFAULTS

PREFIX = "MAILRELAY_"
TRUE_WORDS = {"true", "yes", "1"}
FALSE_WORDS = {"false", "no", "0"}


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


def _convert(name: str, text: str, default):
    if isinstance(default, bool):
        word = text.strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        raise ConfigError(f"{name}: expected true/false/yes/no/1/0, got {text!r}")
    try:
        return type(default)(text)
    except ValueError:
        raise ConfigError(f"{name}: expected {type(default).__name__}, got {text!r}") from None


def merge_environ(settings: dict, environ) -> None:
    for name, text in environ.items():
        if not name.startswith(PREFIX) or "__" not in name[len(PREFIX):]:
            continue
        section, _, key = name[len(PREFIX):].lower().partition("__")
        if section not in DEFAULTS or key not in DEFAULTS[section]:
            raise ConfigError(f"{name}: unknown setting {section}.{key}")
        settings[section][key] = _convert(name, text, DEFAULTS[section][key])


def load(path: str | Path | None = None, environ=None) -> dict:
    settings = copy.deepcopy(DEFAULTS)
    if path is not None:
        with open(path, "rb") as handle:
            merge_file(settings, tomllib.load(handle), str(path))
    merge_environ(settings, os.environ if environ is None else environ)
    return settings
