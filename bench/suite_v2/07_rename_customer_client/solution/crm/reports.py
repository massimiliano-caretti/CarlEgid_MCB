from __future__ import annotations

from collections import Counter
from typing import Iterable

from crm.client import Client


def clients_by_city(clients: Iterable[Client]) -> dict[str, int]:
    return dict(sorted(Counter(c.city for c in clients).items()))


def vip_names(clients: Iterable[Client]) -> list[str]:
    return sorted(c.name for c in clients if c.vip)
