from __future__ import annotations

from collections import Counter
from typing import Iterable

from crm.customer import Customer


def customers_by_city(customers: Iterable[Customer]) -> dict[str, int]:
    return dict(sorted(Counter(c.city for c in customers).items()))


def vip_names(customers: Iterable[Customer]) -> list[str]:
    return sorted(c.name for c in customers if c.vip)
