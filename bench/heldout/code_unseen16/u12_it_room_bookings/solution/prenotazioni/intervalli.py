"""Confronto di intervalli di tempo."""

from __future__ import annotations

from datetime import datetime


def si_sovrappongono(a_inizio: datetime, a_fine: datetime, b_inizio: datetime, b_fine: datetime) -> bool:
    """Intervalli [inizio, fine): la fine è esclusa, due prenotazioni consecutive non si sovrappongono."""
    return a_inizio < b_fine and b_inizio < a_fine


def unisci(intervalli: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """Intervalli ordinati e fusi quando si toccano o si sovrappongono."""
    risultato: list[list[datetime]] = []
    for inizio, fine in sorted(intervalli):
        if risultato and inizio <= risultato[-1][1]:
            risultato[-1][1] = max(risultato[-1][1], fine)
        else:
            risultato.append([inizio, fine])
    return [(inizio, fine) for inizio, fine in risultato]
