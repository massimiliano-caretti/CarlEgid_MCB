"""Conversione di durate testuali."""

import re

PATTERN = re.compile(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?")


def parse_duration(text):
    """
    Converte una durata come "1h30m", "45s", "2h", "1h2m3s", "90m" in secondi (int).
    Unita': h (ore), m (minuti), s (secondi), nell'ordine h-m-s, ognuna al massimo una volta.
    Spazi ammessi intorno ("  1h 30m "). Stringa vuota o formato non valido: ValueError.
    """
    stripped = (text or "").strip()
    match = PATTERN.fullmatch(stripped)
    if not stripped or match is None or not any(match.groups()):
        raise ValueError(f"durata non valida: {text!r}")
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds
