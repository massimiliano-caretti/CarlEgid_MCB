"""
The "AI-generated" mark written byte by byte into FLAC and MP4 files (the owner's choice of 2026-12-11: no new package;
engine/storage/ai_mark.py decides when, ai_mark_formats.py holds the picture / WAV / MP3 writers). Same contract as
there: the file's bytes in, the bytes marked out, unchanged when the mark is already there, the audio and video
frames copied as they are (never decoded or re-encoded), NotSupported for a layout this module does not handle.

  flac(data)   a VORBIS_COMMENT block (DIGITALSOURCETYPE=trainedAlgorithmicMedia, and COMMENT=Generated with AI
               (CarlEgid) when the file has no comment of its own): the comments already there are kept; a new
               block goes right after STREAMINFO; an ID3 tag in front of the stream stays where it is
  mp4(data)    the iTunes-style tags mutagen and ffprobe read (moov/udta/meta/ilst: "----:com.apple.iTunes:
               DigitalSourceType" and a "\xa9cmt" comment when the file has none of its own) and an XMP packet in a
               top-level uuid box (Adobe's BE7ACFCB-97A9-42E8-9C71-999491E3AFAC, at the end of the file); MP4, M4A,
               M4V and MOV alike

Every top-level box that moves keeps its bytes; the chunk offsets (stco / co64) of every track are moved with the
media data they point at, so a "faststart" file (moov before mdat) plays exactly as before. A fragmented file
(moof boxes) and an offset pointing anywhere but into an unchanged box raise NotSupported.
"""

from __future__ import annotations

import struct

from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE, MARKER, TEXT, NotSupported, merged_xmp

# ----- FLAC ----------------------------------------------------------------------------------------------------------

FLAC_SIGNATURE = b"fLaC"
_STREAMINFO, _VORBIS_COMMENT = 0, 4
_MAX_BLOCK = (1 << 24) - 1
_COMMENT_KEYS = {b"COMMENT", b"DESCRIPTION"}                # ffmpeg writes a "comment" as DESCRIPTION


def _id3_prefix(data: bytes) -> int:
    """The length of an ID3v2 tag some tools put in front of a FLAC stream (0 when there is none)."""
    if data[:3] != b"ID3" or len(data) < 10:
        return 0
    size = 0
    for byte in data[6:10]:
        size = (size << 7) | (byte & 0x7F)
    return 10 + size + (10 if data[5] & 0x10 else 0)              # a footer is 10 bytes more


def _flac_blocks(data: bytes, start: int) -> tuple[list[tuple[int, bytes]], int]:
    """The metadata blocks (type, payload) after the signature at `start`, and where the audio frames begin."""
    if data[start:start + 4] != FLAC_SIGNATURE:
        raise NotSupported("not a FLAC stream")
    blocks, offset = [], start + 4
    while True:
        if offset + 4 > len(data):
            raise NotSupported("a FLAC metadata block cut short")
        header = data[offset]
        length = int.from_bytes(data[offset + 1:offset + 4], "big")
        payload = data[offset + 4:offset + 4 + length]
        if len(payload) != length:
            raise NotSupported("a FLAC metadata block cut short")
        blocks.append((header & 0x7F, payload))
        offset += 4 + length
        if header & 0x80:                                        # the last metadata block
            return blocks, offset


def _vorbis_comments(payload: bytes) -> tuple[bytes, list[bytes]]:
    """A VORBIS_COMMENT block's vendor string and comments (little-endian lengths, unlike the block header)."""
    try:
        (vendor_length,) = struct.unpack_from("<I", payload, 0)
        vendor = payload[4:4 + vendor_length]
        offset = 4 + vendor_length
        (count,) = struct.unpack_from("<I", payload, offset)
        offset += 4
        comments = []
        for _ in range(count):
            (length,) = struct.unpack_from("<I", payload, offset)
            comments.append(payload[offset + 4:offset + 4 + length])
            offset += 4 + length
    except struct.error:
        raise NotSupported("a VORBIS_COMMENT block cut short") from None
    if len(vendor) != vendor_length or (comments and offset > len(payload)):
        raise NotSupported("a VORBIS_COMMENT block cut short")
    return vendor, comments


def _vorbis_payload(vendor: bytes, comments: list[bytes]) -> bytes:
    parts = [struct.pack("<I", len(vendor)), vendor, struct.pack("<I", len(comments))]
    for comment in comments:
        parts += [struct.pack("<I", len(comment)), comment]
    return b"".join(parts)


def flac(data: bytes) -> bytes:
    start = _id3_prefix(data)
    blocks, audio = _flac_blocks(data, start)
    if not blocks or blocks[0][0] != _STREAMINFO:
        raise NotSupported("a FLAC stream without STREAMINFO first")
    found = [index for index, (kind, _) in enumerate(blocks) if kind == _VORBIS_COMMENT]
    if found:
        vendor, comments = _vorbis_comments(blocks[found[0]][1])
        if any(MARKER in comment for comment in comments):
            return data
    else:
        vendor, comments = b"CarlEgid", []
    comments = comments + [f"DIGITALSOURCETYPE={DIGITAL_SOURCE_TYPE}".encode("utf-8")]
    if not any(comment.split(b"=", 1)[0].upper() in _COMMENT_KEYS for comment in comments):   # never beside theirs
        comments.append(f"COMMENT={TEXT}".encode("utf-8"))
    block = (_VORBIS_COMMENT, _vorbis_payload(vendor, comments))
    if found:
        blocks[found[0]] = block
    else:
        blocks.insert(1, block)
    out = [data[:start + 4]]
    for index, (kind, payload) in enumerate(blocks):
        if len(payload) > _MAX_BLOCK:
            raise NotSupported("a FLAC metadata block over 16 MiB")
        last = 0x80 if index == len(blocks) - 1 else 0
        out.append(bytes([last | kind]) + len(payload).to_bytes(3, "big") + payload)
    out.append(data[audio:])
    return b"".join(out)


# ----- MP4 (ISO base media / QuickTime) ------------------------------------------------------------------------------

XMP_UUID = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
_FIRST = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"uuid"}    # what may open the file
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"edts", b"dinf"}


def _boxes(data: bytes, start: int = 0, end: int | None = None) -> list[tuple[bytes, int, int, int]]:
    """The boxes in data[start:end]: (type, start, header length, end). A size 0 box runs to `end`."""
    end = len(data) if end is None else end
    found, offset = [], start
    while offset < end:
        if offset + 8 > end:
            raise NotSupported("an MP4 box header cut short")
        size, kind = struct.unpack_from(">I4s", data, offset)
        header = 8
        if size == 1:
            if offset + 16 > end:
                raise NotSupported("an MP4 box header cut short")
            (size,) = struct.unpack_from(">Q", data, offset + 8)
            header = 16
        elif size == 0:
            size = end - offset
        if size < header or offset + size > end:
            raise NotSupported(f"an MP4 box {kind!r} with a wrong size")
        found.append((kind, offset, header, offset + size))
        offset += size
    return found


def _box(kind: bytes, payload: bytes) -> bytes:
    if len(payload) + 8 > 0xFFFFFFFF:
        raise NotSupported("an MP4 box over 4 GiB to rewrite")
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


def _utf8(value: str) -> bytes:
    return _box(b"data", struct.pack(">II", 1, 0) + value.encode("utf-8"))    # type 1 = UTF-8, locale 0


def _items(comment: bool = True) -> list[bytes]:
    """The ilst items of the mark: the freeform DigitalSourceType (as mutagen writes it) and the comment (none when
    the file's QuickTime user data already has its own: players would show ours over theirs)."""
    freeform = _box(b"----", _box(b"mean", b"\0\0\0\0com.apple.iTunes") + _box(b"name", b"\0\0\0\0DigitalSourceType")
                    + _utf8(DIGITAL_SOURCE_TYPE))
    return [freeform, _box(b"\xa9cmt", _utf8(TEXT))] if comment else [freeform]


def _new_meta(comment: bool = True) -> bytes:
    handler = _box(b"hdlr", b"\0\0\0\0" + b"\0\0\0\0" + b"mdir" + b"appl" + b"\0" * 8 + b"\0")
    return _box(b"meta", b"\0\0\0\0" + handler + _box(b"ilst", b"".join(_items(comment))))


def _marked_ilst(data: bytes, start: int, end: int, comment: bool) -> bytes:
    """An ilst payload (data[start:end]) with the mark items; a comment item already there is left as it is."""
    boxes = _boxes(data, start, end)
    comment = comment and not any(kind == b"\xa9cmt" for kind, *_ in boxes)
    return b"".join(data[box_start:box_end] for _, box_start, _, box_end in boxes) + b"".join(_items(comment))


def _marked_meta(data: bytes, start: int, end: int, comment: bool) -> bytes:
    """A udta/meta payload with the mark: ISO style (version and flags first) or QuickTime style (boxes at once)."""
    if data[start + 4:start + 8] == b"hdlr":
        prefix, children = b"", start
    elif data[start + 8:start + 12] == b"hdlr":
        prefix, children = data[start:start + 4], start + 4
    else:
        raise NotSupported("a meta box without its handler first")
    boxes = _boxes(data, children, end)
    kind, box_start, header, _ = boxes[0]
    if data[box_start + header + 8:box_start + header + 12] != b"mdir":
        raise NotSupported("a meta box that does not hold iTunes-style tags")
    out, done = [], False
    for kind, box_start, header, box_end in boxes:
        if kind == b"ilst" and not done:
            out.append(_box(b"ilst", _marked_ilst(data, box_start + header, box_end, comment)))
            done = True
        else:
            out.append(data[box_start:box_end])
    if not done:
        out.append(_box(b"ilst", b"".join(_items(comment))))
    return prefix + b"".join(out)


def _marked_udta(data: bytes, start: int, end: int) -> bytes:
    out, done = [], False
    boxes = _boxes(data, start, end)
    comment = not any(kind == b"\xa9cmt" for kind, *_ in boxes)          # QuickTime's own comment atom
    for kind, box_start, header, box_end in boxes:
        if kind == b"meta" and not done:
            out.append(_box(b"meta", _marked_meta(data, box_start + header, box_end, comment)))
            done = True
        else:
            out.append(data[box_start:box_end])
    return b"".join(out) + (b"" if done else _new_meta(comment))


def _marked_moov(data: bytes, start: int, end: int) -> bytes:
    out, done = [], False
    for kind, box_start, header, box_end in _boxes(data, start, end):
        if kind == b"udta" and not done:
            out.append(_box(b"udta", _marked_udta(data, box_start + header, box_end)))
            done = True
        else:
            out.append(data[box_start:box_end])
    if not done:
        out.append(_box(b"udta", _new_meta()))
    return b"".join(out)


def _chunk_tables(moov: bytes) -> list[tuple[bytes, int, int]]:
    """Every stco / co64 in a moov box's bytes: (type, where its entries start, how many)."""
    tables = []

    def walk(start: int, end: int) -> None:
        for kind, box_start, header, box_end in _boxes(moov, start, end):
            if kind in _CONTAINERS:
                walk(box_start + header, box_end)
            elif kind in (b"stco", b"co64"):
                (count,) = struct.unpack_from(">I", moov, box_start + header + 4)
                width = 4 if kind == b"stco" else 8
                if box_start + header + 8 + count * width > box_end:
                    raise NotSupported(f"a {kind.decode()} table cut short")
                tables.append((kind, box_start + header + 8, count))
    top = _boxes(moov)
    if len(top) != 1 or top[0][0] != b"moov":
        raise NotSupported("not a moov box")
    walk(top[0][1] + top[0][2], top[0][3])
    return tables


def _xmp_box(data: bytes, start: int, header: int) -> bool:
    return data[start + 4:start + 8] == b"uuid" and data[start + header:start + header + 16] == XMP_UUID


def mp4(data: bytes) -> bytes:
    top = _boxes(data)
    kinds = [kind for kind, *_ in top]
    if b"moov" not in kinds or kinds[0] not in _FIRST:
        raise NotSupported("not an MP4 / QuickTime file")
    if b"moof" in kinds:
        raise NotSupported("a fragmented MP4")
    moov_index = kinds.index(b"moov")
    _, moov_start, moov_header, moov_end = top[moov_index]
    xmp_index = next((index for index, (_, start, header, _) in enumerate(top) if _xmp_box(data, start, header)),
                     None)
    tagged = MARKER in data[moov_start:moov_end]
    xmp_marked = xmp_index is not None and MARKER in data[top[xmp_index][1]:top[xmp_index][3]]
    if tagged and xmp_marked:
        return data
    # every top-level box as bytes: the changed ones rebuilt, the others copied (a size 0 box gets its real size)
    pieces: list[bytes] = []
    for index, (kind, start, header, end) in enumerate(top):
        if index == moov_index and not tagged:
            pieces.append(_box(b"moov", _marked_moov(data, start + header, end)))
        elif index == xmp_index and not xmp_marked:
            uuid_header = start + header
            packet = merged_xmp(data[uuid_header + 16:end])
            pieces.append(_box(b"uuid", XMP_UUID + packet))
        elif struct.unpack_from(">I", data, start)[0] == 0:
            pieces.append(_box(kind, data[start + header:end]) if header == 8 else data[start:end])
        else:
            pieces.append(data[start:end])
    if xmp_index is None:
        pieces.append(_box(b"uuid", XMP_UUID + merged_xmp(None)))
    changed = {moov_index} | ({xmp_index} if xmp_index is not None else set())
    new_starts, position = [], 0
    for piece in pieces[:len(top)]:
        new_starts.append(position)
        position += len(piece)
    shifts = [(start, end, new_starts[index] - start, index in changed or len(pieces[index]) != end - start)
              for index, (_, start, _, end) in enumerate(top)]

    def moved(offset: int) -> int:
        for start, end, shift, rewritten in shifts:
            if start <= offset < end:
                if rewritten:
                    raise NotSupported("a chunk offset into a rewritten box")
                return offset + shift
        raise NotSupported("a chunk offset outside the file")

    moov = bytearray(pieces[moov_index])
    for kind, entries, count in _chunk_tables(bytes(moov)):
        fmt, width = (">I", 4) if kind == b"stco" else (">Q", 8)
        for entry in range(count):
            where = entries + entry * width
            (offset,) = struct.unpack_from(fmt, moov, where)
            new = moved(offset)
            if kind == b"stco" and new > 0xFFFFFFFF:
                raise NotSupported("a 32-bit chunk offset past 4 GiB")
            struct.pack_into(fmt, moov, where, new)
    pieces[moov_index] = bytes(moov)
    return b"".join(pieces)


BY_SUFFIX = {".flac": flac, ".mp4": mp4, ".m4a": mp4, ".m4v": mp4, ".mov": mp4}
