"""
A small ASN.1 BER / DER reader and DER writer (pure Python: no asn1crypto in the engine environment).

Reading (parse): every node keeps its position in the input buffer, so the exact bytes a signature covers (the
signed attributes, the TSTInfo, a certificate) are sliced from the file and never re-encoded. Definite and
indefinite lengths (BER, used by some .p7m writers) are accepted; constructed OCTET STRINGs are joined (octets()).
Defences against hostile input: lengths are checked against the buffer, nesting is limited (MAX_DEPTH) and the
number of children of one node is capped (MAX_CHILDREN).

Writing (encode, seq, set_of, oid, ...): DER, enough to build requests and the test fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from datetime import datetime, timedelta, timezone

MAX_DEPTH = 64
MAX_CHILDREN = 200_000

UNIVERSAL, APPLICATION, CONTEXT, PRIVATE = 0, 1, 2, 3
BOOLEAN, INTEGER, BIT_STRING, OCTET_STRING, NULL, OID = 1, 2, 3, 4, 5, 6
UTF8_STRING, SEQUENCE, SET = 12, 16, 17
PRINTABLE_STRING, T61_STRING, IA5_STRING, UTC_TIME, GENERALIZED_TIME = 19, 20, 22, 23, 24
VISIBLE_STRING, UNIVERSAL_STRING, BMP_STRING = 26, 28, 30


class Asn1Error(ValueError):
    """The bytes are not valid BER / DER where a structure was expected."""


@dataclass
class Node:
    buf: bytes = field(repr=False)
    cls: int
    constructed: bool
    tag: int
    start: int            # first byte of the header (identifier octets)
    content_start: int
    content_end: int
    end: int              # after the node (after the end-of-contents octets of an indefinite length)
    depth: int = 0
    _children: list["Node"] | None = field(default=None, repr=False)

    @property
    def raw(self) -> bytes:
        """The whole encoding of the node (header + content), as it is in the input."""
        return self.buf[self.start:self.end]

    @property
    def content(self) -> bytes:
        return self.buf[self.content_start:self.content_end]

    @property
    def indefinite(self) -> bool:
        return self.end != self.content_end

    def is_(self, cls: int, tag: int) -> bool:
        return self.cls == cls and self.tag == tag

    def is_context(self, tag: int) -> bool:
        return self.cls == CONTEXT and self.tag == tag

    @property
    def children(self) -> list["Node"]:
        if self._children is None:
            if not self.constructed:
                raise Asn1Error(f"primitive node (tag {self.tag}) has no children")
            self._children = _parse_children(self.buf, self.content_start, self.content_end, self.depth + 1,
                                             self.indefinite)
        return self._children

    def __getitem__(self, index: int) -> "Node":
        try:
            return self.children[index]
        except IndexError as exc:
            raise Asn1Error(f"missing element {index} in a structure of {len(self.children)}") from exc

    def __len__(self) -> int:
        return len(self.children)

    # -- values -------------------------------------------------------------------------------------------------
    def expect(self, cls: int, tag: int, what: str = "") -> "Node":
        if not self.is_(cls, tag):
            raise Asn1Error(f"{what or 'element'}: expected tag {cls}/{tag}, found {self.cls}/{self.tag}")
        return self

    def octets(self) -> bytes:
        """An OCTET STRING (or any string type) value: a constructed (BER) string is the join of its pieces."""
        if not self.constructed:
            return self.content
        return b"".join(child.octets() for child in self.children)

    def integer(self) -> int:
        if self.constructed or not self.content:
            raise Asn1Error("bad INTEGER")
        return int.from_bytes(self.content, "big", signed=True)

    def boolean(self) -> bool:
        return bool(self.content and self.content[0])

    def oid(self) -> str:
        if not self.is_(UNIVERSAL, OID):
            raise Asn1Error(f"expected an OBJECT IDENTIFIER, found tag {self.cls}/{self.tag}")
        return decode_oid(self.content)

    def bits(self) -> bytes:
        """A BIT STRING's bytes (the unused-bits octet dropped)."""
        data = self.octets()
        return data[1:] if data else b""

    def text(self) -> str:
        data = self.octets()
        if self.tag == BMP_STRING:
            return data.decode("utf-16-be", errors="replace")
        if self.tag == UNIVERSAL_STRING:
            return data.decode("utf-32-be", errors="replace")
        if self.tag in (UTF8_STRING,):
            return data.decode("utf-8", errors="replace")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1")

    def time(self) -> datetime:
        return decode_time(self.tag, self.octets())


def _read_header(buf: bytes, pos: int, limit: int) -> tuple[int, bool, int, int, int | None]:
    """(class, constructed, tag, content start, length or None for indefinite)."""
    if pos >= limit:
        raise Asn1Error("unexpected end of data")
    first = buf[pos]
    pos += 1
    cls, constructed, tag = first >> 6, bool(first & 0x20), first & 0x1F
    if tag == 0x1F:
        tag = 0
        for _ in range(8):
            if pos >= limit:
                raise Asn1Error("truncated tag")
            byte = buf[pos]
            pos += 1
            tag = (tag << 7) | (byte & 0x7F)
            if not byte & 0x80:
                break
        else:
            raise Asn1Error("tag number too long")
    if pos >= limit:
        raise Asn1Error("truncated length")
    length_byte = buf[pos]
    pos += 1
    if length_byte == 0x80:
        if not constructed:
            raise Asn1Error("indefinite length on a primitive element")
        return cls, constructed, tag, pos, None
    if length_byte & 0x80:
        count = length_byte & 0x7F
        if count > 8 or pos + count > limit:
            raise Asn1Error("bad length")
        length = int.from_bytes(buf[pos:pos + count], "big")
        pos += count
    else:
        length = length_byte
    if pos + length > limit:
        raise Asn1Error("length beyond the end of the data")
    return cls, constructed, tag, pos, length


def _parse_one(buf: bytes, pos: int, limit: int, depth: int) -> Node:
    if depth > MAX_DEPTH:
        raise Asn1Error("structure nested too deeply")
    start = pos
    cls, constructed, tag, content_start, length = _read_header(buf, pos, limit)
    if length is not None:
        end = content_start + length
        return Node(buf, cls, constructed, tag, start, content_start, end, end, depth)
    # indefinite length: the children up to the end-of-contents octets 00 00
    children = []
    pos = content_start
    while True:
        if pos + 2 > limit:
            raise Asn1Error("indefinite length without end-of-contents")
        if buf[pos] == 0 and buf[pos + 1] == 0:
            content_end = pos
            end = pos + 2
            break
        child = _parse_one(buf, pos, limit, depth + 1)
        children.append(child)
        if len(children) > MAX_CHILDREN:
            raise Asn1Error("too many elements")
        pos = child.end
    return Node(buf, cls, constructed, tag, start, content_start, content_end, end, depth, children)


def _parse_children(buf: bytes, pos: int, end: int, depth: int, indefinite: bool) -> list[Node]:
    children = []
    while pos < end:
        child = _parse_one(buf, pos, end, depth)
        children.append(child)
        if len(children) > MAX_CHILDREN:
            raise Asn1Error("too many elements")
        pos = child.end
    return children


def parse(data: bytes, strict: bool = False) -> Node:
    """The first node of data (strict: nothing may follow it)."""
    data = bytes(data)
    node = _parse_one(data, 0, len(data), 0)
    if strict and node.end != len(data):
        raise Asn1Error("data after the end of the structure")
    return node


def decode_oid(data: bytes) -> str:
    if not data:
        raise Asn1Error("empty OBJECT IDENTIFIER")
    numbers, value = [], 0
    for byte in data:
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            numbers.append(value)
            value = 0
    if data[-1] & 0x80:
        raise Asn1Error("truncated OBJECT IDENTIFIER")
    first = numbers[0]
    head = [0, first] if first < 40 else [1, first - 40] if first < 80 else [2, first - 80]
    return ".".join(str(n) for n in head + numbers[1:])


_TIME_ZONE = re.compile(r"(Z|[+-]\d{4})$")


def decode_time(tag: int, data: bytes) -> datetime:
    """A UTCTime / GeneralizedTime as an aware UTC datetime.

    UTCTime years follow RFC 5280 (YY >= 50: 19YY, else 20YY); a "+hhmm" / "-hhmm" offset (allowed by BER) is applied;
    a GeneralizedTime without a zone (local time of an unknown place) is read as UTC.
    """
    text = data.decode("ascii", errors="replace").strip()
    try:
        zone = _TIME_ZONE.search(text)
        body = text[:zone.start()] if zone else text
        offset = timedelta(0)
        if zone and zone.group(1) != "Z":
            sign = -1 if zone.group(1)[0] == "-" else 1
            offset = sign * timedelta(hours=int(zone.group(1)[1:3]), minutes=int(zone.group(1)[3:5]))
        if tag == UTC_TIME:
            if not body.isdigit() or len(body) not in (10, 12):
                raise ValueError("bad UTCTime length")
            year = int(body[:2])
            moment = datetime.strptime(("19" if year >= 50 else "20") + body,
                                       "%Y%m%d%H%M%S" if len(body) == 12 else "%Y%m%d%H%M")
        elif tag == GENERALIZED_TIME:
            fraction = ""
            if "." in body or "," in body:
                body, fraction = body.replace(",", ".").split(".", 1)
            if not body.isdigit() or len(body) not in (10, 12, 14) or (fraction and not fraction.isdigit()):
                raise ValueError("bad GeneralizedTime")
            moment = datetime.strptime(body, {10: "%Y%m%d%H", 12: "%Y%m%d%H%M", 14: "%Y%m%d%H%M%S"}[len(body)])
            if fraction:
                moment = moment.replace(microsecond=int((fraction + "000000")[:6]))
        else:
            raise Asn1Error(f"not a time (tag {tag})")
    except ValueError as exc:
        if isinstance(exc, Asn1Error):
            raise
        raise Asn1Error(f"bad time value {text!r}") from exc
    return (moment - offset).replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# DER writing
# ---------------------------------------------------------------------------

def _length(size: int) -> bytes:
    if size < 0x80:
        return bytes([size])
    body = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def encode(identifier: int, content: bytes) -> bytes:
    """One TLV with a single-byte identifier (class | constructed | tag < 31)."""
    return bytes([identifier]) + _length(len(content)) + content


def seq(*items: bytes) -> bytes:
    return encode(0x30, b"".join(items))


def set_of(*items: bytes) -> bytes:
    return encode(0x31, b"".join(sorted(items)))      # DER: the elements of a SET OF in byte order


def explicit(number: int, inner: bytes) -> bytes:
    return encode(0xA0 | number, inner)


def implicit(number: int, inner: bytes, constructed: bool = True) -> bytes:
    """The element inner re-tagged [number] IMPLICIT (inner must be a single TLV)."""
    node = parse(inner, strict=True)
    return encode((0xA0 if constructed else 0x80) | number, node.content)


def integer(value: int) -> bytes:
    size = max(1, (value.bit_length() + 8) // 8)
    return encode(0x02, value.to_bytes(size, "big", signed=True))


def octet_string(data: bytes) -> bytes:
    return encode(0x04, data)


def null() -> bytes:
    return b"\x05\x00"


def boolean(value: bool) -> bytes:
    return encode(0x01, b"\xff" if value else b"\x00")


def oid(dotted: str) -> bytes:
    parts = [int(p) for p in dotted.split(".")]
    numbers = [parts[0] * 40 + parts[1]] + parts[2:]
    body = bytearray()
    for number in numbers:
        chunk = [number & 0x7F]
        number >>= 7
        while number:
            chunk.append(0x80 | (number & 0x7F))
            number >>= 7
        body += bytes(reversed(chunk))
    return encode(0x06, bytes(body))


def utf8(text: str) -> bytes:
    return encode(0x0C, text.encode("utf-8"))


def ia5(text: str) -> bytes:
    return encode(0x16, text.encode("ascii"))


def generalized_time(moment: datetime) -> bytes:
    moment = moment.astimezone(timezone.utc)
    text = moment.strftime("%Y%m%d%H%M%S") + (f".{moment.microsecond:06d}".rstrip("0") if moment.microsecond else "")
    return encode(0x18, (text + "Z").encode("ascii"))


def utc_time(moment: datetime) -> bytes:
    return encode(0x17, moment.astimezone(timezone.utc).strftime("%y%m%d%H%M%SZ").encode("ascii"))


def algorithm(dotted: str, parameters: bytes | None = b"\x05\x00") -> bytes:
    return seq(oid(dotted), parameters) if parameters is not None else seq(oid(dotted))
