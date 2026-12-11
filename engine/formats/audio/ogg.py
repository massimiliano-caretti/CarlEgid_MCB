"""
Ogg files without mutagen: Vorbis (.ogg / .oga), Opus (.opus), and the description of Speex / Ogg FLAC streams.

An Ogg stream is a sequence of pages ("OggS", flags, granule position, serial, sequence number, CRC-32, lacing
table, data); packets span pages through the lacing values. The first packets are the codec headers: Vorbis has
three (identification, comment, setup), Opus two (OpusHead, OpusTags). The comment packet holds Vorbis comments
(engine/formats/audio/flac.py) and the cover as METADATA_BLOCK_PICTURE.

Reading: the identification header (channels, sample rate), the comments, the duration from the granule position
of the last page. Writing: the header packets after the first are re-paginated with the new comment packet, every
audio page is copied with its sequence number shifted and its CRC recomputed. A chained or multiplexed file (more
than one logical stream) is refused: mutagen handles it when installed.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from engine.formats.audio import AudioError
from engine.formats.audio.flac import VorbisComment, build_vorbis_comment, parse_vorbis_comment

MAX_PAGES = 2_000_000
MAX_HEADER_BYTES = 32 * 1024 * 1024
TAIL_BYTES = 128 * 1024


def _crc_table() -> list[int]:
    table = []
    for index in range(256):
        value = index << 24
        for _ in range(8):
            value = ((value << 1) ^ 0x04C11DB7) if value & 0x80000000 else value << 1
        table.append(value & 0xFFFFFFFF)
    return table


CRC_TABLE = _crc_table()


def ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ CRC_TABLE[((crc >> 24) & 0xFF) ^ byte]
    return crc


@dataclass
class Page:
    offset: int
    flags: int
    granule: int
    serial: int
    sequence: int
    lacing: bytes
    data: bytes

    @property
    def size(self) -> int:
        return 27 + len(self.lacing) + len(self.data)


def parse_page(data: bytes, offset: int) -> Page:
    if data[offset:offset + 4] != b"OggS" or offset + 27 > len(data):
        raise AudioError(f"no Ogg page at {offset}")
    version, flags, granule, serial, sequence, _crc, count = struct.unpack_from("<BBqIIIB", data, offset + 4)
    if version != 0:
        raise AudioError(f"Ogg page version {version}")
    lacing = data[offset + 27:offset + 27 + count]
    length = sum(lacing)
    start = offset + 27 + count
    if len(lacing) != count or start + length > len(data):
        raise AudioError("truncated Ogg page")
    return Page(offset, flags, granule, serial, sequence, lacing, data[start:start + length])


def build_page(flags: int, granule: int, serial: int, sequence: int, lacing: bytes, data: bytes) -> bytes:
    header = b"OggS" + struct.pack("<BBqIIIB", 0, flags, granule, serial, sequence, 0, len(lacing)) + lacing
    page = bytearray(header + data)
    struct.pack_into("<I", page, 22, ogg_crc(bytes(page)))
    return bytes(page)


def pages(data: bytes, start: int = 0):
    offset = start
    count = 0
    while offset < len(data):
        page = parse_page(data, offset)
        yield page
        offset += page.size
        count += 1
        if count > MAX_PAGES:
            raise AudioError("too many Ogg pages")


def header_packets(data: bytes, wanted: int, page_end: bool = True) -> tuple[list[bytes], int, int, int]:
    """
    The first `wanted` packets of the first logical stream: (packets, serial, pages they span, end offset of the last
    such page). With page_end (rewriting) the last header packet must end its page (the codecs' rule), else
    AudioError.
    """
    packets: list[bytes] = []
    current = bytearray()
    serial = None
    used = 0
    total = 0
    for page in pages(data):
        if serial is None:
            serial = page.serial
        elif page.serial != serial:
            raise AudioError("several Ogg logical streams (chained or multiplexed): not handled without mutagen")
        used += 1
        position = 0
        for index, value in enumerate(page.lacing):
            current += page.data[position:position + value]
            position += value
            total += value
            if total > MAX_HEADER_BYTES:
                raise AudioError("Ogg header packets over the limit")
            if value < 255:
                packets.append(bytes(current))
                current = bytearray()
                if len(packets) == wanted:
                    if page_end and index != len(page.lacing) - 1:
                        raise AudioError("the Ogg header packets do not end a page: not rewritten")
                    return packets, serial, used, page.offset + page.size
    raise AudioError("Ogg stream ends inside its headers")


@dataclass
class OggInfo:
    codec: str                       # "Vorbis", "Opus", "Speex", "FLAC"
    channels: int
    sample_rate: int                 # the codec rate (Opus: the original input rate when given, else 48000)
    duration_s: float | None
    bitrate_kbps: int | None
    comment: VorbisComment | None
    notes: list[str] = field(default_factory=list)


def codec_of(packet: bytes) -> str:
    if packet.startswith(b"\x01vorbis"):
        return "Vorbis"
    if packet.startswith(b"OpusHead"):
        return "Opus"
    if packet.startswith(b"Speex   "):
        return "Speex"
    if packet.startswith(b"\x7fFLAC"):
        return "FLAC"
    raise AudioError("unknown Ogg codec")


def last_granule(tail: bytes, serial: int) -> int | None:
    index = tail.rfind(b"OggS")
    while index >= 0:
        if index + 27 <= len(tail):
            granule, page_serial = struct.unpack_from("<qI", tail, index + 6)
            if page_serial == serial and granule >= 0:
                return granule
        index = tail.rfind(b"OggS", 0, index)
    return None


def parse_ogg(head: bytes, tail: bytes, file_size: int) -> OggInfo:
    """head: the start of the file (the headers); tail: its last TAIL_BYTES (the last granule position)."""
    first = parse_page(head, 0)
    first_packet = first.data[:first.lacing[0]] if first.lacing else b""
    codec = codec_of(first_packet)
    notes: list[str] = []
    comment = None
    if codec == "Vorbis":
        _version, channels, rate, _maximum, nominal, _minimum = struct.unpack_from("<IBIiii", first_packet, 7)
        packets, serial, _used, _end = header_packets(head, 2, page_end=False)
        if packets[1].startswith(b"\x03vorbis"):
            comment = parse_vorbis_comment(packets[1][7:])
        granule = last_granule(tail, serial)
        duration = granule / rate if granule and rate else None
        bitrate = nominal // 1000 if nominal > 0 else None
    elif codec == "Opus":
        _version, channels, pre_skip, input_rate = struct.unpack_from("<BBHI", first_packet, 8)
        packets, serial, _used, _end = header_packets(head, 2, page_end=False)
        if packets[1].startswith(b"OpusTags"):
            comment = parse_vorbis_comment(packets[1][8:])
        granule = last_granule(tail, serial)
        duration = max(0, granule - pre_skip) / 48000 if granule else None
        rate = input_rate or 48000
        bitrate = None
    elif codec == "Speex":
        rate, = struct.unpack_from("<I", first_packet, 36)
        channels, = struct.unpack_from("<I", first_packet, 48)
        granule = last_granule(tail, first.serial)
        duration, bitrate = (granule / rate if granule and rate else None), None
        notes.append("Speex stream: tags are read and written only through mutagen")
    else:
        rate = int.from_bytes(first_packet[27:30], "big") >> 4 if len(first_packet) >= 30 else 0
        channels = ((first_packet[29] >> 1) & 7) + 1 if len(first_packet) >= 30 else 0
        granule = last_granule(tail, first.serial)
        duration, bitrate = (granule / rate if granule and rate else None), None
        notes.append("Ogg FLAC stream: tags are read and written only through mutagen")
    if bitrate is None and duration:
        bitrate = int(file_size * 8 / duration / 1000)
    return OggInfo(codec, channels, rate, duration, bitrate, comment, notes)


def _paginate(packets: list[bytes], serial: int, first_sequence: int) -> list[bytes]:
    """Header packets laid out on new pages (granule 0 on pages where a packet ends, -1 otherwise)."""
    out: list[bytes] = []
    sequence = first_sequence
    lacing = bytearray()
    body = bytearray()
    continued = False
    ends_packet = False

    def flush(next_continued: bool) -> None:
        nonlocal lacing, body, sequence, continued
        out.append(build_page(1 if continued else 0, 0 if ends_packet else -1, serial, sequence, bytes(lacing),
                              bytes(body)))
        sequence += 1
        lacing, body = bytearray(), bytearray()
        continued = next_continued

    for packet in packets:
        values = [255] * (len(packet) // 255) + [len(packet) % 255]
        position = 0
        for number, value in enumerate(values):
            if len(lacing) == 255:
                # The next page continues a packet only when this one is split here: a packet that starts on it
                # (its first lacing value) is not a continuation, or a decoder would glue it to the previous packet
                flush(number > 0)
                ends_packet = False
            lacing.append(value)
            body += packet[position:position + value]
            position += value
            if number == len(values) - 1:
                ends_packet = True
        # the next packet starts on the same page when there is room (the last one ends the page: flush below)
    if lacing:
        flush(False)
    return out


def rewrite_comment(data: bytes, comment: VorbisComment) -> bytes:
    """The Ogg Vorbis / Opus file with a new comment packet; audio pages copied, renumbered, CRCs recomputed."""
    first = parse_page(data, 0)
    codec = codec_of(first.data[:first.lacing[0]] if first.lacing else b"")
    if codec not in ("Vorbis", "Opus"):
        raise AudioError(f"Ogg {codec}: tags are written only through mutagen")
    wanted = 3 if codec == "Vorbis" else 2
    packets, serial, used, end = header_packets(data, wanted)
    if first.size != len(first.data) + 27 + len(first.lacing) or len(first.lacing) != 1 or first.lacing[0] == 255:
        raise AudioError("the first Ogg page holds more than the identification header: not rewritten")
    body = build_vorbis_comment(comment)
    new_comment = (b"\x03vorbis" + body + b"\x01") if codec == "Vorbis" else (b"OpusTags" + body)
    new_headers = _paginate([new_comment] + packets[2:], serial, 1)
    shift = 1 + len(new_headers) - used
    out = bytearray(data[:first.size])
    for page_bytes in new_headers:
        out += page_bytes
    for page in pages(data, end):
        if page.serial != serial:
            raise AudioError("several Ogg logical streams (chained or multiplexed): not handled without mutagen")
        out += build_page(page.flags, page.granule, page.serial, page.sequence + shift, page.lacing, page.data)
    return bytes(out)


def edit_comment_fields(data: bytes, change) -> bytes:
    """
    The Ogg Vorbis / Opus file with its comment fields changed: change(fields) gets the (KEY, value) list and gives
    the new one, or None to leave the file as it is (the AI-generated mark: engine/storage/ai_mark.py, registered by
    the application). Same limits as rewrite_comment.
    """
    first = parse_page(data, 0)
    codec = codec_of(first.data[:first.lacing[0]] if first.lacing else b"")
    if codec not in ("Vorbis", "Opus"):
        raise AudioError(f"Ogg {codec}: tags are written only through mutagen")
    packets, _serial, _used, _end = header_packets(data, 2, page_end=False)
    prefix = b"\x03vorbis" if codec == "Vorbis" else b"OpusTags"
    if not packets[1].startswith(prefix):
        raise AudioError("an Ogg stream without its comment header")
    comment = parse_vorbis_comment(packets[1][len(prefix):])
    fields = change(list(comment.fields))
    return data if fields is None else rewrite_comment(data, VorbisComment(comment.vendor, fields))
