"""Lettura della configurazione dell'applicazione."""

import configparser
from dataclasses import dataclass


@dataclass
class Config:
    host: str
    timeout: int


def load_config(path):
    parser = configparser.ConfigParser()
    parser.read(path)
    section = parser["server"]
    timeout = int(section.get("timeout", 30))
    return Config(host=section.get("host", "localhost"), timeout=timeout)
