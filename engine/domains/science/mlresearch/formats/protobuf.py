"""A minimal protobuf wire decoder (varint, 64-bit, length-delimited, 32-bit) for ONNX and TensorBoard."""

from __future__ import annotations

from typing import Any, Iterator

from engine.domains.science.mlresearch.formats.common import FormatError

# --------------------------------------------------------------------------- #
# Protobuf wire format
# --------------------------------------------------------------------------- #

def _varint(data: Any, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data):
            raise FormatError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 70:
            raise FormatError("invalid varint")


def fields(data: Any, start: int = 0, end: int | None = None) -> Iterator[tuple[int, int, Any]]:
    """(field number, wire type, value): varint int, fixed64 / fixed32 bytes, length-delimited (start, end)."""
    pos, end = start, len(data) if end is None else end
    while pos < end:
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 1:
            value, pos = bytes(data[pos:pos + 8]), pos + 8
        elif wire == 2:
            length, pos = _varint(data, pos)
            if pos + length > end:
                raise FormatError("truncated length-delimited field")
            value, pos = (pos, pos + length), pos + length
        elif wire == 5:
            value, pos = bytes(data[pos:pos + 4]), pos + 4
        else:
            raise FormatError(f"unsupported protobuf wire type {wire}")
        yield number, wire, value


def _text(data: Any, span: tuple[int, int]) -> str:
    return bytes(data[span[0]:span[1]]).decode("utf-8", errors="replace")


def _packed_ints(data: Any, span: tuple[int, int]) -> list[int]:
    values, pos = [], span[0]
    while pos < span[1]:
        value, pos = _varint(data, pos)
        values.append(value)
    return values


def _signed(value: int) -> int:
    return value - (1 << 64) if value >= 1 << 63 else value
