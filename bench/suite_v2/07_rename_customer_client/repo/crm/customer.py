from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Customer:
    code: str
    name: str
    city: str
    vip: bool = False

    @property
    def display_name(self) -> str:
        return f"{self.name} ({self.city})" + (" *" if self.vip else "")


def load_customers(path: str | Path) -> list[Customer]:
    """CSV with columns code,name,city,vip (vip = yes/no)."""
    with open(path, newline="", encoding="utf-8") as handle:
        return [Customer(row["code"], row["name"], row["city"], row.get("vip", "no").strip().lower() == "yes")
                for row in csv.DictReader(handle)]
