from __future__ import annotations

import json
from pathlib import Path

from addressbook.models import Contact


def load(path: str | Path) -> list[Contact]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Contact.from_dict(item) for item in raw]


def by_city(contacts: list[Contact], city: str | None) -> list[Contact]:
    if not city:
        return list(contacts)
    wanted = city.casefold()
    return [c for c in contacts if (c.city or "").casefold() == wanted]


def sorted_contacts(contacts: list[Contact]) -> list[Contact]:
    return sorted(contacts, key=lambda c: c.display_name().casefold())
