"""
Bounded binary reads shared by the audio parsers: every read checks the length, so a damaged or hostile file raises
AudioError instead of reading past the end, and text fields are decoded without ever failing.
"""

from __future__ import annotations

import struct

from engine.formats.audio import AudioError


class Reader:
    """A cursor over bytes; every read is bounds-checked."""

    def __init__(self, data: bytes, position: int = 0):
        self.data = data
        self.position = position

    def remaining(self) -> int:
        return len(self.data) - self.position

    def take(self, count: int) -> bytes:
        if count < 0 or self.position + count > len(self.data):
            raise AudioError(f"truncated data: {count} bytes wanted at {self.position}, {self.remaining()} left")
        chunk = self.data[self.position:self.position + count]
        self.position += count
        return chunk

    def skip(self, count: int) -> None:
        self.take(count)

    def unpack(self, fmt: str):
        values = struct.unpack(fmt, self.take(struct.calcsize(fmt)))
        return values[0] if len(values) == 1 else values

    def u8(self) -> int:
        return self.unpack("<B")

    def u16le(self) -> int:
        return self.unpack("<H")

    def u32le(self) -> int:
        return self.unpack("<I")

    def u16be(self) -> int:
        return self.unpack(">H")

    def u32be(self) -> int:
        return self.unpack(">I")


def fixed_text(raw: bytes, encoding: str = "latin-1") -> str:
    """A fixed-size text field: up to the first NUL, trailing spaces removed, control characters dropped."""
    text = raw.split(b"\0", 1)[0].decode(encoding, "replace")
    return "".join(ch for ch in text if ch >= " " or ch == "\t").rstrip()


def u16at(data: bytes, offset: int, big: bool = False) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise AudioError(f"truncated data at {offset}")
    return struct.unpack_from(">H" if big else "<H", data, offset)[0]


def u32at(data: bytes, offset: int, big: bool = False) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise AudioError(f"truncated data at {offset}")
    return struct.unpack_from(">I" if big else "<I", data, offset)[0]


def extended80(raw: bytes) -> float:
    """An IEEE 754 80-bit extended float (the AIFF sample rate)."""
    if len(raw) != 10:
        raise AudioError("bad 80-bit float")
    exponent = struct.unpack(">H", raw[:2])[0]
    mantissa = struct.unpack(">Q", raw[2:])[0]
    sign = -1.0 if exponent & 0x8000 else 1.0
    exponent &= 0x7FFF
    if exponent == 0 and mantissa == 0:
        return 0.0
    if exponent == 0x7FFF:
        raise AudioError("infinite sample rate")
    return sign * mantissa * 2.0 ** (exponent - 16383 - 63)


def to_extended80(value: float) -> bytes:
    """The 80-bit extended float of a (positive) sample rate, for the AIFF writer."""
    if value <= 0:
        return b"\0" * 10
    import math

    mantissa, exponent = math.frexp(value)               # value = mantissa * 2**exponent, 0.5 <= mantissa < 1
    return struct.pack(">HQ", exponent - 1 + 16383, int(mantissa * (1 << 64)) & 0xFFFFFFFFFFFFFFFF)


class FileBytes:
    """
    A file seen as bytes without loading it: len() and slices read from the file (so a parser walking chunk headers
    of a multi-gigabyte WAV reads only those headers). A slice is capped at max_slice bytes.
    """

    def __init__(self, handle, size: int, max_slice: int = 64 * 1024 * 1024):
        self.handle = handle
        self.size = size
        self.max_slice = max_slice

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, key):
        if not isinstance(key, slice) or key.step not in (None, 1):
            raise TypeError("FileBytes supports plain slices only")
        start, stop, _ = key.indices(self.size)
        if stop <= start:
            return b""
        if stop - start > self.max_slice:
            raise AudioError(f"a {stop - start}-byte field is over the limit")
        self.handle.seek(start)
        return self.handle.read(stop - start)
