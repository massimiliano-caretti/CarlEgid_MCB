from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import count

from prenotazioni.errori import PrenotazioneNonValida

DURATA_MASSIMA = timedelta(hours=12)
_numeri = count(1)


@dataclass
class Prenotazione:
    sala: str
    inizio: datetime
    fine: datetime
    chi: str = ""
    numero: int = field(default_factory=lambda: next(_numeri))

    def __post_init__(self):
        if self.fine <= self.inizio:
            raise PrenotazioneNonValida("la fine deve essere dopo l'inizio")
        if self.fine - self.inizio > DURATA_MASSIMA:
            raise PrenotazioneNonValida("al massimo 12 ore")

    @property
    def giorno(self):
        return self.inizio.date()
