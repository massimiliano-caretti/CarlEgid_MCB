"""Exports of a sketch: the BOM CSV and the netlist."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from engine.formats.fritzing.sketch import (
    Sketch, bom, netlist_dict, netlist_text,
)
from engine.formats.fritzing.xmlsafe import FritzingError



# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

def bom_csv(sketch: Sketch) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Count", "References", "Part", "Module ID", "Properties", "Definition"])
    for row in bom(sketch):
        writer.writerow([row["count"], " ".join(row["refs"]), row["title"], row["module"],
                         "; ".join(f"{k}={v}" for k, v in row["properties"].items()), row["definition"]])
    return buffer.getvalue()


EXPORTS = {"bom_csv": ("_bom.csv", bom_csv), "netlist_txt": ("_netlist.txt", netlist_text),
           "netlist_json": ("_netlist.json", lambda s: json.dumps(netlist_dict(s), indent=2, ensure_ascii=False))}


def export(sketch: Sketch, kinds: list[str], folder: Path, stem: str) -> list[Path]:
    files = []
    for kind in kinds:
        if kind not in EXPORTS:
            raise FritzingError(f"unknown export {kind!r} (use {', '.join(EXPORTS)})")
        suffix, render = EXPORTS[kind]
        from engine.security.guards.user_files import free_stem
        target = folder / f"{free_stem(folder, stem, [suffix])}{suffix}"     # never replaces an earlier export
        target.write_text(render(sketch), encoding="utf-8")
        files.append(target)
    return files
