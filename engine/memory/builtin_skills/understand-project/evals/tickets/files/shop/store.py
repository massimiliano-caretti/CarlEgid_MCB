import json
from pathlib import Path


def save(show, seats, total):
    path = Path("orders.jsonl")
    with path.open("a") as out:
        out.write(json.dumps({"show": show, "seats": seats, "total": total}) + "\n")
    return total
