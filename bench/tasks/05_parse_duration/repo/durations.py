"""Conversione di durate testuali."""


def parse_duration(text):
    """
    Converte una durata come "1h30m", "45s", "2h", "1h2m3s", "90m" in secondi (int).
    Unita': h (ore), m (minuti), s (secondi), nell'ordine h-m-s, ognuna al massimo una volta.
    Spazi ammessi intorno ("  1h 30m "). Stringa vuota o formato non valido: ValueError.
    """
    raise NotImplementedError
