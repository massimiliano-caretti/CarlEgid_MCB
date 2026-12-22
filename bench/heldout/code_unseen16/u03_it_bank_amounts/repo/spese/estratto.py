from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from spese.categorie import categoria
from spese.numeri import parse_amount, parse_date


@dataclass
class Movimento:
    data: date
    descrizione: str
    importo: Decimal

    @property
    def categoria(self) -> str:
        return categoria(self.descrizione)


def leggi(path: str | Path) -> list[Movimento]:
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle, delimiter=";"))
    movimenti = []
    for row in rows[1:]:
        if not row or not "".join(row).strip():
            continue
        movimenti.append(Movimento(parse_date(row[0]), row[1].strip(), parse_amount(row[2])))
    return movimenti


def totali_per_categoria(movimenti: list[Movimento]) -> dict[str, Decimal]:
    totali: dict[str, Decimal] = {}
    for movimento in movimenti:
        totali[movimento.categoria] = totali.get(movimento.categoria, Decimal("0.00")) + movimento.importo
    return dict(sorted(totali.items()))
