"""
The machine-readable "AI-generated" mark written into a file's own metadata, byte by byte (engine/storage/ai_mark.py
decides when; EU AI Act art. 50(2)). Every function takes the file's bytes and gives them back marked, or unchanged
when the mark is already there (idempotent). Only metadata is added: the pixels and the audio frames stay the same
bytes, nothing is decoded or re-encoded, and no package is needed.

  png(data)    an iTXt "XML:com.adobe.xmp" chunk (XMP, IPTC DigitalSourceType trainedAlgorithmicMedia) and an iTXt
               "Comment" ("Generated with AI (CarlEgid)"), right after IHDR
  jpeg(data)   the XMP in an APP1 segment, after the JFIF / Exif segments
  webp(data)   the XMP in a RIFF "XMP " chunk, with the VP8X flag (a simple VP8 / VP8L file gets its VP8X chunk;
               an animated WEBP keeps its frames as they are)
  wav(data)    an "id3 " RIFF chunk with the ID3 tag below
  mp3(data)    an ID3v2 TXXX:DigitalSourceType frame and a COMM comment (a tag already there keeps its frames)

An XMP packet already there keeps its properties: the mark is one more rdf:Description inside it. A layout this
module does not understand raises NotSupported (the caller logs it and moves on: the file stays as it was).
"""

from __future__ import annotations

import struct
import zlib

DIGITAL_SOURCE_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
TEXT = "Generated with AI (CarlEgid)"
MARKER = b"trainedAlgorithmicMedia"          # in every mark this module writes: its presence = already marked


class NotSupported(ValueError):
    """A file layout the byte-level marking does not handle (left unchanged)."""


# ----- XMP -----------------------------------------------------------------------------------------------------------

_NAMESPACES = ('xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
               'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"')
_DESCRIPTION = (f'<rdf:Description rdf:about="" {_NAMESPACES} '
                f'Iptc4xmpExt:DigitalSourceType="{DIGITAL_SOURCE_TYPE}" xmp:CreatorTool="CarlEgid">'
                f'<dc:description><rdf:Alt><rdf:li xml:lang="x-default">{TEXT}</rdf:li></rdf:Alt></dc:description>'
                '</rdf:Description>')
# merged into somebody else's packet: only the source type (a second dc:description would contradict theirs)
_MERGED = ('<rdf:Description rdf:about="" xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" '
           f'Iptc4xmpExt:DigitalSourceType="{DIGITAL_SOURCE_TYPE}"/>')


def xmp_packet() -> bytes:
    """A complete XMP packet with the mark."""
    return ('<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            f'{_DESCRIPTION}</rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode("utf-8")


def merged_xmp(existing: bytes | None) -> bytes:
    """The packet with the mark: `existing` (already marked: as it is) plus one rdf:Description, else a new one."""
    if not existing:
        return xmp_packet()
    if MARKER in existing:
        return existing
    end = existing.rfind(b"</rdf:RDF>")
    if end < 0:
        raise NotSupported("an XMP packet without rdf:RDF")
    return existing[:end] + _MERGED.encode("utf-8") + existing[end:]


# ----- PNG -----------------------------------------------------------------------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
XMP_KEYWORD = b"XML:com.adobe.xmp"


def _png_chunks(data: bytes) -> list[tuple[bytes, bytes, bytes]]:
    """[(type, payload, the whole chunk's bytes)] of a PNG (NotSupported when truncated)."""
    chunks, position = [], len(PNG_SIGNATURE)
    while position < len(data):
        if position + 12 > len(data):
            raise NotSupported("a truncated PNG chunk")
        length = struct.unpack(">I", data[position:position + 4])[0]
        end = position + 12 + length
        if end > len(data):
            raise NotSupported("a truncated PNG chunk")
        kind = data[position + 4:position + 8]
        chunks.append((kind, data[position + 8:position + 8 + length], data[position:end]))
        position = end
        if kind == b"IEND":
            break
    return chunks


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def _itxt(keyword: bytes, text: bytes) -> bytes:
    """An uncompressed iTXt chunk: keyword, flag 0, method 0, no language, no translated keyword, UTF-8 text."""
    return _png_chunk(b"iTXt", keyword + b"\0\0\0\0\0" + text)


def _itxt_text(payload: bytes, keyword: bytes) -> bytes | None:
    """The text of an uncompressed iTXt chunk with this keyword, else None."""
    if not payload.startswith(keyword + b"\0") or payload[len(keyword) + 1:len(keyword) + 2] != b"\0":
        return None
    rest = payload[len(keyword) + 3:]                       # after keyword\0, the flag and the method
    parts = rest.split(b"\0", 2)                            # language\0 translated keyword\0 text
    return parts[2] if len(parts) == 3 else None


def png(data: bytes) -> bytes:
    if not data.startswith(PNG_SIGNATURE):
        raise NotSupported("not a PNG")
    chunks = _png_chunks(data)
    if not chunks or chunks[0][0] != b"IHDR":
        raise NotSupported("a PNG without IHDR first")
    existing = None
    for kind, payload, _ in chunks:
        if kind == b"iTXt" and (text := _itxt_text(payload, XMP_KEYWORD)) is not None:
            if MARKER in text:
                return data
            existing = text
    kept = [whole for kind, payload, whole in chunks[1:]
            if not (kind == b"iTXt" and existing is not None and _itxt_text(payload, XMP_KEYWORD) == existing)]
    added = _itxt(XMP_KEYWORD, merged_xmp(existing)) + _itxt(b"Comment", TEXT.encode("utf-8"))
    tail = data[len(PNG_SIGNATURE) + sum(len(whole) for _, _, whole in chunks):]      # bytes after IEND, if any
    return PNG_SIGNATURE + chunks[0][2] + added + b"".join(kept) + tail


# ----- JPEG ----------------------------------------------------------------------------------------------------------

JPEG_XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\0"
_MAX_SEGMENT = 65533                                      # the payload of one segment (its length field counts itself)


def _jpeg_segment(payload: bytes) -> bytes:
    if len(payload) > _MAX_SEGMENT:
        raise NotSupported("an XMP packet too large for one JPEG segment")
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def jpeg(data: bytes) -> bytes:
    if not data.startswith(b"\xff\xd8"):
        raise NotSupported("not a JPEG")
    position, insert_at, found = 2, 2, None
    while position + 4 <= len(data) and data[position] == 0xFF:
        marker = data[position + 1]
        if not (0xE0 <= marker <= 0xEF or marker == 0xFE):      # the first non-APPn / COM segment: the image starts
            break
        end = position + 2 + struct.unpack(">H", data[position + 2:position + 4])[0]
        if end > len(data):
            raise NotSupported("a truncated JPEG segment")
        payload = data[position + 4:end]
        if marker == 0xE1 and payload.startswith(JPEG_XMP_HEADER):
            found = (position, end, payload[len(JPEG_XMP_HEADER):])
        elif marker == 0xE0 or (marker == 0xE1 and payload.startswith(b"Exif\0")):
            insert_at = end                                     # JFIF and Exif stay first
        position = end
    if found is not None:
        start, end, packet = found
        if MARKER in packet:
            return data
        return data[:start] + _jpeg_segment(JPEG_XMP_HEADER + merged_xmp(packet)) + data[end:]
    return data[:insert_at] + _jpeg_segment(JPEG_XMP_HEADER + xmp_packet()) + data[insert_at:]


# ----- RIFF (WEBP, WAV) ----------------------------------------------------------------------------------------------

def _riff_chunks(data: bytes, form: bytes) -> list[tuple[bytes, bytes]]:
    """[(fourcc, payload)] of a RIFF file of this form (NotSupported when it is not one or a chunk overruns it)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != form:
        raise NotSupported(f"not a RIFF {form.decode()} file")
    chunks, position = [], 12
    while position + 8 <= len(data):
        kind, size = data[position:position + 4], struct.unpack("<I", data[position + 4:position + 8])[0]
        if position + 8 + size > len(data):
            raise NotSupported("a RIFF chunk longer than the file")
        chunks.append((kind, data[position + 8:position + 8 + size]))
        position += 8 + size + (size & 1)
    return chunks


def _riff(form: bytes, chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = b"".join(kind + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")
                    for kind, payload in chunks)
    return b"RIFF" + struct.pack("<I", len(body) + 4) + form + body


_VP8X_XMP, _VP8X_ALPHA = 0x04, 0x10


def _vp8x_for(kind: bytes, payload: bytes) -> bytes:
    """The VP8X chunk's payload a simple (VP8 / VP8L) WEBP needs to carry metadata: its canvas size and flags."""
    flags = _VP8X_XMP
    if kind == b"VP8 ":
        if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
            raise NotSupported("a VP8 frame without its start code")
        width, height = (struct.unpack("<H", payload[6:8])[0] & 0x3FFF, struct.unpack("<H", payload[8:10])[0] & 0x3FFF)
    elif kind == b"VP8L":
        if len(payload) < 5 or payload[0] != 0x2F:
            raise NotSupported("a VP8L frame without its signature")
        bits = struct.unpack("<I", payload[1:5])[0]
        width, height = (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if (bits >> 28) & 1:
            flags |= _VP8X_ALPHA
    else:
        raise NotSupported(f"a WEBP starting with {kind!r}")
    return bytes([flags, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")


def webp(data: bytes) -> bytes:
    chunks = _riff_chunks(data, b"WEBP")
    if not chunks:
        raise NotSupported("an empty WEBP")
    xmp = [index for index, (kind, _) in enumerate(chunks) if kind == b"XMP "]
    if xmp and MARKER in chunks[xmp[0]][1]:
        return data
    if chunks[0][0] == b"VP8X":
        header = bytearray(chunks[0][1])
        header[0] |= _VP8X_XMP
        chunks[0] = (b"VP8X", bytes(header))
    else:
        chunks.insert(0, (b"VP8X", _vp8x_for(*chunks[0])))
        xmp = [index + 1 for index in xmp]
    if xmp:
        chunks[xmp[0]] = (b"XMP ", merged_xmp(chunks[xmp[0]][1]))
    else:
        chunks.append((b"XMP ", xmp_packet()))                 # after the image data, as the container spec says
    return _riff(b"WEBP", chunks)


# ----- ID3 (MP3, WAV) ------------------------------------------------------------------------------------------------

def _syncsafe(value: int) -> bytes:
    return bytes([(value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F])


def _unsyncsafe(raw: bytes) -> int:
    return (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]


def _id3_frames(version: int, comment_taken: bool = False) -> bytes:
    """TXXX:DigitalSourceType and COMM (ISO-8859-1 text: readable by ID3v2.3 and v2.4 alike). comment_taken: the tag
    has a comment already, so this one gets its own description (two comments may not share language and one)."""
    description = b"AI-generated" if comment_taken else b""
    bodies = ((b"TXXX", b"\x00DigitalSourceType\x00" + DIGITAL_SOURCE_TYPE.encode("ascii")),
              (b"COMM", b"\x00eng" + description + b"\x00" + TEXT.encode("ascii")))
    return b"".join(name + (_syncsafe(len(body)) if version == 4 else struct.pack(">I", len(body))) + b"\0\0" + body
                    for name, body in bodies)


def id3_tag() -> bytes:
    """A new ID3v2.4 tag with the mark."""
    frames = _id3_frames(4)
    return b"ID3\x04\x00\x00" + _syncsafe(len(frames)) + frames


def id3_merge(tag: bytes) -> bytes:
    """An ID3v2.3 / v2.4 tag (header + body) with the mark's frames after its own (its padding dropped)."""
    version, flags = tag[3], tag[5]
    if version not in (3, 4) or flags:
        raise NotSupported(f"an ID3v2.{version} tag with flags {flags:#x}")
    size = _unsyncsafe(tag[6:10])
    body, position, names = tag[10:10 + size], 0, set()
    while position + 10 <= len(body) and body[position] != 0:
        raw = body[position + 4:position + 8]
        names.add(body[position:position + 4])
        position += 10 + (_unsyncsafe(raw) if version == 4 else struct.unpack(">I", raw)[0])
    if position > len(body):
        raise NotSupported("an ID3 frame longer than its tag")
    frames = body[:position] + _id3_frames(version, b"COMM" in names)
    return b"ID3" + bytes([version, 0, 0]) + _syncsafe(len(frames)) + frames


def mp3(data: bytes) -> bytes:
    if data[:3] != b"ID3":
        return id3_tag() + data
    if len(data) < 10:
        raise NotSupported("a truncated ID3 tag")
    end = 10 + _unsyncsafe(data[6:10]) + (10 if data[5] & 0x10 else 0)      # a v2.4 footer counts too
    if MARKER in data[:end]:
        return data
    return id3_merge(data[:end]) + data[end:]


def wav(data: bytes) -> bytes:
    chunks = _riff_chunks(data, b"WAVE")
    if not any(kind == b"data" for kind, _ in chunks):
        raise NotSupported("a WAV without its data chunk")
    found = [index for index, (kind, _) in enumerate(chunks) if kind in (b"id3 ", b"ID3 ")]
    if found:
        kind, tag = chunks[found[0]]
        if MARKER in tag:
            return data
        if tag[:3] != b"ID3":
            raise NotSupported("an id3 chunk without an ID3 tag")
        chunks[found[0]] = (kind, id3_merge(tag))
    else:
        chunks.append((b"id3 ", id3_tag()))
    return _riff(b"WAVE", chunks)


BY_SUFFIX = {".png": png, ".jpg": jpeg, ".jpeg": jpeg, ".webp": webp, ".wav": wav, ".mp3": mp3}
