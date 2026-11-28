"""
MPEG audio streams (MP3 / MP2) without mutagen: the first frame header after the ID3 tag (version, layer, bit rate,
sample rate, channels) and the duration from the Xing / Info / VBRI header of a VBR file, else from the bit rate
(a constant-bit-rate estimate, said so).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from engine.formats.audio import AudioError

SCAN_BYTES = 256 * 1024
BITRATES = {  # (version 1 / 2, layer) -> kbit/s by index
    (1, 1): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (1, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (1, 3): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (2, 1): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (2, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
BITRATES[(2, 3)] = BITRATES[(2, 2)]
SAMPLE_RATES = {1: (44100, 48000, 32000), 2: (22050, 24000, 16000), 25: (11025, 12000, 8000)}


@dataclass
class MpegInfo:
    version: str                     # "1", "2", "2.5"
    layer: int
    bitrate_kbps: int
    sample_rate: int
    channels: int
    duration_s: float | None
    vbr: bool
    estimated: bool                  # duration from the bit rate (no Xing / VBRI frame count)


def frame_header(data: bytes, offset: int):
    """(version key, layer, bitrate, sample rate, channels, padding, frame length) or None."""
    if offset + 4 > len(data):
        return None
    word = struct.unpack(">I", data[offset:offset + 4])[0]
    if word >> 21 != 0x7FF:
        return None
    version_bits, layer_bits = (word >> 19) & 3, (word >> 17) & 3
    bitrate_index, rate_index = (word >> 12) & 15, (word >> 10) & 3
    if version_bits == 1 or layer_bits == 0 or bitrate_index in (0, 15) or rate_index == 3:
        return None
    version = {3: 1, 2: 2, 0: 25}[version_bits]
    layer = 4 - layer_bits
    bitrate = BITRATES[(1 if version == 1 else 2, layer)][bitrate_index]
    rate = SAMPLE_RATES[version][rate_index]
    padding = (word >> 9) & 1
    channels = 1 if (word >> 6) & 3 == 3 else 2
    if layer == 1:
        length = (12 * bitrate * 1000 // rate + padding) * 4
    else:
        factor = 144 if (layer == 3 and version == 1) or layer == 2 else 72
        length = factor * bitrate * 1000 // rate + padding
    return version, layer, bitrate, rate, channels, padding, length


def samples_per_frame(version: int, layer: int) -> int:
    if layer == 1:
        return 384
    if layer == 2 or version == 1:
        return 1152
    return 576


def mpeg_info(data: bytes, audio_start: int, audio_bytes: int) -> MpegInfo:
    """The stream at audio_start (data holds at least SCAN_BYTES from there); audio_bytes = size of the audio part."""
    offset = audio_start
    end = min(len(data), audio_start + SCAN_BYTES)
    while offset < end:
        header = frame_header(data, offset)
        if header is not None:
            following = frame_header(data, offset + header[6])
            if following is not None or offset + header[6] >= len(data):
                break
        offset += 1
    else:
        raise AudioError("no MPEG audio frame found")
    version, layer, bitrate, rate, channels, _padding, _length = header
    per_frame = samples_per_frame(version, layer)
    side = (32 if channels == 2 else 17) if version == 1 else (17 if channels == 2 else 9)
    frames = None
    vbr = False
    xing = offset + 4 + side
    if data[xing:xing + 4] in (b"Xing", b"Info") and xing + 12 <= len(data):
        flags = struct.unpack(">I", data[xing + 4:xing + 8])[0]
        if flags & 1:
            frames = struct.unpack(">I", data[xing + 8:xing + 12])[0]
        vbr = data[xing:xing + 4] == b"Xing"
    elif data[offset + 36:offset + 40] == b"VBRI" and offset + 54 <= len(data):
        frames = struct.unpack(">I", data[offset + 50:offset + 54])[0]
        vbr = True
    version_name = {1: "1", 2: "2", 25: "2.5"}[version]
    if frames:
        duration = frames * per_frame / rate
        average = int(round(audio_bytes * 8 / duration / 1000)) if duration else bitrate
        return MpegInfo(version_name, layer, average or bitrate, rate, channels, duration, vbr, False)
    duration = audio_bytes * 8 / (bitrate * 1000) if bitrate else None
    return MpegInfo(version_name, layer, bitrate, rate, channels, duration, vbr, True)
