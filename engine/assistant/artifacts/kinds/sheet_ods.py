"""
The spreadsheet kind's .ods export, finished after LibreOffice: a conversion without a window (office.py) writes no
view settings, so the frozen rows and columns of the .xlsx would be lost; they are written into the .ods's
settings.xml as LibreOffice itself writes them (a frozen split per sheet), the rest of the file left byte for byte.

  with_frozen_panes(data, book)   the .ods bytes with each frozen sheet's split (unchanged when none is frozen, or
                                  when the file already has view settings)
"""

from __future__ import annotations

import io
import zipfile
from html import escape

SETTINGS = "settings.xml"
VIEW_SET = '<config:config-item-set config:name="ooo:view-settings">'


def _item(name: str, kind: str, value) -> str:
    return f'<config:config-item config:name="{name}" config:type="{kind}">{value}</config:config-item>'


def _table(sheet: dict) -> str:
    rows, cols = sheet.get("freeze", 0), sheet.get("freezeCols", 0)
    return (f'<config:config-item-map-entry config:name="{escape(sheet["name"])}">'
            + _item("HorizontalSplitMode", "short", 2 if cols else 0) + _item("VerticalSplitMode", "short", 2 if rows else 0)
            + _item("HorizontalSplitPosition", "int", cols) + _item("VerticalSplitPosition", "int", rows)
            + _item("ActiveSplitRange", "short", 3 if rows and cols else 2)
            + _item("PositionLeft", "int", 0) + _item("PositionRight", "int", cols)
            + _item("PositionTop", "int", 0) + _item("PositionBottom", "int", rows)
            + "</config:config-item-map-entry>")


def _views(book: dict) -> str:
    sheets = book.get("sheets", [])
    frozen = [sheet for sheet in sheets if sheet.get("freeze") or sheet.get("freezeCols")]
    if not frozen:
        return ""
    active = sheets[min(book.get("active", 0), len(sheets) - 1)]["name"]
    return ('<config:config-item-map-indexed config:name="Views"><config:config-item-map-entry>'
            + _item("ViewId", "string", "view1")
            + '<config:config-item-map-named config:name="Tables">' + "".join(_table(sheet) for sheet in frozen)
            + "</config:config-item-map-named>" + _item("ActiveTable", "string", escape(active))
            + "</config:config-item-map-entry></config:config-item-map-indexed>")


def with_frozen_panes(data: bytes, book: dict) -> bytes:
    views = _views(book)
    if not views:
        return data
    source = zipfile.ZipFile(io.BytesIO(data))
    if SETTINGS not in source.namelist():
        return data
    settings = source.read(SETTINGS).decode("utf-8")
    if 'config:name="Views"' in settings or VIEW_SET not in settings:
        return data
    start = settings.index(VIEW_SET) + len(VIEW_SET)
    end = settings.index("</config:config-item-set>", start)
    settings = settings[:end] + views + settings[end:]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:                 # the same entries in the same order (mimetype first,
        for info in source.infolist():                        # stored as it was)
            body = settings.encode("utf-8") if info.filename == SETTINGS else source.read(info.filename)
            target.writestr(info, body, compress_type=info.compress_type)
    return out.getvalue()
