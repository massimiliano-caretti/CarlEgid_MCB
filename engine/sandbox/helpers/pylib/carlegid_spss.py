"""
Pure-Python reader of SPSS system files (.sav, and the zlib-compressed .zsav), used when pyreadstat is not installed.

Written from the documented system-file format (the PSPP manual, "System File Format"). The file is read as untrusted
data: every count and length is checked against the bytes that are really there, nothing in it is ever executed,
and the reader is a generator over the cases so a caller decides how many it reads.

Layout of a system file (all integers 32-bit, all numbers IEEE doubles, the byte order given by the header):

  header (176 bytes)     "$FL2" ("$FL3" = .zsav), product, layout code (2/3, gives the byte order), case size in
                         8-byte slots, compression (0 none, 1 bytecode, 2 zlib), weight slot, case count, bias,
                         creation date/time, file label
  type 2  variable       one per 8-byte slot: width (0 numeric, 1-255 string, -1 continuation of a long string),
                         label, missing values (1-3 discrete, -2 range, -3 range + one value), print/write format, name
  type 3+4 value labels  (value, label) pairs, then the list of the variables (slot indexes) they apply to
  type 6  document       lines of 80 characters
  type 7  extension      subtype 3 machine integers (code page), 4 machine floats (SYSMIS/HIGHEST/LOWEST),
                         11 display (measurement level, width, alignment), 13 long variable names, 14 very long
                         strings (> 255 bytes: segments of 255 bytes, ceil(width / 252) of them), 16 64-bit case count, 20 encoding,
                         21 value labels of long strings, 22 missing values of long strings; others are skipped
  type 999               end of the dictionary
  data                   uncompressed slots; bytecode blocks (8 command bytes: 1-251 = value - bias, 253 = a raw
                         slot follows, 254 = 8 spaces, 255 = system missing, 252 = end, 0 = padding); .zsav: the
                         bytecode stream in zlib blocks, located by the trailer at the end of the file
"""

from __future__ import annotations

import codecs
import math
import struct
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta

MAX_DICTIONARY_RECORDS = 1_000_000          # a corrupt file never makes the reader loop for ever
MAX_RECORD_BYTES = 64 * 1024 * 1024         # one extension record larger than this is refused
MAX_ZBLOCK_BYTES = 64 * 1024 * 1024         # one inflated .zsav block larger than this is refused

FORMAT_NAMES = {
    1: "A", 2: "AHEX", 3: "COMMA", 4: "DOLLAR", 5: "F", 6: "IB", 7: "PIBHEX", 8: "P", 9: "PIB", 10: "PK", 11: "RB",
    12: "RBHEX", 15: "Z", 16: "N", 17: "E", 20: "DATE", 21: "TIME", 22: "DATETIME", 23: "ADATE", 24: "JDATE",
    25: "DTIME", 26: "WKDAY", 27: "MONTH", 28: "MOYR", 29: "QYR", 30: "WKYR", 31: "PCT", 32: "DOT", 33: "CCA",
    34: "CCB", 35: "CCC", 36: "CCD", 37: "CCE", 38: "EDATE", 39: "SDATE", 40: "MTIME", 41: "YMDHMS",
}
# Formats whose numbers are seconds since 14 October 1582 (the Gregorian epoch of SPSS)
DATE_FORMATS = {"DATE", "DATETIME", "ADATE", "JDATE", "MOYR", "QYR", "WKYR", "EDATE", "SDATE", "YMDHMS"}
DURATION_FORMATS = {"TIME", "DTIME", "MTIME"}
SPSS_EPOCH = datetime(1582, 10, 14)
MEASURES = {1: "nominal", 2: "ordinal", 3: "scale"}
ALIGNMENTS = {0: "left", 1: "right", 2: "center"}
CODE_PAGES = {65001: "utf-8", 1252: "cp1252", 28591: "latin-1", 2: "latin-1", 3: "latin-1", 20127: "ascii",
              1250: "cp1250", 1251: "cp1251", 1253: "cp1253", 1254: "cp1254", 1255: "cp1255", 1256: "cp1256",
              1257: "cp1257", 1258: "cp1258", 932: "cp932", 936: "gbk", 949: "cp949", 950: "cp950", 874: "cp874",
              28592: "iso8859-2", 28605: "iso8859-15"}


class SpssFormatError(ValueError):
    """The bytes are not a readable SPSS system file."""


@dataclass
class Variable:
    """One variable of the dictionary (a long string spans several slots, a very long string several segments)."""
    name: str
    short_name: str
    width: int                       # 0 = numeric, otherwise the string width in bytes
    slot: int                        # first 8-byte slot of the case (0-based)
    slots: int                       # 8-byte slots it takes (all its segments)
    label: str = ""
    print_format: str = ""
    write_format: str = ""
    format_type: str = ""
    missing: list = field(default_factory=list)          # discrete user-missing values
    missing_range: tuple | None = None                   # (low, high) user-missing range (numeric only)
    value_labels: dict = field(default_factory=dict)
    measure: str | None = None
    display_width: int | None = None
    alignment: str | None = None
    segments: list = field(default_factory=list)          # (slot, width) of each segment

    @property
    def is_numeric(self) -> bool:
        return self.width == 0

    def is_user_missing(self, value) -> bool:
        if value is None:
            return False
        if value in self.missing:
            return True
        if self.missing_range is not None and self.is_numeric:
            low, high = self.missing_range
            return low <= value <= high
        return False


def spss_datetime(seconds: float | None):
    """An SPSS date number (seconds since 1582-10-14) as a datetime (None stays None)."""
    if seconds is None or not math.isfinite(seconds):
        return None
    try:
        return SPSS_EPOCH + timedelta(seconds=seconds)
    except OverflowError:
        return None


def format_text(packed: int) -> tuple[str, str]:
    """(format name, 'F8.2'-style text) of a packed print/write format."""
    kind, width, decimals = (packed >> 16) & 0xFF, (packed >> 8) & 0xFF, packed & 0xFF
    name = FORMAT_NAMES.get(kind, f"type{kind}")
    return name, f"{name}{width}" + (f".{decimals}" if decimals else "")


class _Bytes:
    """A bounded cursor over the dictionary part of the file."""

    def __init__(self, handle, endian: str):
        self.handle = handle
        self.endian = endian

    def read(self, size: int) -> bytes:
        if size < 0 or size > MAX_RECORD_BYTES:
            raise SpssFormatError(f"implausible record size {size}")
        data = self.handle.read(size)
        if len(data) != size:
            raise SpssFormatError("the file ends inside the dictionary")
        return data

    def int32(self) -> int:
        return struct.unpack(self.endian + "i", self.read(4))[0]

    def ints(self, count: int) -> tuple:
        return struct.unpack(self.endian + f"{count}i", self.read(4 * count))

    def double(self) -> float:
        return struct.unpack(self.endian + "d", self.read(8))[0]


class SavFile:
    """
    The dictionary of a .sav/.zsav file (read on open) and a generator over its cases.

        sav = SavFile(path)
        sav.variables, sav.case_count, sav.encoding, sav.file_label, sav.weight, sav.documents
        for row in sav.cases(limit=1000): ...      # list of values per variable: float/None (numeric) or str
    """

    def __init__(self, path: str, encoding: str | None = None):
        self.path = path
        self.variables: list[Variable] = []
        self.documents: list[str] = []
        self.warnings: list[str] = []
        self.sysmis = -1.7976931348623157e308
        self.highest = 1.7976931348623157e308
        self.lowest = -1.7976931348623157e308
        self._raw_encoding: str | None = None
        self._forced_encoding = encoding
        with open(path, "rb") as handle:
            self._read_dictionary(handle)
            self.data_offset = handle.tell()

    # -- dictionary ---------------------------------------------------------------------------------------------

    def _read_dictionary(self, handle) -> None:
        header = handle.read(176)
        if len(header) < 176 or header[:4] not in (b"$FL2", b"$FL3"):
            raise SpssFormatError("not an SPSS system file (no $FL2/$FL3 signature)")
        self.zlib_file = header[:4] == b"$FL3"
        endian = "<"
        layout = struct.unpack("<i", header[64:68])[0]
        if layout not in (2, 3):
            endian = ">"
            layout = struct.unpack(">i", header[64:68])[0]
            if layout not in (2, 3):
                raise SpssFormatError("unknown layout code (byte order)")
        self.endian = endian
        self.product = header[4:64].decode("latin-1").strip()
        self.case_size, self.compression, weight_slot, case_count = struct.unpack(endian + "4i", header[68:84])
        self.bias = struct.unpack(endian + "d", header[84:92])[0]
        self._creation = (header[92:101], header[101:109])
        self._label_raw = header[109:173]
        self.case_count = case_count if case_count >= 0 else None
        if self.compression not in (0, 1, 2):
            raise SpssFormatError(f"unknown compression {self.compression}")
        if self.compression == 2 and not self.zlib_file:
            raise SpssFormatError("zlib compression in a $FL2 file")

        cursor = _Bytes(handle, endian)
        slot_records: list[dict] = []                # one per 8-byte slot (continuations included)
        label_sets: list[tuple[dict, list[int]]] = []
        extensions: dict[int, list[bytes]] = {}
        for _ in range(MAX_DICTIONARY_RECORDS):
            kind = cursor.int32()
            if kind == 2:
                slot_records.append(self._variable_record(cursor))
            elif kind == 3:
                labels = []
                for _ in range(self._count(cursor.int32())):
                    value = cursor.read(8)
                    length = cursor.read(1)[0]
                    padded = ((length + 1 + 7) // 8) * 8 - 1
                    labels.append((value, cursor.read(padded)[:length]))
                if cursor.int32() != 4:
                    raise SpssFormatError("value labels without their variable list (record 4)")
                indexes = list(cursor.ints(self._count(cursor.int32())))
                label_sets.append((labels, indexes))
            elif kind == 6:
                lines = self._count(cursor.int32())
                self._documents_raw = [cursor.read(80) for _ in range(lines)]
            elif kind == 7:
                subtype, size, count = cursor.ints(3)
                if size < 0 or count < 0 or size * count > MAX_RECORD_BYTES:
                    raise SpssFormatError("implausible extension record")
                extensions.setdefault(subtype, []).append(cursor.read(size * count))
            elif kind == 999:
                cursor.int32()
                break
            else:
                raise SpssFormatError(f"unknown dictionary record type {kind}")
        else:
            raise SpssFormatError("dictionary without its end record")

        self._apply_machine_info(extensions)
        self._build_variables(slot_records, extensions)
        self._apply_value_labels(label_sets, slot_records)
        self._apply_extensions(extensions)
        if weight_slot > 0:
            self.weight = next((v.name for v in self.variables if v.slot == weight_slot - 1), None)
        else:
            self.weight = None
        self.documents = [self.decode(line).rstrip() for line in getattr(self, "_documents_raw", [])]
        self.file_label = self.decode(self._label_raw).strip()
        date, time = (self.decode(part).strip() for part in self._creation)
        self.created = f"{date} {time}".strip()

    @staticmethod
    def _count(value: int) -> int:
        if value < 0 or value > MAX_RECORD_BYTES:
            raise SpssFormatError(f"implausible count {value}")
        return value

    def _variable_record(self, cursor: _Bytes) -> dict:
        width, has_label, missing_count, print_format, write_format = cursor.ints(5)
        name = cursor.read(8)
        record = {"width": width, "name": name, "print": print_format, "write": write_format, "label": b"",
                  "missing": [], "missing_count": missing_count}
        if has_label:
            length = cursor.int32()
            record["label"] = cursor.read(((self._count(length) + 3) // 4) * 4)[:length]
        if missing_count:
            if abs(missing_count) > 3 or missing_count == -1:
                raise SpssFormatError(f"invalid missing-value count {missing_count}")
            record["missing"] = [cursor.read(8) for _ in range(abs(missing_count))]
        return record

    def _apply_machine_info(self, extensions: dict) -> None:
        for data in extensions.get(4, [])[:1]:
            if len(data) >= 24:
                self.sysmis, self.highest, self.lowest = struct.unpack(self.endian + "3d", data[:24])
        names = [d.decode("ascii", "replace").strip("\x00 ") for d in extensions.get(20, [])[:1]]
        if names and names[0]:
            self._raw_encoding = names[0]
        else:
            for data in extensions.get(3, [])[:1]:
                if len(data) >= 32:
                    code_page = struct.unpack(self.endian + "8i", data[:32])[7]
                    self._raw_encoding = CODE_PAGES.get(code_page)
        self.encoding = self._python_encoding(self._forced_encoding or self._raw_encoding)

    def _python_encoding(self, name: str | None) -> str:
        if name:
            try:
                return codecs.lookup(name.replace("_", "-")).name
            except LookupError:
                self.warnings.append(f"unknown encoding {name!r}: read as windows-1252")
        return "cp1252"

    def decode(self, raw: bytes) -> str:
        """Text of the file: its encoding, then windows-1252, then latin-1 (never fails)."""
        for encoding in (self.encoding, "cp1252"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode("latin-1")

    def _number(self, raw: bytes) -> float:
        return struct.unpack(self.endian + "d", raw)[0]

    def _build_variables(self, slots: list[dict], extensions: dict) -> None:
        if not slots:
            raise SpssFormatError("no variables in the dictionary")
        index = 0
        while index < len(slots):
            record = slots[index]
            if record["width"] < 0:
                raise SpssFormatError("a continuation record without its variable")
            width = record["width"]
            span = 1 if width == 0 else (width + 7) // 8
            for follower in slots[index + 1:index + span]:
                if follower["width"] != -1:
                    raise SpssFormatError("a long string without its continuation records")
            short = self.decode(record["name"]).rstrip()
            fmt_name, print_text = format_text(record["print"])
            variable = Variable(name=short, short_name=short, width=width, slot=index, slots=span,
                                label=self.decode(record["label"]), print_format=print_text,
                                write_format=format_text(record["write"])[1], format_type=fmt_name,
                                segments=[(index, width)])
            count = record["missing_count"]
            values = record["missing"]
            if width == 0:
                numbers = [self._number(v) for v in values]
                if count < 0:
                    variable.missing_range = (numbers[0], numbers[1])
                    variable.missing = numbers[2:]
                else:
                    variable.missing = numbers
            else:
                variable.missing = [self.decode(v).rstrip() for v in values]
            self.variables.append(variable)
            index += span
        if self.case_size not in (-1, len(slots)):
            self.warnings.append(f"header case size {self.case_size} != {len(slots)} slots: the slots are used")
        self.case_size = len(slots)
        self._merge_very_long_strings(extensions)

    def _merge_very_long_strings(self, extensions: dict) -> None:
        """Subtype 14: a string over 255 bytes is stored in ceil(width / 252) segments (variables of width 255 + the last)."""
        widths: dict[str, int] = {}
        for data in extensions.get(14, []):
            for entry in self.decode(data).split("\t"):
                key, _, value = entry.strip("\x00").partition("=")
                if key and value.strip("\x00 ").isdigit():
                    widths[key.strip().upper()] = int(value.strip("\x00 "))
        if not widths:
            return
        merged: list[Variable] = []
        index = 0
        while index < len(self.variables):
            variable = self.variables[index]
            width = widths.get(variable.short_name.upper())
            if width and width > 255:
                count = (width + 251) // 252
                parts = self.variables[index:index + count]
                if len(parts) == count:
                    variable.width = width
                    variable.segments = [(p.slot, p.width) for p in parts]
                    variable.slots = sum(p.slots for p in parts)
                    variable.print_format = variable.write_format = f"A{width}"
                    merged.append(variable)
                    index += count
                    continue
                self.warnings.append(f"very long string {variable.short_name} has missing segments")
            merged.append(variable)
            index += 1
        self.variables = merged

    def _apply_value_labels(self, label_sets: list, slots: list[dict]) -> None:
        by_slot = {v.slot: v for v in self.variables}
        for labels, indexes in label_sets:
            for slot_number in indexes:
                variable = by_slot.get(slot_number - 1)
                if variable is None:
                    continue
                for raw_value, raw_label in labels:
                    key = self._number(raw_value) if variable.is_numeric else self.decode(raw_value).rstrip()
                    variable.value_labels[key] = self.decode(raw_label)

    def _apply_extensions(self, extensions: dict) -> None:
        # 11: measurement level, display width, alignment (2 or 3 integers per variable)
        for data in extensions.get(11, [])[:1]:
            numbers = struct.unpack(self.endian + f"{len(data) // 4}i", data[:len(data) // 4 * 4])
            per = 3 if len(numbers) == 3 * len(self.variables) else 2 if len(numbers) == 2 * len(self.variables) else 0
            if not per:
                segments = sum(len(v.segments) for v in self.variables)
                per = 3 if len(numbers) == 3 * segments else 2 if len(numbers) == 2 * segments else 0
                if per:                                       # one entry per segment: keep the first of each
                    starts, position = [], 0
                    for variable in self.variables:
                        starts.append(position)
                        position += len(variable.segments)
                    numbers = [n for s in starts for n in numbers[s * per:(s + 1) * per]]
            for position, variable in enumerate(self.variables if per else []):
                chunk = numbers[position * per:(position + 1) * per]
                variable.measure = MEASURES.get(chunk[0])
                if per == 3:
                    variable.display_width = chunk[1]
                variable.alignment = ALIGNMENTS.get(chunk[-1])
        # 13: long variable names "SHORT=Long name\tSHORT2=..."
        names: dict[str, str] = {}
        for data in extensions.get(13, []):
            for entry in self.decode(data).split("\t"):
                key, _, value = entry.partition("=")
                if key and value:
                    names[key.strip().upper()] = value.strip("\x00")
        for variable in self.variables:
            variable.name = names.get(variable.short_name.upper(), variable.name)
        by_name = {v.name.upper(): v for v in self.variables}
        # 16: 64-bit case count
        for data in extensions.get(16, [])[:1]:
            if len(data) >= 16 and self.case_count is None:
                count = struct.unpack(self.endian + "q", data[8:16])[0]
                self.case_count = count if count >= 0 else None
        # 21: value labels of long strings; 22: missing values of long strings
        for data in extensions.get(21, []):
            self._long_string_labels(data, by_name)
        for data in extensions.get(22, []):
            self._long_string_missing(data, by_name)

    def _long_string_labels(self, data: bytes, by_name: dict) -> None:
        position = 0

        def take(size: int) -> bytes:
            nonlocal position
            if size < 0 or position + size > len(data):
                raise SpssFormatError("truncated long-string value labels")
            chunk = data[position:position + size]
            position += size
            return chunk

        def int32() -> int:
            return struct.unpack(self.endian + "i", take(4))[0]

        try:
            while position < len(data):
                name = self.decode(take(int32())).strip()
                int32()                                        # width
                variable = by_name.get(name.upper())
                for _ in range(self._count(int32())):
                    value = self.decode(take(int32())).rstrip()
                    label = self.decode(take(int32()))
                    if variable is not None:
                        variable.value_labels[value] = label
        except (SpssFormatError, struct.error):
            self.warnings.append("long-string value labels partly unreadable")

    def _long_string_missing(self, data: bytes, by_name: dict) -> None:
        position = 0
        try:
            while position < len(data):
                length = struct.unpack(self.endian + "i", data[position:position + 4])[0]
                name = self.decode(data[position + 4:position + 4 + length]).strip()
                position += 4 + length
                count = data[position]
                value_length = struct.unpack(self.endian + "i", data[position + 1:position + 5])[0]
                position += 5
                values = []
                for _ in range(count):
                    values.append(self.decode(data[position:position + value_length]).rstrip())
                    position += value_length
                variable = by_name.get(name.upper())
                if variable is not None:
                    variable.missing = values
        except (struct.error, IndexError):
            self.warnings.append("long-string missing values partly unreadable")

    # -- data -----------------------------------------------------------------------------------------------------

    def _slots(self, handle):
        """Raw 8-byte slots of the data, whatever the compression (bytes for each slot, None = system missing)."""
        if self.compression == 0:
            while True:
                chunk = handle.read(8 * 4096)
                for start in range(0, len(chunk) - 7, 8):
                    yield chunk[start:start + 8]
                if len(chunk) < 8 * 4096:
                    return
        stream = handle if self.compression == 1 else _ZlibStream(handle, self.endian, self.data_offset)
        spaces = b" " * 8
        while True:
            commands = stream.read(8)
            if len(commands) < 8:
                return
            for code in commands:
                if code == 0:
                    continue
                if code == 252:
                    return
                if code == 253:
                    raw = stream.read(8)
                    if len(raw) < 8:
                        return
                    yield raw
                elif code == 254:
                    yield spaces
                elif code == 255:
                    yield None
                else:
                    yield struct.pack(self.endian + "d", code - self.bias)

    def cases(self, limit: int | None = None):
        """Each case as a list of values in the order of self.variables (None = system missing)."""
        layout = []
        for variable in self.variables:
            layout.append((variable, [(slot, width) for slot, width in variable.segments]))
        with open(self.path, "rb") as handle:
            handle.seek(self.data_offset)
            slots = self._slots(handle)
            read = 0
            while limit is None or read < limit:
                case = []
                try:
                    for _ in range(self.case_size):
                        case.append(next(slots))
                except StopIteration:
                    return
                row = []
                for variable, segments in layout:
                    if variable.is_numeric:
                        raw = case[variable.slot]
                        number = None if raw is None else self._number(raw)
                        row.append(None if number is None or number == self.sysmis else number)
                    else:
                        parts = []
                        for index, (slot, width) in enumerate(segments):
                            raw = b"".join(case[slot + k] or b" " * 8 for k in range((width + 7) // 8))
                            parts.append(raw[:255] if index < len(segments) - 1 else raw[:width])
                        row.append(self.decode(b"".join(parts)[:variable.width]).rstrip())
                yield row
                read += 1


class _ZlibStream:
    """The bytecode stream of a .zsav: the zlib blocks listed by the trailer, inflated one at a time."""

    def __init__(self, handle, endian: str, data_offset: int):
        self.handle = handle
        self.buffer = b""
        handle.seek(data_offset)
        header = handle.read(24)
        if len(header) < 24:
            raise SpssFormatError("truncated zlib header")
        _, trailer_offset, trailer_length = struct.unpack(endian + "3q", header)
        handle.seek(trailer_offset)
        trailer = handle.read(max(0, min(trailer_length, MAX_RECORD_BYTES)))
        if len(trailer) < 24:
            raise SpssFormatError("truncated zlib trailer")
        _, _, _, count = struct.unpack(endian + "qqii", trailer[:24])
        self.blocks = []
        for index in range(count):
            entry = trailer[24 + index * 24:48 + index * 24]
            if len(entry) < 24:
                raise SpssFormatError("truncated zlib block table")
            _, compressed_offset, inflated, compressed = struct.unpack(endian + "qqii", entry)
            if inflated > MAX_ZBLOCK_BYTES or compressed < 0:
                raise SpssFormatError("implausible zlib block")
            self.blocks.append((compressed_offset, compressed, inflated))
        self.next_block = 0

    def read(self, size: int) -> bytes:
        while len(self.buffer) < size and self.next_block < len(self.blocks):
            offset, compressed, inflated = self.blocks[self.next_block]
            self.next_block += 1
            self.handle.seek(offset)
            inflater = zlib.decompressobj()
            data = inflater.decompress(self.handle.read(compressed), inflated + 1)
            if len(data) > inflated:
                raise SpssFormatError("a zlib block larger than declared")
            self.buffer += data
        chunk, self.buffer = self.buffer[:size], self.buffer[size:]
        return chunk
