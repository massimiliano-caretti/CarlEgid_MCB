"""
A minimal SAS .sas7bdat writer for tests (F092): no sample file is installed and none may be downloaded without the
owner's OK, and no installed library writes the format (pyreadstat reads it, but writes only dta / sav / por / xport).

What it writes, enough for two independent readers (pandas.read_sas, which CarlEgid uses, and ReadStat through
pyreadstat.read_sas7bdat):
  - a 64-bit, little-endian file, UTF-8 by default (alignment bytes 0x33, encoding code 20, release "9.0401M6");
  - a 1024-byte header, then pages of `page_size` bytes: one metadata page with the row-size, column-size,
    column-text, column-name, column-attributes subheaders and one format-and-label subheader per column; then
    data pages (page type 0x0100) with the rows, uncompressed, several pages when they do not fit in one;
  - numeric columns as 8-byte IEEE doubles (None = SAS missing "."), character columns as fixed-width text padded
    with blanks; names, labels and formats (DATE9. on a date column makes both readers return dates).

Layout facts (offsets of a 64-bit file) come from the public descriptions of the format, checked against the
pandas reader; nothing here is copied from SAS. Compression (RLE / RDC), 32-bit and big-endian files, truncated
numerics and mixed pages are not written.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = bytes(12) + bytes.fromhex("c2ea8160b31411cfbd92080009c7318c181f1011")
HEADER_SIZE = 1024
PAGE_HEADER = 40                                   # 64-bit page header: type at 32, block count at 34, count at 36
POINTER_SIZE = 24                                  # subheader pointer: offset 8, length 8, compression 1, type 1
SAS_MISSING = struct.pack("<Q", 0xFFFFFE0000000000)            # the "." missing value of a numeric column
EPOCH_1960_TO_2026 = 2_082_844_800.0                           # 2026-01-01 in seconds since 1960-01-01


@dataclass
class Column:
    name: str
    kind: str = "n"                    # "n" numeric (8 bytes), "c" character
    width: int = 8
    label: str = ""
    format: str = ""                   # e.g. "DATE" (with format_width 9: DATE9.), "$", "BEST"
    format_width: int = 0
    format_decimals: int = 0


def _signature(code: int) -> bytes:
    """The 8-byte signature of a 64-bit little-endian subheader: the 4-byte code, then 00 padding for the row-size
    and column-size subheaders (F7F7F7F7, F6F6F6F6), FF for the others (the sign extension of a negative code)."""
    return struct.pack("<I", code) + (bytes(4) if code in (0xF7F7F7F7, 0xF6F6F6F6) else b"\xff" * 4)


def _text_ref(index: int, offset: int, length: int) -> bytes:
    return struct.pack("<HHH", index, offset, length)


def write_sas7bdat(path: str | Path, columns: list[Column], rows: list[tuple], dataset: str = "DATA",
                   page_size: int = 4096, text_encoding: str = "utf-8", encoding_code: int = 20) -> Path:
    """The file; `encoding_code` is the header byte 70 (20 UTF-8, 62 Windows-1252, 0 unspecified), `text_encoding`
    how names, labels and values are encoded."""
    path = Path(path)
    # Row layout: every column at its offset, the row length rounded to 8
    offsets, position = [], 0
    for column in columns:
        width = 8 if column.kind == "n" else column.width
        offsets.append(position)
        position += width
    row_length = position + (-position) % 8

    # Text blob: every name, label and format, 4-byte aligned, after a 40-byte zero area (no compression literal)
    blob = bytearray(40)
    refs: dict[tuple[int, str], bytes] = {}

    def add_text(key: tuple[int, str], text: str) -> None:
        raw = text.encode(text_encoding)
        if not raw:
            refs[key] = _text_ref(0, 0, 0)
            return
        refs[key] = _text_ref(0, len(blob), len(raw))
        blob.extend(raw + bytes((-len(raw)) % 4))

    for index, column in enumerate(columns):
        add_text((index, "name"), column.name)
        add_text((index, "label"), column.label)
        add_text((index, "format"), column.format)
    if len(blob) > 32000:
        raise ValueError("too much header text for one column-text subheader")

    subheaders: list[bytes] = []
    # Row size (length 808): row length at 40, total rows at 48, column counts at 72 / 80, rows per mixed page at
    # 120; the creator-text lengths (lcs at 682, lcp at 706) stay 0, the file-label reference (len-130) empty
    rows_per_page = (page_size - PAGE_HEADER) // row_length
    row_size = bytearray(808)
    row_size[0:8] = _signature(0xF7F7F7F7)
    struct.pack_into("<QQ", row_size, 40, row_length, len(rows))
    struct.pack_into("<QQ", row_size, 72, len(columns), 0)
    struct.pack_into("<Q", row_size, 120, rows_per_page)
    subheaders.append(bytes(row_size))
    # Column size: the column count at 8
    subheaders.append(_signature(0xF6F6F6F6) + struct.pack("<Q", len(columns)) + bytes(8))
    # Column text: the blob, its size field = subheader length - 20 (ReadStat checks it, pandas reads that much)
    text = _signature(0xFFFFFFFD) + bytes(blob) + bytes(12)
    text = text[:8] + struct.pack("<H", len(text) - 20) + text[10:]
    subheaders.append(text)
    # Column names: 8 bytes (remainder + padding), 8 bytes per name (text ref + 2 padding), 12 trailing
    names = bytearray(_signature(0xFFFFFFFF) + bytes(8))
    for index in range(len(columns)):
        names += refs[(index, "name")] + bytes(2)
    names += bytes(12)
    struct.pack_into("<H", names, 8, len(names) - 20)
    subheaders.append(bytes(names))
    # Column attributes: per column the data offset (8), width (4), name flag (2), type (1: numeric, 2: char), 1 pad
    attributes = bytearray(_signature(0xFFFFFFFC) + bytes(8))
    for column, offset in zip(columns, offsets):
        width = 8 if column.kind == "n" else column.width
        flag = 4 if len(column.name) <= 8 else 2048
        attributes += struct.pack("<QIHBx", offset, width, flag, 1 if column.kind == "n" else 2)
    attributes += bytes(12)
    struct.pack_into("<H", attributes, 8, len(attributes) - 20)
    subheaders.append(bytes(attributes))
    # Format and label, one per column (length 64): format width / decimals at 24 / 26, format ref at 46, label ref
    # at 52
    for index, column in enumerate(columns):
        record = bytearray(64)
        record[0:8] = _signature(0xFFFFFBFE)
        struct.pack_into("<HH", record, 24, column.format_width, column.format_decimals)
        record[46:52] = refs[(index, "format")]
        record[52:58] = refs[(index, "label")]
        subheaders.append(bytes(record))

    # Metadata page: pointers after the page header, subheaders packed from the end of the page downwards
    meta = bytearray(page_size)
    struct.pack_into("<HHH", meta, 32, 0x0000, len(subheaders), len(subheaders))
    end = page_size
    for number, subheader in enumerate(subheaders):
        end -= len(subheader) + (-len(subheader)) % 8
        if end < PAGE_HEADER + POINTER_SIZE * len(subheaders):
            raise ValueError("the metadata does not fit in one page: use a larger page_size")
        meta[end:end + len(subheader)] = subheader
        struct.pack_into("<QQBB", meta, PAGE_HEADER + POINTER_SIZE * number, end, len(subheader), 0, 0)

    # Data pages
    encoded_rows = []
    for row in rows:
        record = bytearray(row_length)
        for column, offset, value in zip(columns, offsets, row):
            if column.kind == "n":
                record[offset:offset + 8] = SAS_MISSING if value is None else struct.pack("<d", float(value))
            else:
                raw = ("" if value is None else str(value)).encode(text_encoding)
                if len(raw) > column.width:
                    raise ValueError(f"{column.name}: {value!r} is wider than {column.width} bytes")
                record[offset:offset + column.width] = raw.ljust(column.width, b" ")
        encoded_rows.append(bytes(record))
    pages = [bytes(meta)]
    for start in range(0, len(encoded_rows), rows_per_page) or [0]:
        chunk = encoded_rows[start:start + rows_per_page]
        page = bytearray(page_size)
        struct.pack_into("<HHH", page, 32, 0x0100, len(chunk), 0)
        page[PAGE_HEADER:PAGE_HEADER + len(chunk) * row_length] = b"".join(chunk)
        pages.append(bytes(page))

    header = bytearray(HEADER_SIZE)
    header[0:32] = MAGIC
    header[32:40] = b"\x33\x22\x00\x33\x33\x01\x02\x31"         # 64-bit, 4-byte pad, little endian, UNIX
    header[70] = encoding_code
    header[84:92] = b"SAS FILE"
    header[92:156] = dataset.encode("ascii").ljust(64, b" ")
    header[156:164] = b"DATA    "
    struct.pack_into("<dd", header, 168, EPOCH_1960_TO_2026, EPOCH_1960_TO_2026)
    struct.pack_into("<dd", header, 184, EPOCH_1960_TO_2026, EPOCH_1960_TO_2026)
    struct.pack_into("<IIQ", header, 200, HEADER_SIZE, page_size, len(pages))
    header[224:232] = b"9.0401M6"
    header[232:248] = b"X64_SRV19".ljust(16, b"\x00")
    header[248:264] = b"10.0.17763".ljust(16, b"\x00")
    path.write_bytes(bytes(header) + b"".join(pages))
    return path
