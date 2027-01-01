"""Reading a DXF: group-code pairs, header, layers, blocks and entities (Drawing)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path


from engine.formats.cad.dxf.detect import (
    ACAD_VERSIONS,
    DWG_NOT_SUPPORTED,
    DxfError,
    INSUNITS,
    MAX_FILE_BYTES,
    MAX_PAIRS,
    detect,
)


# --------------------------------------------------------------------------- #
# Group-code pairs and sections
# --------------------------------------------------------------------------- #

def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")      # R12-R2004 files are in the drawing's ANSI code page


def read_pairs(text: str, max_pairs: int = MAX_PAIRS) -> list[tuple[int, str]]:
    lines = text.splitlines()
    if len(lines) // 2 > max_pairs:
        raise DxfError(f"more than {max_pairs:,} group codes: too large to read")
    pairs = []
    for index in range(0, len(lines) - 1, 2):
        raw = lines[index].strip()
        try:
            code = int(raw)
        except ValueError:
            raise DxfError(f"line {index + 1}: expected a group code, found {raw[:30]!r} (not an ASCII DXF file?)") \
                from None
        pairs.append((code, lines[index + 1].strip() if code != 1 else lines[index + 1].rstrip("\r\n")))
    return pairs


@dataclass
class Entity:
    type: str
    tags: list[tuple[int, str]]
    children: list["Entity"] = field(default_factory=list)       # POLYLINE vertices, INSERT attributes

    def get(self, code: int, default: str = "") -> str:
        return next((value for c, value in self.tags if c == code), default)

    def float(self, code: int, default: float = 0.0) -> float:
        return _finite(self.get(code), default)

    def int(self, code: int, default: int = 0) -> int:
        return int(self.float(code, default))

    def all(self, code: int) -> list[str]:
        return [value for c, value in self.tags if c == code]

    @property
    def layer(self) -> str:
        return self.get(8, "0")


def _finite(value: str, default: float = 0.0) -> float:
    """A group value as a number; default when it is empty, not a number, infinite or NaN."""
    try:
        number = float(value) if value != "" else default
    except ValueError:
        return default
    return number if math.isfinite(number) else default


@dataclass
class Layer:
    name: str
    colour: int = 7
    linetype: str = ""
    flags: int = 0

    @property
    def off(self) -> bool:
        return self.colour < 0

    @property
    def frozen(self) -> bool:
        return bool(self.flags & 1)

    @property
    def locked(self) -> bool:
        return bool(self.flags & 4)


@dataclass
class Block:
    name: str
    base: tuple[float, float]
    entities: list[Entity] = field(default_factory=list)
    flags: int = 0


@dataclass
class Drawing:
    path: Path
    header: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    layers: dict[str, Layer] = field(default_factory=dict)
    blocks: dict[str, Block] = field(default_factory=dict)
    entities: list[Entity] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def header_value(self, name: str, code: int | None = None, default: str = "") -> str:
        values = self.header.get(name) or []
        return next((v for c, v in values if code is None or c == code), default)

    @property
    def version(self) -> str:
        code = self.header_value("$ACADVER")
        return f"AutoCAD {ACAD_VERSIONS[code]} ({code})" if code in ACAD_VERSIONS else (code or "version not stated")

    @property
    def units(self) -> int | None:
        value = self.header_value("$INSUNITS")
        try:
            return int(value) if value != "" else None
        except ValueError:
            return None

    def units_text(self) -> str:
        units = self.units
        if units is None or units == 0:
            measurement = self.header_value("$MEASUREMENT")
            hint = {"0": "the drawing is set to imperial", "1": "the drawing is set to metric"}.get(measurement, "")
            return "units not stated" + (f" ({hint})" if hint else "") + ": ask what one unit means before cutting"
        return INSUNITS.get(units, f"code {units}")

    def model_entities(self) -> list[Entity]:
        return [e for e in self.entities if e.get(67) != "1"]

    def paper_entities(self) -> list[Entity]:
        return [e for e in self.entities if e.get(67) == "1"]


def _group_entities(pairs: list[tuple[int, str]], start: int, stop_types: tuple[str, ...]) -> tuple[list[Entity], int]:
    """Entities from pairs[start] until a code-0 pair whose value is in stop_types; POLYLINE gets its VERTEXes."""
    entities: list[Entity] = []
    index = start
    current: Entity | None = None
    parent: Entity | None = None                     # an open POLYLINE or INSERT with attributes
    while index < len(pairs):
        code, value = pairs[index]
        if code == 0:
            if value in stop_types:
                break
            current = Entity(value, [])
            if value in ("VERTEX", "ATTRIB") and parent is not None:
                parent.children.append(current)
            elif value == "SEQEND":
                parent = None
            else:
                entities.append(current)
                parent = current if value == "POLYLINE" or (value == "INSERT") else None
        elif current is not None:
            current.tags.append((code, value))
        index += 1
    return entities, index


def read_drawing(path: Path, max_bytes: int = MAX_FILE_BYTES) -> Drawing:
    path = Path(path)
    kind = detect(path)
    if kind == "dwg":
        raise DxfError(DWG_NOT_SUPPORTED)
    if kind == "dxf_binary":
        raise DxfError(f"{path.name} is a binary DXF: only ASCII DXF is read. Save it again as ASCII DXF from the CAD "
                       "program.")
    size = path.stat().st_size
    if size > max_bytes:
        raise DxfError(f"{path.name} is {size / 1e6:.1f} MB: larger than the {max_bytes / 1e6:.0f} MB read limit "
                       "(setting cad.max_file_mb)")
    return parse_drawing(_decode(path.read_bytes()), path)


def parse_drawing(text: str, path: Path = Path("drawing.dxf")) -> Drawing:
    pairs = read_pairs(text)
    drawing = Drawing(path)
    if not any(code == 0 and value == "SECTION" for code, value in pairs[:50]):
        raise DxfError(f"{path.name}: no SECTION at the start: not a DXF file")
    if not any(code == 0 and value == "EOF" for code, value in pairs[-5:]):
        drawing.problems.append("no EOF marker at the end: truncated file?")
    index = 0
    while index < len(pairs):
        code, value = pairs[index]
        if code == 0 and value == "SECTION" and index + 1 < len(pairs):
            name = pairs[index + 1][1]
            index += 2
            if name == "HEADER":
                index = _header(pairs, index, drawing)
            elif name == "TABLES":
                index = _tables(pairs, index, drawing)
            elif name == "BLOCKS":
                index = _blocks(pairs, index, drawing)
            elif name == "ENTITIES":
                drawing.entities, index = _group_entities(pairs, index, ("ENDSEC",))
            else:
                while index < len(pairs) and pairs[index] != (0, "ENDSEC"):
                    index += 1
        index += 1
    return drawing


def _header(pairs, index, drawing: Drawing) -> int:
    name = None
    while index < len(pairs) and pairs[index] != (0, "ENDSEC"):
        code, value = pairs[index]
        if code == 9:
            name = value
            drawing.header[name] = []
        elif name is not None:
            drawing.header[name].append((code, value))
        index += 1
    return index


def _tables(pairs, index, drawing: Drawing) -> int:
    entries, index = _group_entities(pairs, index, ("ENDSEC",))
    for entry in entries:
        if entry.type == "LAYER":
            name = entry.get(2, "0")
            drawing.layers[name] = Layer(name, entry.int(62, 7), entry.get(6), entry.int(70))
    return index


def _blocks(pairs, index, drawing: Drawing) -> int:
    while index < len(pairs) and pairs[index] != (0, "ENDSEC"):
        if pairs[index] == (0, "BLOCK"):
            tags = []
            index += 1
            while index < len(pairs) and pairs[index][0] != 0:
                tags.append(pairs[index])
                index += 1
            block_entity = Entity("BLOCK", tags)
            entities, index = _group_entities(pairs, index, ("ENDBLK", "ENDSEC"))
            name = block_entity.get(2) or block_entity.get(3)
            drawing.blocks[name] = Block(name, (block_entity.float(10), block_entity.float(20)), entities,
                                         block_entity.int(70))
            continue
        index += 1
    return index
