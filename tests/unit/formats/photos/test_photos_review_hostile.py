"""
Photo readers against hostile files (code review): each case hung, exhausted the memory or crashed the caller
before its fix.

  - JPEG scan: entropy-coded data made of stuffed bytes is scanned at C speed;
  - ISO-BMFF iloc: zero-sized fields cannot make millions of extents; HEIF item sets in one pass;
  - EXR: thousands of channels refused before decoding;
  - PSD: the composite decodes only the shown channels and never copies the rest of the file;
  - RAW: an embedded preview over the pixel limit is a PhotoError, not Pillow's DecompressionBombError.
"""

from __future__ import annotations

import struct
import time

import numpy as np
import pytest

from engine.formats.photos import PhotoError
from tests.unit.formats.photos.test_photos_formats import box, build_heif, build_psd, gradient, jpeg_bytes


def test_entropy_scan_of_stuffed_bytes_is_fast():
    from engine.formats.photos.jpeg import _after_entropy, jpeg_info

    data = b"\xff\xd8\xff\xda\x00\x02" + b"\xff\x00" * 4_000_000 + b"\xff\xff\xd9"
    started = time.monotonic()
    assert _after_entropy(data, 6, len(data)) == len(data) - 2
    assert time.monotonic() - started < 2
    assert _after_entropy(b"\xff\x00\xff\xd3\xff", 0, 5) == -1          # restart markers and stuffing only
    stream = jpeg_bytes(16, 8)
    info = jpeg_info(stream + b"trailing", 0)
    assert info is not None and info.length == len(stream) and (info.width, info.height) == (16, 8)


def test_iloc_with_zero_sized_fields_cannot_make_millions_of_extents():
    from engine.formats.photos.bmff import HeifMeta, Item, _read_iloc

    count = 2000
    body = bytes((0, 0, 0, 0, 0x00, 0x00)) + struct.pack(">H", count) + b"".join(
        struct.pack(">HHH", item, 0, 0xFFFF) for item in range(1, count + 1))
    meta = HeifMeta(items={i: Item(i, "hvc1") for i in range(1, count + 1)})
    started = time.monotonic()
    with pytest.raises(PhotoError, match="too many extents"):
        _read_iloc(body, meta, None)
    assert time.monotonic() - started < 5


def test_heif_item_counts_from_one_pass_over_the_references(tmp_path):
    from engine.formats.photos.heif import read_heif

    path = tmp_path / "alpha.heic"
    path.write_bytes(build_heif(alpha=True))
    info = read_heif(path, 10 ** 8)
    assert info.alpha and info.images == 1 and info.thumbnails == 0


def test_exr_with_thousands_of_channels_is_refused_before_decoding():
    from engine.formats.photos.exr import ExrChannel, ExrFile, ExrPart, decode_part

    part = ExrPart(attributes={"dataWindow": ("box2i", (0, 0, 999, 999)), "compression": ("compression", 3)},
                   channels=[ExrChannel(f"c{i}", 2, False, 1, 1) for i in range(5000)])
    with pytest.raises(PhotoError, match="channels"):
        decode_part(b"", ExrFile(2, 0, [part]), 0, max_pixels=10_000_000)


def test_psd_composite_decodes_only_the_shown_channels(tmp_path, monkeypatch):
    from engine.formats.photos import psd

    rgb = gradient()
    extra = np.full(rgb.shape[:2] + (4,), 9, np.uint8)                   # 4 spot channels after RGB
    path = tmp_path / "spots.psd"
    path.write_bytes(build_psd(np.concatenate([rgb, extra], axis=-1), compression=3))
    asked = []
    original = psd._inflate

    def spy(data, expected):
        assert isinstance(data, memoryview)                             # the rest of the file is never copied
        asked.append(expected)
        return original(data, expected)

    monkeypatch.setattr(psd, "_inflate", spy)
    image, _note = psd.composite_image(path, 10 ** 8, 10 ** 8)
    assert image.size == (rgb.shape[1], rgb.shape[0]) and image.mode == "RGB"
    assert asked == [rgb.shape[0] * rgb.shape[1] * 3]
    assert np.array_equal(np.asarray(image), rgb)


def test_raw_preview_over_the_pixel_limit_is_a_photo_error(tmp_path, cfg_small):
    from engine.formats.photos.convert import preview_image

    jpeg = jpeg_bytes(400, 300)
    path = tmp_path / "big.cr3"
    path.write_bytes(box(b"ftyp", b"crx \x00\x00\x00\x01crx isom") + box(b"mdat", jpeg + b"\x11" * 64))
    with pytest.raises(PhotoError, match="pixel limit"):
        preview_image(path, cfg_small)


@pytest.fixture()
def cfg_small():
    from engine.formats.photos.convert import PhotoConfig

    config = PhotoConfig()
    config.max_megapixels = 0                                           # every preview is over the limit
    return config

