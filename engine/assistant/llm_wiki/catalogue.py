"""
The two generated files of a wiki: index.md (the catalogue of the pages, one line each, grouped by kind; rebuilt
from memory on every write) and log.md (one line per event, append only, parseable: "date | event | name | by").
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from engine.assistant.llm_wiki.pages import KINDS, Record, first_line

LOG_TAIL_BYTES = 64_000


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_text(path: Path, text: str) -> None:
    """A file replaced whole (temporary file + rename): a reader never sees half of it."""
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


# --------------------------------------------------------------------------- #
# index.md
# --------------------------------------------------------------------------- #

def index_text(pages: dict[str, Record], source_count: int) -> str:
    lines = ["# Index", "", f"{len(pages)} pages, {source_count} sources. Rebuilt by the wiki on every write; "
             "do not edit (edit the pages).", ""]
    by_kind: dict[str, list[Record]] = {}
    for record in pages.values():
        by_kind.setdefault(str(record.meta.get("kind") or "note"), []).append(record)
    for kind in [*KINDS, *sorted(set(by_kind) - set(KINDS))]:
        group = sorted(by_kind.get(kind, []), key=lambda record: record.title.casefold())
        if group:
            lines += [f"## {kind}", ""]
            lines += [f"- [[{record.title}]]: {record.meta.get('summary') or first_line(record.body)}"
                      for record in group]
            lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# log.md
# --------------------------------------------------------------------------- #

def log_line(event: str, name: str, by: str, detail: str = "") -> str:
    parts = [now(), event, name, by or "?"] + ([detail] if detail else [])
    return " | ".join(part.replace("|", "/").replace("\n", " ") for part in parts) + "\n"


def append_log(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)


def log_tail(path: Path, lines: int) -> list[str]:
    """The last `lines` events, oldest first (only the end of the file is read)."""
    if not path.exists():
        return []
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(0, size - LOG_TAIL_BYTES))
        text = handle.read().decode("utf-8", "replace")
    found = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return found[-lines:]
