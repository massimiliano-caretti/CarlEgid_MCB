"""
ISO base media file format (ISO/IEC 14496-12) boxes, as used by HEIF / HEIC / AVIF images and Canon CR3 RAW files.

iter_boxes() lists the boxes of a range (size / largesize / to-the-end, uuid types); read_heif_meta() decodes the
still-image part of a `meta` box: handler, primary item, item infos (infe), item locations (iloc, file offsets or
the idat box), item properties (ispe sizes, pixi depths, irot rotations, auxC alpha) and their associations (ipma),
and item references (iref: grid tiles, thumbnails, metadata). Nothing is decoded; counts and depths are bounded.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Iterator

from engine.formats.photos import PhotoError

MAX_BOXES = 4096
MAX_ITEMS = 10000
MAX_EXTENTS = 65536              # extents of all the items of an iloc box together
MAX_DEPTH = 12
CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"dinf", b"iprp", b"ipco", b"edts", b"udta"}


@dataclass
class Box:
    type: bytes
    start: int                        # offset of the box header
    payload: int                      # offset of the payload (after size, type, largesize, uuid)
    end: int
    uuid: bytes = b""


def iter_boxes(data: bytes, start: int, end: int) -> Iterator[Box]:
    position = start
    for _ in range(MAX_BOXES):
        if position + 8 > end:
            return
        size, kind = struct.unpack(">I4s", data[position:position + 8])
        header = 8
        if size == 1:
            if position + 16 > end:
                return
            size = struct.unpack(">Q", data[position + 8:position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            return
        uuid = b""
        if kind == b"uuid":
            uuid = bytes(data[position + header:position + header + 16])
            header += 16
        yield Box(kind, position, position + header, position + size, uuid)
        position += size


def find_box(data: bytes, start: int, end: int, path: list[bytes]) -> Box | None:
    """The first box along a path of types (meta is a full box: its 4 version/flags bytes are skipped)."""
    box = None
    for kind in path:
        box = next((b for b in iter_boxes(data, start, end) if b.type == kind), None)
        if box is None:
            return None
        start, end = (box.payload + 4 if kind == b"meta" else box.payload), box.end
    return box


def file_brands(data: bytes) -> tuple[str, list[str]]:
    """Major brand and compatible brands of the ftyp box ("", [] when absent)."""
    first = next(iter_boxes(data, 0, min(len(data), 4096)), None)
    if first is None or first.type != b"ftyp" or first.end - first.payload < 8:
        return "", []
    raw = bytes(data[first.payload:first.end])
    major = raw[:4].decode("latin-1").strip()
    compatible = [raw[i:i + 4].decode("latin-1").strip() for i in range(8, len(raw) - 3, 4)]
    return major, compatible


@dataclass
class Item:
    id: int
    type: str
    name: str = ""
    content_type: str = ""
    hidden: bool = False
    extents: list[tuple[int, int]] = field(default_factory=list)       # (absolute offset, length)
    properties: list[int] = field(default_factory=list)                # indexes into HeifMeta.properties (0-based)


@dataclass
class Property:
    type: str
    values: dict


@dataclass
class HeifMeta:
    handler: str = ""
    primary: int = 0
    items: dict[int, Item] = field(default_factory=dict)
    properties: list[Property] = field(default_factory=list)
    references: list[tuple[str, int, list[int]]] = field(default_factory=list)    # (type, from, [to])

    def item_properties(self, item_id: int) -> list[Property]:
        item = self.items.get(item_id)
        if item is None:
            return []
        return [self.properties[i] for i in item.properties if 0 <= i < len(self.properties)]

    def property_of(self, item_id: int, kind: str) -> dict | None:
        return next((p.values for p in self.item_properties(item_id) if p.type == kind), None)

    def referenced(self, kind: str, to: int) -> list[int]:
        """Items that reference `to` with a reference of this type (e.g. the Exif item: cdsc -> image)."""
        return [source for ref, source, targets in self.references if ref == kind and to in targets]

    def targets(self, kind: str, source: int) -> list[int]:
        return [t for ref, src, targets in self.references if ref == kind and src == source for t in targets]


def read_heif_meta(data: bytes, meta: Box) -> HeifMeta:
    result = HeifMeta()
    idat: Box | None = None
    iloc: Box | None = None
    for box in iter_boxes(data, meta.payload + 4, meta.end):
        body = bytes(data[box.payload:box.end]) if box.type != b"idat" else b""
        if box.type == b"hdlr" and len(body) >= 12:
            result.handler = body[8:12].decode("latin-1")
        elif box.type == b"pitm" and len(body) >= 6:
            result.primary = struct.unpack(">H", body[4:6])[0] if body[0] == 0 else struct.unpack(">I", body[4:8])[0]
        elif box.type == b"iinf":
            _read_iinf(data, box, result)
        elif box.type == b"iloc":
            iloc = box
        elif box.type == b"idat":
            idat = box
        elif box.type == b"iprp":
            _read_iprp(data, box, result)
        elif box.type == b"iref":
            _read_iref(body, result)
    if iloc is not None:
        _read_iloc(bytes(data[iloc.payload:iloc.end]), result, idat)
    return result


def _read_iinf(data: bytes, box: Box, result: HeifMeta) -> None:
    version = data[box.payload]
    start = box.payload + (6 if version == 0 else 8)
    for entry in iter_boxes(data, start, box.end):
        if entry.type != b"infe" or len(result.items) >= MAX_ITEMS:
            continue
        body = bytes(data[entry.payload:entry.end])
        if len(body) < 4 or body[0] < 2:
            continue
        version, flags = body[0], int.from_bytes(body[1:4], "big")
        if version == 2:
            item_id, position = struct.unpack(">H", body[4:6])[0], 8
        else:
            item_id, position = struct.unpack(">I", body[4:8])[0], 10
        kind = body[position:position + 4].decode("latin-1")
        rest = body[position + 4:]
        name, _, rest = rest.partition(b"\x00")
        content_type = rest.partition(b"\x00")[0].decode("utf-8", "replace") if kind == "mime" else ""
        result.items[item_id] = Item(item_id, kind, name.decode("utf-8", "replace"), content_type, bool(flags & 1))


def _read_iloc(body: bytes, result: HeifMeta, idat: Box | None) -> None:
    if len(body) < 8:
        return
    version = body[0]
    offset_size, length_size = body[4] >> 4, body[4] & 15
    base_size, index_size = body[5] >> 4, (body[5] & 15 if version in (1, 2) else 0)
    position = 6
    count, position = (_uint(body, position, 2), position + 2) if version < 2 else (_uint(body, position, 4), position + 4)
    extents_left = MAX_EXTENTS        # zero-sized offset / length fields read no bytes: count the extents instead
    for _ in range(min(count, MAX_ITEMS)):
        if version < 2:
            item_id, position = _uint(body, position, 2), position + 2
        else:
            item_id, position = _uint(body, position, 4), position + 4
        method = 0
        if version in (1, 2):
            method, position = _uint(body, position, 2) & 15, position + 2
        position += 2                                            # data_reference_index
        base, position = _uint(body, position, base_size), position + base_size
        extents_count, position = _uint(body, position, 2), position + 2
        if extents_count > extents_left:
            raise PhotoError("iloc box with too many extents")
        extents_left -= extents_count
        extents = []
        for _ in range(extents_count):
            position += index_size
            offset, position = _uint(body, position, offset_size), position + offset_size
            length, position = _uint(body, position, length_size), position + length_size
            if method == 0:
                extents.append((base + offset, length))
            elif method == 1 and idat is not None:
                extents.append((idat.payload + base + offset, length))
        if position > len(body):
            raise PhotoError("damaged iloc box")
        item = result.items.get(item_id)
        if item is not None:
            item.extents = extents


def _uint(body: bytes, position: int, size: int) -> int:
    if size == 0:
        return 0
    if position + size > len(body):
        raise PhotoError("damaged box")
    return int.from_bytes(body[position:position + size], "big")


def _read_iprp(data: bytes, box: Box, result: HeifMeta) -> None:
    for child in iter_boxes(data, box.payload, box.end):
        if child.type == b"ipco":
            for prop in iter_boxes(data, child.payload, child.end):
                result.properties.append(Property(prop.type.decode("latin-1"),
                                                  _property_values(prop.type, bytes(data[prop.payload:prop.end]))))
                if len(result.properties) > MAX_ITEMS:
                    break
        elif child.type == b"ipma":
            body = bytes(data[child.payload:child.end])
            version, flags = body[0], int.from_bytes(body[1:4], "big")
            count = _uint(body, 4, 4)
            position = 8
            for _ in range(min(count, MAX_ITEMS)):
                size = 2 if version < 1 else 4
                item_id, position = _uint(body, position, size), position + size
                associations, position = _uint(body, position, 1), position + 1
                indexes = []
                for _ in range(associations):
                    if flags & 1:
                        value, position = _uint(body, position, 2) & 0x7FFF, position + 2
                    else:
                        value, position = _uint(body, position, 1) & 0x7F, position + 1
                    if value:
                        indexes.append(value - 1)
                item = result.items.get(item_id)
                if item is not None:
                    item.properties.extend(indexes)


def _property_values(kind: bytes, body: bytes) -> dict:
    if kind == b"ispe" and len(body) >= 12:
        width, height = struct.unpack(">II", body[4:12])
        return {"width": width, "height": height}
    if kind == b"pixi" and len(body) >= 5:
        return {"bits": list(body[5:5 + body[4]])}
    if kind == b"irot" and body:
        return {"angle": (body[0] & 3) * 90}
    if kind == b"imir" and body:
        return {"axis": body[0] & 1}
    if kind == b"auxC" and len(body) > 4:
        return {"urn": body[4:].partition(b"\x00")[0].decode("latin-1")}
    if kind == b"colr" and len(body) >= 4:
        return {"type": body[:4].decode("latin-1")}
    return {}


def _read_iref(body: bytes, result: HeifMeta) -> None:
    if len(body) < 4:
        return
    size = 2 if body[0] == 0 else 4
    for ref in iter_boxes(body, 4, len(body)):
        position = ref.payload
        source, position = _uint(body, position, size), position + size
        count, position = _uint(body, position, 2), position + 2
        targets = []
        for _ in range(min(count, MAX_ITEMS)):
            targets.append(_uint(body, position, size))
            position += size
        result.references.append((ref.type.decode("latin-1"), source, targets))
