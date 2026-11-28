import json
from pathlib import Path

from shop.models import Item


def save(items: list[Item], path: Path) -> None:
    rows = [{"name": i.name, "unit_price": i.unit_price, "quantity": i.quantity, "currency": i.currency}
            for i in items]
    Path(path).write_text(json.dumps(rows, indent=2), encoding="utf-8")


def load(path: Path) -> list[Item]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Item(row["name"], row["unit_price"], row.get("quantity", 1), row.get("currency", "EUR")) for row in rows]
