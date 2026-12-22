from __future__ import annotations

import json
import time
from pathlib import Path


def enqueue(settings: dict, message: dict) -> Path:
    folder = Path(settings["spool"]["path"])
    folder.mkdir(parents=True, exist_ok=True)
    used = sum(item.stat().st_size for item in folder.glob("*.json"))
    if used > settings["spool"]["max_mb"] * 1024 * 1024:
        raise OSError("spool full")
    path = folder / f"{time.time_ns()}.json"
    path.write_text(json.dumps(message), encoding="utf-8")
    return path
