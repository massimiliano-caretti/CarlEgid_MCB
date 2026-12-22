from __future__ import annotations

import re
from dataclasses import dataclass

LINE = re.compile(r"^(?P<time>\S+)\s+(?P<level>[A-Za-z]+)\s+\[(?P<component>[^\]]+)\]\s?(?P<message>.*)$")


@dataclass(frozen=True)
class Record:
    time: str
    level: str
    component: str
    message: str


def parse(line: str) -> Record | None:
    match = LINE.match(line.rstrip("\n"))
    if not match:
        return None
    return Record(match["time"], match["level"], match["component"], match["message"])
