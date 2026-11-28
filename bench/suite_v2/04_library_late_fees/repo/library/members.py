from __future__ import annotations

from dataclasses import dataclass

TIERS = ("standard", "premium")


@dataclass(frozen=True)
class Member:
    id: str
    name: str
    tier: str = "standard"

    def __post_init__(self) -> None:
        if self.tier not in TIERS:
            raise ValueError(f"unknown tier {self.tier!r}")
