"""
Reading Anki packages (.apkg / .colpkg) with the standard library only: a zip holding an SQLite collection
(collection.anki21 or collection.anki2) whose `notes` table keeps the fields of each note separated by 0x1f.
Packages saved by Anki 2.1.50+ in the new format only (collection.anki21b, zstd-compressed) are refused with a hint:
export again from Anki with "Support older Anki versions" ticked.
"""

from __future__ import annotations

import html
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path

TAG = re.compile(r"<[^>]+>")
SOUND = re.compile(r"\[sound:[^\]]+\]")


def _plain(field: str) -> str:
    value = SOUND.sub("", field.replace("<br>", "\n").replace("<br/>", "\n").replace("<div>", "\n"))
    return html.unescape(TAG.sub("", value)).strip()


def read_apkg(path: Path, limit: int = 20000) -> list[dict]:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        member = next((n for n in ("collection.anki21", "collection.anki2") if n in names), None)
        if member is None:
            if "collection.anki21b" in names:
                raise ValueError("this package uses Anki's new compressed format: export it again from Anki with "
                                 "'Support older Anki versions' ticked")
            raise ValueError("not an Anki package (no collection inside)")
        with tempfile.TemporaryDirectory(prefix="carlegid-apkg-") as folder:
            target = Path(folder) / "collection.sqlite"
            target.write_bytes(archive.read(member))
            connection = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
            try:
                rows = connection.execute("SELECT flds, tags FROM notes LIMIT ?", (int(limit),)).fetchall()
            finally:
                connection.close()
    cards = []
    for fields, tags in rows:
        parts = [_plain(part) for part in str(fields).split("\x1f")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            cards.append({"front": parts[0], "back": parts[1], "tags": str(tags or "").split()})
    return cards
