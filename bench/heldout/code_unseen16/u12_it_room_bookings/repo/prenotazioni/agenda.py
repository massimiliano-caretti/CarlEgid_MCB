from __future__ import annotations

from datetime import date, datetime

from prenotazioni.errori import Conflitto
from prenotazioni.intervalli import si_sovrappongono, unisci
from prenotazioni.modelli import Prenotazione


class Agenda:
    def __init__(self):
        self._prenotazioni: list[Prenotazione] = []

    def di_sala(self, sala: str, giorno: date | None = None) -> list[Prenotazione]:
        trovate = [p for p in self._prenotazioni if p.sala == sala and (giorno is None or p.giorno == giorno)]
        return sorted(trovate, key=lambda p: p.inizio)

    def _conflitto(self, nuova: Prenotazione) -> Prenotazione | None:
        for esistente in self.di_sala(nuova.sala, nuova.giorno):
            if si_sovrappongono(nuova.inizio, nuova.fine, esistente.inizio, esistente.fine):
                return esistente
        return None

    def prenota(self, sala: str, inizio: datetime, fine: datetime, chi: str = "") -> Prenotazione:
        nuova = Prenotazione(sala, inizio, fine, chi)
        esistente = self._conflitto(nuova)
        if esistente is not None:
            raise Conflitto(nuova, esistente)
        self._prenotazioni.append(nuova)
        return nuova

    def annulla(self, numero: int) -> bool:
        for indice, prenotazione in enumerate(self._prenotazioni):
            if prenotazione.numero == numero:
                del self._prenotazioni[indice]
                return True
        return False

    def libera(self, sala: str, inizio: datetime, fine: datetime) -> bool:
        """True se la sala è libera per tutto [inizio, fine)."""
        for esistente in self.di_sala(sala, inizio.date()):
            if si_sovrappongono(inizio, fine, esistente.inizio, esistente.fine):
                return False
        return True

    def occupazione(self, sala: str, giorno: date) -> list[tuple[datetime, datetime]]:
        return unisci([(p.inizio, p.fine) for p in self.di_sala(sala, giorno)])
