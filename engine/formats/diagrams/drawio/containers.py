"""The containers of a draw.io diagram: compressed pages, SVG and PNG exports carrying the mxfile."""

from __future__ import annotations

import base64
import re
import struct
import urllib.parse
import zlib
from xml.etree import ElementTree

from engine.formats.diagrams.model import MAX_SOURCE_BYTES, DiagramError


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_CHUNKS = 10000


# ---------------------------------------------------------------------------
# Containers: compressed pages, SVG, PNG
# ---------------------------------------------------------------------------

def _inflate(data: bytes) -> bytes:
    inflater = zlib.decompressobj(-15)
    out = inflater.decompress(data, MAX_SOURCE_BYTES + 1)
    if len(out) > MAX_SOURCE_BYTES or inflater.unconsumed_tail:
        raise DiagramError(f"compressed draw.io page larger than {MAX_SOURCE_BYTES:,} bytes")
    return out


def decompress_page(text: str) -> str:
    """The XML of a compressed <diagram> page (base64 -> raw deflate -> URL-encoded)."""
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", text), validate=False)
        inflated = _inflate(raw).decode("utf-8", errors="replace")
    except (ValueError, zlib.error) as exc:
        raise DiagramError(f"draw.io page not readable (compressed data damaged: {exc})") from exc
    return urllib.parse.unquote(inflated) if inflated.lstrip().startswith("%3C") or "%3C" in inflated[:64] else inflated


def compress_page(xml: str) -> str:
    """The compressed form of a page (the inverse of decompress_page), as draw.io writes it."""
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = compressor.compress(urllib.parse.quote(xml, safe="~()*!.'").encode("ascii")) + compressor.flush()
    return base64.b64encode(data).decode("ascii")


def png_mxfile(data: bytes) -> str | None:
    """The mxfile XML embedded in a draw.io PNG export, None when there is none."""
    if not data.startswith(PNG_SIGNATURE):
        return None
    pos, chunks = len(PNG_SIGNATURE), 0
    while pos + 8 <= len(data) and chunks < MAX_PNG_CHUNKS:
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        chunks += 1
        if kind == b"IEND":
            break
        if kind not in (b"tEXt", b"zTXt", b"iTXt"):
            continue
        keyword, _, rest = body.partition(b"\x00")
        if keyword not in (b"mxfile", b"mxGraphModel"):
            continue
        try:
            if kind == b"tEXt":
                text = rest.decode("latin-1")
            elif kind == b"zTXt":
                text = zlib.decompressobj().decompress(rest[1:], MAX_SOURCE_BYTES).decode("latin-1")
            else:
                compressed, _method = rest[0], rest[1]
                _language, _, rest = rest[2:].partition(b"\x00")
                _translated, _, rest = rest.partition(b"\x00")
                text = (zlib.decompressobj().decompress(rest, MAX_SOURCE_BYTES) if compressed else rest).decode("utf-8")
        except (zlib.error, IndexError, UnicodeDecodeError) as exc:
            raise DiagramError(f"draw.io data in the PNG not readable: {exc}") from exc
        return urllib.parse.unquote(text) if text.lstrip().startswith("%3C") else text
    return None


def svg_mxfile(data: bytes) -> str | None:
    """The mxfile XML of a draw.io SVG export (the root's content attribute), None when there is none."""
    root = _xml(data)
    if not root.tag.endswith("svg"):
        return None
    content = root.get("content") or ""
    if "<mxfile" in content or "<mxGraphModel" in content:
        return content
    if content.strip() and not content.lstrip().startswith("<"):
        try:                                       # some exports store the whole file compressed
            inflated = decompress_page(content)
        except DiagramError:
            return None
        return inflated if "<mxfile" in inflated or "<mxGraphModel" in inflated else None
    return None


def _xml(data: bytes | str):
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise DiagramError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise DiagramError(f"malformed XML: {exc}") from exc


def is_embedded(data: bytes) -> bool:
    """A PNG or SVG that carries a draw.io diagram."""
    try:
        if data.startswith(PNG_SIGNATURE):
            return png_mxfile(data) is not None
        if b"<svg" in data[:4096]:
            return svg_mxfile(data) is not None
    except DiagramError:
        return False
    return False


def looks_like_drawio(text: str) -> bool:
    head = text[:2048].lstrip()
    return head.startswith("<mxfile") or head.startswith("<mxGraphModel") or (
        head.startswith("<?xml") and ("<mxfile" in head or "<mxGraphModel" in head))
