from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Contact:
    name: str
    email: str = ""
    phone: str | None = None
    city: str | None = None
    notes: str = ""
    tags: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "Contact":
        return cls(
            name=data["name"],
            email=data.get("email", ""),
            phone=data.get("phone"),
            city=data.get("city"),
            notes=data.get("notes", ""),
            tags=list(data.get("tags", [])),
        )

    def display_name(self) -> str:
        return self.name.strip() or self.email
