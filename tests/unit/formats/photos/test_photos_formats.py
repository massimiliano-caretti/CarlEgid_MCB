"""
I42 photo formats (engine/formats/photos), with files crafted here byte by byte:

  - PSD: header, layers (Unicode names, visibility, blend modes, opacity, bounds, a group), RLE (PackBits) layer
    channels and composite, 8 and 16 bit, RGB / grayscale / CMYK -> RGB, the layer images, a PSB variant, a ZIP
    with prediction composite, damaged files refused with readable errors;
  - camera RAW: a DNG-like TIFF with a thumbnail and a large JPEG preview in a SubIFD (the largest wins, EXIF
    facts, sensor size, orientation applied), RAF and CR3 containers, a RAW without a structural pointer (scan),
    lossless raw data never taken as a preview; the description says it is the camera preview, not a development;
  - EXR: files written by the writer with NO / RLE / ZIPS / ZIP, half / float / uint channels, read back exactly;
    a tiled file; header attributes; tone mapping of HDR values; PIZ refused with a clear message while the header
    and the stored preview attribute are still read; multi-part offsets;
  - HEIF / HEIC / AVIF: box structure, size, depth, rotation, alpha, EXIF without decoding; the decoder message
    when none is installed (decision D18);
  - convert_photo (F100): png / jpeg / tiff / webp keep the EXIF (orientation reset to 1, pixels upright; the
    embedded JPEG's tags first, then the RAW container's / PSD resource's; big-endian values swapped exactly; maker
    note dropped) and the ICC profile when its colour space matches the saved pixels; read back with Pillow.
"""

from __future__ import annotations

import functools
import io
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from engine.formats.photos import PhotoError, is_photo_file, photo_family

# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #


def packbits(row: bytes) -> bytes:
    out, i = bytearray(), 0
    while i < len(row):
        run = 1
        while i + run < len(row) and run < 128 and row[i + run] == row[i]:
            run += 1
        if run >= 3:
            out += bytes((257 - run,)) + row[i:i + 1]
            i += run
            continue
        start = i
        while i < len(row) and i - start < 128 and not (i + 2 < len(row) and row[i] == row[i + 1] == row[i + 2]):
            i += 1
        out += bytes((i - start - 1,)) + row[start:i]
    return bytes(out)


def rle_channel(plane: np.ndarray, long: bool = False) -> tuple[bytes, bytes]:
    """(row byte counts, packed rows) of one plane."""
    rows = [packbits(r.tobytes()) for r in plane]
    counts = b"".join(struct.pack(">I" if long else ">H", len(r)) for r in rows)
    return counts, b"".join(rows)


def pascal4(name: str) -> bytes:
    raw = name.encode("mac_roman", "replace")
    data = bytes((len(raw),)) + raw
    return data + b"\x00" * ((4 - len(data) % 4) % 4)


def block(key: bytes, data: bytes) -> bytes:
    if len(data) % 2:
        data += b"\x00"
    return b"8BIM" + key + struct.pack(">I", len(data)) + data


def psd_layer(name, top, left, pixels: np.ndarray | None, blend=b"norm", opacity=255, hidden=False,
              unicode_name=None, divider=None, long=False, depth=8):
    """(record bytes, channel data bytes): pixels is H x W x 4 (RGBA) or None for a group marker."""
    if pixels is None:
        pixels = np.zeros((0, 0, 4), np.uint8)
    height, width = pixels.shape[:2]
    channel_data = []
    for cid, index in ((-1, 3), (0, 0), (1, 1), (2, 2)):
        plane = pixels[..., index]
        if depth == 16:
            plane = plane.astype(">u2") * 257
        if height and width and depth == 8:
            counts, packed = rle_channel(plane, long)
            channel_data.append((cid, struct.pack(">H", 1) + counts + packed))
        else:
            channel_data.append((cid, struct.pack(">H", 0) + plane.tobytes()))
    record = struct.pack(">4i", top, left, top + height, left + width) + struct.pack(">H", len(channel_data))
    for cid, data in channel_data:
        record += struct.pack(">h", cid) + (struct.pack(">Q", len(data)) if long else struct.pack(">I", len(data)))
    extra = struct.pack(">I", 0) + struct.pack(">I", 0) + pascal4(name)
    if unicode_name:
        encoded = unicode_name.encode("utf-16-be")
        extra += block(b"luni", struct.pack(">I", len(unicode_name)) + encoded)
    if divider is not None:
        extra += block(b"lsct", struct.pack(">I", divider))
    record += b"8BIM" + blend + bytes((opacity, 0, 2 if hidden else 0, 0)) + struct.pack(">I", len(extra)) + extra
    return record, b"".join(d for _, d in channel_data)


def build_psd(composite: np.ndarray, layers=(), mode=3, depth=8, long=False, compression=1, merged_alpha=False,
              resolution=300, resources_extra: dict[int, bytes] | None = None) -> bytes:
    """composite: H x W x C uint8 (C channels of the colour mode, + alpha); resources_extra: more image resources."""
    height, width, channels = composite.shape
    head = b"8BPS" + struct.pack(">H", 2 if long else 1) + b"\x00" * 6
    head += struct.pack(">HIIHH", channels, height, width, depth, mode)
    head += struct.pack(">I", 0)                                            # colour mode data
    resources = b"8BIM" + struct.pack(">H", 0x03ED) + b"\x00\x00" + struct.pack(">I", 16) + \
        struct.pack(">IHHIHH", resolution << 16, 1, 1, resolution << 16, 1, 1)
    for resource, payload in (resources_extra or {}).items():
        resources += b"8BIM" + struct.pack(">H", resource) + b"\x00\x00" + struct.pack(">I", len(payload)) + \
            payload + b"\x00" * (len(payload) % 2)
    head += struct.pack(">I", len(resources)) + resources
    if layers:
        records, data = b"", b""
        for layer in layers:
            r, d = psd_layer(**layer, long=long)
            records += r
            data += d
        info = struct.pack(">h", -len(layers) if merged_alpha else len(layers)) + records + data
        if len(info) % 2:
            info += b"\x00"
        info_block = (struct.pack(">Q", len(info)) if long else struct.pack(">I", len(info))) + info
        section = info_block + struct.pack(">I", 0)
        head += (struct.pack(">Q", len(section)) if long else struct.pack(">I", len(section))) + section
    else:
        head += struct.pack(">Q", 0) if long else struct.pack(">I", 0)
    planes = [composite[..., c] for c in range(channels)]
    if depth == 16:
        planes = [p.astype(">u2") * 257 for p in planes]
    if compression == 0:
        body = struct.pack(">H", 0) + b"".join(p.tobytes() for p in planes)
    elif compression == 1:
        counts, packed = b"", b""
        for p in planes:
            c, d = rle_channel(p, long)
            counts += c
            packed += d
        body = struct.pack(">H", 1) + counts + packed
    else:                                                                   # ZIP with prediction (8 bit)
        deltas = []
        for p in planes:
            d = p.astype(np.int16)
            d[:, 1:] = d[:, 1:] - d[:, :-1]
            deltas.append((d % 256).astype(np.uint8).tobytes())
        body = struct.pack(">H", 3) + zlib.compress(b"".join(deltas))
    return head + body


def gradient(height=24, width=32) -> np.ndarray:
    y, x = np.mgrid[0:height, 0:width]
    return np.stack([(x * 8) % 256, (y * 10) % 256, np.full_like(x, 77)], axis=-1).astype(np.uint8)


def jpeg_bytes(width, height, color=(200, 30, 30), exif: bytes | None = None) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (width, height), color)
    image.paste((10, 10, 220), (0, 0, width // 2, height // 2))         # top-left blue: shows the orientation
    image.save(buffer, "JPEG", quality=85, **({"exif": exif} if exif else {}))
    return buffer.getvalue()


def tiff_entries(entries: list[tuple[int, int, int, bytes]], start: int, next_ifd: int = 0) -> tuple[bytes, bytes]:
    """(ifd bytes, value area bytes) little-endian: entries (tag, type, count, raw value)."""
    count = len(entries)
    value_area = bytearray()
    value_base = start + 2 + 12 * count + 4
    ifd = struct.pack("<H", count)
    for tag, kind, number, raw in sorted(entries):
        if len(raw) <= 4:
            ifd += struct.pack("<HHI", tag, kind, number) + raw.ljust(4, b"\x00")
        else:
            ifd += struct.pack("<HHII", tag, kind, number, value_base + len(value_area))
            value_area += raw + (b"\x00" if len(raw) % 2 else b"")
    ifd += struct.pack("<I", next_ifd)
    return ifd, bytes(value_area)


def ascii_(text: str) -> tuple[int, bytes]:
    raw = text.encode() + b"\x00"
    return len(raw), raw


def rational(value: float) -> bytes:
    return struct.pack("<II", int(round(value * 10000)), 10000)


def build_dng(orientation=1, large: bytes | None = None) -> bytes:
    """IFD0 (thumbnail JPEG strip, make/model, orientation, EXIF + SubIFD pointers), a SubIFD with a large preview
    JPEG (96x64, or `large`), a raw CFA SubIFD, an EXIF IFD."""
    small = jpeg_bytes(16, 12)
    large = large or jpeg_bytes(96, 64)
    layout = bytearray(b"II*\x00" + struct.pack("<I", 8))
    # Fixed areas after the IFDs
    ifd0_at = 8
    blob_at = 2048
    small_at, large_at = blob_at, blob_at + len(small)
    raw_at = large_at + len(large)
    raw_data = bytes(range(256)) * 4
    sub1_at, sub2_at, exif_at = 600, 900, 1300
    make = ascii_("Canon")
    model = ascii_("Canon EOS Test")
    ifd0, values0 = tiff_entries([
        (0x00FE, 4, 1, struct.pack("<I", 1)), (0x0100, 4, 1, struct.pack("<I", 16)), (0x0101, 4, 1, struct.pack("<I", 12)),
        (0x0103, 3, 1, struct.pack("<H", 7)), (0x010F, 2, make[0], make[1]), (0x0110, 2, model[0], model[1]),
        (0x0111, 4, 1, struct.pack("<I", small_at)), (0x0112, 3, 1, struct.pack("<H", orientation)),
        (0x0117, 4, 1, struct.pack("<I", len(small))), (0x014A, 4, 2, struct.pack("<II", sub1_at, sub2_at)),
        (0x8769, 4, 1, struct.pack("<I", exif_at)), (0xC612, 1, 4, bytes((1, 4, 0, 0))),
    ], ifd0_at)
    sub1, values1 = tiff_entries([
        (0x00FE, 4, 1, struct.pack("<I", 1)), (0x0100, 4, 1, struct.pack("<I", 96)), (0x0101, 4, 1, struct.pack("<I", 64)),
        (0x0103, 3, 1, struct.pack("<H", 7)), (0x0111, 4, 1, struct.pack("<I", large_at)),
        (0x0117, 4, 1, struct.pack("<I", len(large))),
    ], sub1_at)
    sub2, values2 = tiff_entries([
        (0x00FE, 4, 1, struct.pack("<I", 0)), (0x0100, 4, 1, struct.pack("<I", 6000)), (0x0101, 4, 1, struct.pack("<I", 4000)),
        (0x0102, 3, 1, struct.pack("<H", 14)), (0x0103, 3, 1, struct.pack("<H", 1)), (0x0106, 3, 1, struct.pack("<H", 32803)),
        (0x0111, 4, 1, struct.pack("<I", raw_at)), (0x0117, 4, 1, struct.pack("<I", len(raw_data))),
    ], sub2_at)
    lens = ascii_("EF 50mm f/1.8")
    date = ascii_("2026:10:09 12:30:00")
    exif, values3 = tiff_entries([
        (0x829A, 5, 1, rational(1 / 250)), (0x829D, 5, 1, rational(2.8)), (0x8827, 3, 1, struct.pack("<H", 400)),
        (0x9003, 2, date[0], date[1]), (0x920A, 5, 1, rational(50)), (0xA434, 2, lens[0], lens[1]),
    ], exif_at)
    for at, ifd, values in ((ifd0_at, ifd0, values0), (sub1_at, sub1, values1), (sub2_at, sub2, values2),
                            (exif_at, exif, values3)):
        assert len(layout) <= at, "IFD areas overlap"
        layout += b"\x00" * (at - len(layout)) + ifd + values
    assert len(layout) <= blob_at
    layout += b"\x00" * (blob_at - len(layout)) + small + large + raw_data
    return bytes(layout)


def exif_tiff(make="FUJIFILM", model="X-T5", orientation=1) -> bytes:
    m, n = ascii_(make), ascii_(model)
    ifd, values = tiff_entries([(0x010F, 2, m[0], m[1]), (0x0110, 2, n[0], n[1]),
                                (0x0112, 3, 1, struct.pack("<H", orientation))], 8)
    return b"II*\x00" + struct.pack("<I", 8) + ifd + values


def srational(values):
    return b"".join(struct.pack("<ii", int(round(v * 10000)), 10000) for v in values)


def build_cfa_dng(width=64, height=48):
    """A minimal uncompressed Bayer DNG (RGGB, 16 bit) with an embedded JPEG thumbnail."""
    y, x = np.mgrid[0:height, 0:width]
    cfa = np.zeros((height, width), np.uint16)
    red = (x % 2 == 0) & (y % 2 == 0)
    blue = (x % 2 == 1) & (y % 2 == 1)
    cfa[red] = 50000
    cfa[~red & ~blue] = 20000
    cfa[blue] = 8000
    raw = cfa.astype("<u2").tobytes()
    thumb = jpeg_bytes(32, 24)
    model = ascii_("CarlEgid Test Camera")
    blob_at = 4096
    thumb_at = blob_at
    raw_at = blob_at + len(thumb)
    raw_at += raw_at % 2
    sub_at = 1500
    ifd0, values0 = tiff_entries([
        (0x00FE, 4, 1, struct.pack("<I", 1)), (0x0100, 4, 1, struct.pack("<I", 32)), (0x0101, 4, 1, struct.pack("<I", 24)),
        (0x0102, 3, 3, struct.pack("<HHH", 8, 8, 8)), (0x0103, 3, 1, struct.pack("<H", 7)),
        (0x0106, 3, 1, struct.pack("<H", 6)), (0x010F, 2, 8, b"CarlEgid"[:7] + b"\x00"), (0x0110, 2, model[0], model[1]),
        (0x0111, 4, 1, struct.pack("<I", thumb_at)), (0x0115, 3, 1, struct.pack("<H", 3)),
        (0x0116, 4, 1, struct.pack("<I", 24)), (0x0117, 4, 1, struct.pack("<I", len(thumb))),
        (0x014A, 4, 1, struct.pack("<I", sub_at)),
        (0xC612, 1, 4, bytes((1, 4, 0, 0))), (0xC613, 1, 4, bytes((1, 1, 0, 0))), (0xC614, 2, model[0], model[1]),
        (0xC621, 10, 9, srational([0.6722, -0.0635, -0.0963, -0.4287, 1.246, 0.2028, -0.0908, 0.2162, 0.5668])),
        (0xC628, 5, 3, b"".join(struct.pack("<II", 1, 1) for _ in range(3))),
        (0xC65A, 3, 1, struct.pack("<H", 21)),
    ], 8)
    sub, values1 = tiff_entries([
        (0x00FE, 4, 1, struct.pack("<I", 0)), (0x0100, 4, 1, struct.pack("<I", width)), (0x0101, 4, 1, struct.pack("<I", height)),
        (0x0102, 3, 1, struct.pack("<H", 16)), (0x0103, 3, 1, struct.pack("<H", 1)), (0x0106, 3, 1, struct.pack("<H", 32803)),
        (0x0111, 4, 1, struct.pack("<I", raw_at)), (0x0115, 3, 1, struct.pack("<H", 1)),
        (0x0116, 4, 1, struct.pack("<I", height)), (0x0117, 4, 1, struct.pack("<I", len(raw))),
        (0x828D, 3, 2, struct.pack("<HH", 2, 2)), (0x828E, 1, 4, bytes((0, 1, 1, 2))),
        (0xC61A, 4, 1, struct.pack("<I", 0)), (0xC61D, 4, 1, struct.pack("<I", 65535)),
    ], sub_at)
    data = bytearray(b"II*\x00" + struct.pack("<I", 8))
    data += ifd0 + values0
    assert len(data) <= sub_at
    data += b"\x00" * (sub_at - len(data)) + sub + values1
    assert len(data) <= blob_at
    data += b"\x00" * (blob_at - len(data)) + thumb
    data += b"\x00" * (raw_at - len(data)) + raw
    return bytes(data)


def build_raf() -> bytes:
    jpeg = jpeg_bytes(80, 60, exif=b"Exif\x00\x00" + exif_tiff())
    header = bytearray(b"FUJIFILMCCD-RAW 0201FF383501")
    header += b"X-T5".ljust(32, b"\x00")
    header = header.ljust(84, b"\x00")
    offset = 160
    header += struct.pack(">II", offset, len(jpeg)) + struct.pack(">IIII", 0, 0, 0, 0)
    header = header.ljust(offset, b"\x00")
    return bytes(header) + jpeg + b"\x00" * 64


def box(kind: bytes, payload: bytes, uuid: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(uuid) + len(payload)) + kind + uuid + payload


def full_box(kind: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return box(kind, bytes((version,)) + flags.to_bytes(3, "big") + payload)


def build_cr3() -> bytes:
    from engine.formats.photos.raw import CANON_CR3_UUID, CANON_PRVW_UUID

    thumb = jpeg_bytes(32, 24)
    preview = jpeg_bytes(120, 80)
    full = jpeg_bytes(160, 120)
    cmt1 = exif_tiff("Canon", "Canon EOS R5")
    canon = box(b"uuid", box(b"CNCV", b"CanonCR3_001/00.10.00/00.00.00") + box(b"CMT1", cmt1) +
                box(b"THMB", b"\x00" * 16 + thumb), CANON_CR3_UUID)
    moov = box(b"moov", canon)
    prvw = box(b"uuid", b"\x00" * 8 + box(b"PRVW", b"\x00" * 16 + preview), CANON_PRVW_UUID)
    ftyp = box(b"ftyp", b"crx \x00\x00\x00\x01crx isom")
    return ftyp + moov + prvw + box(b"mdat", full + b"\x11" * 300)


def build_heif(brand=b"heic", coding=b"hvc1", width=4032, height=3024, rotation=1, alpha=False, exif=True,
               bits=10) -> bytes:
    """ftyp + meta (hdlr, pitm, iinf, iref, iprp, iloc) + mdat: no real image data (never decoded here)."""
    items = [(1, coding, b"")]
    if alpha:
        items.append((2, coding, b""))
    if exif:
        items.append((3, b"Exif", b""))
    infe = b"".join(full_box(b"infe", 2, 0, struct.pack(">HH", i, 0) + kind + name + b"\x00") for i, kind, name in items)
    iinf = full_box(b"iinf", 0, 0, struct.pack(">H", len(items)) + infe)
    properties = [full_box(b"ispe", 0, 0, struct.pack(">II", width, height)),
                  full_box(b"pixi", 0, 0, bytes((3, bits, bits, bits))), box(b"irot", bytes((rotation,)))]
    if alpha:
        properties.append(full_box(b"auxC", 0, 0, b"urn:mpeg:hevc:2015:auxid:1\x00"))
    ipco = box(b"ipco", b"".join(properties))
    entries = [(1, [1, 2, 3])]
    if alpha:
        entries.append((2, [1, 4]))
    ipma = full_box(b"ipma", 0, 0, struct.pack(">I", len(entries)) + b"".join(
        struct.pack(">HB", item, len(props)) + bytes(0x80 | p for p in props) for item, props in entries))
    references = b""
    if alpha:
        references += box(b"auxl", struct.pack(">HHH", 2, 1, 1))
    if exif:
        references += box(b"cdsc", struct.pack(">HHH", 3, 1, 1))
    iref = full_box(b"iref", 0, 0, references) if references else b""
    exif_payload = struct.pack(">I", 6) + b"Exif\x00\x00" + exif_tiff("Apple", "iPhone 15 Pro", 6)
    image_data = b"\x00\x00\x00\x10" + b"\x26" * 12
    hdlr = full_box(b"hdlr", 0, 0, b"\x00" * 4 + b"pict" + b"\x00" * 12 + b"\x00")
    pitm = full_box(b"pitm", 0, 0, struct.pack(">H", 1))

    def meta_bytes(mdat_at: int) -> bytes:
        located = [(1, mdat_at + 8, len(image_data))]
        if alpha:
            located.append((2, mdat_at + 8, len(image_data)))
        if exif:
            located.append((3, mdat_at + 8 + len(image_data), len(exif_payload)))
        iloc = full_box(b"iloc", 0, 0, bytes((0x44, 0x00)) + struct.pack(">H", len(located)) + b"".join(
            struct.pack(">HHHII", item, 0, 1, offset, length) for item, offset, length in located))
        return full_box(b"meta", 0, 0, hdlr + pitm + iinf + iref + box(b"iprp", ipco + ipma) + iloc)

    ftyp = box(b"ftyp", brand + b"\x00\x00\x00\x00" + b"mif1" + brand)
    meta = meta_bytes(0)
    mdat_at = len(ftyp) + len(meta)
    meta = meta_bytes(mdat_at)
    return ftyp + meta + box(b"mdat", image_data + exif_payload)


@pytest.fixture()
def cfg():
    from engine.formats.photos.convert import PhotoConfig

    return PhotoConfig()


# --------------------------------------------------------------------------- #
# Family detection
# --------------------------------------------------------------------------- #

def test_families_by_name():
    assert photo_family("a.PSD") == "psd" and photo_family("x.psb") == "psd"
    for name in ("a.cr2", "a.CR3", "a.nef", "a.arw", "a.dng", "a.orf", "a.raf", "a.rw2"):
        assert photo_family(name) == "raw", name
    assert photo_family("a.exr") == "exr" and photo_family("a.heic") == "heif" and photo_family("a.avif") == "heif"
    assert not is_photo_file("a.png") and not is_photo_file("a.jpg") and not is_photo_file("a.tif")


# --------------------------------------------------------------------------- #
# PSD
# --------------------------------------------------------------------------- #

def layered_psd(tmp_path, **kwargs) -> Path:
    base = gradient()
    logo = np.zeros((8, 10, 4), np.uint8)
    logo[..., 0], logo[..., 3] = 250, 255
    logo[:4, :, 3] = 128
    layers = [
        {"name": "Background", "top": 0, "left": 0, "pixels": np.concatenate([base, np.full(base.shape[:2] + (1,), 255, np.uint8)], -1)},
        {"name": "</Layer group>", "top": 0, "left": 0, "pixels": None, "divider": 3},
        {"name": "Logo", "top": 4, "left": 6, "pixels": logo, "blend": b"mul ", "opacity": 128, "hidden": True,
         "unicode_name": "Logò ✓"},
        {"name": "Group 1", "top": 0, "left": 0, "pixels": None, "divider": 1},
    ]
    path = tmp_path / kwargs.pop("name", "poster.psd")
    path.write_bytes(build_psd(base, layers, **kwargs))
    return path


def test_psd_header_layers_and_rle_composite(tmp_path, cfg):
    from engine.formats.photos.convert import describe, preview_image, short_description
    from engine.formats.photos.psd import layer_images, read_psd

    path = layered_psd(tmp_path)
    psd = read_psd(path, cfg.max_bytes)
    assert (psd.format, psd.width, psd.height, psd.depth, psd.mode_name, psd.channels) == ("PSD", 32, 24, 8, "RGB", 3)
    assert psd.resolution == 300
    names = [(layer.name, layer.kind, layer.visible, layer.blend, layer.opacity, layer.depth) for layer in psd.layers]
    assert names == [("Background", "pixel", True, "normal", 255, 0), ("</Layer group>", "group end", True, "normal", 255, 0),
                     ("Logò ✓", "pixel", False, "multiply", 128, 1), ("Group 1", "group", True, "normal", 255, 0)]
    logo = psd.layers[2]
    assert (logo.left, logo.top, logo.width, logo.height) == (6, 4, 10, 8)

    image, note = preview_image(path, cfg)
    assert note == "composite (merged) image" and image.size == (32, 24) and image.mode == "RGB"
    assert np.array_equal(np.asarray(image), gradient())

    _psd, images = layer_images(path, cfg.max_bytes, cfg.max_pixels, 10)
    by_name = {layer.name: img for layer, img in images}
    assert set(by_name) == {"Background", "Logò ✓"}
    logo_pixels = np.asarray(by_name["Logò ✓"])
    assert logo_pixels.shape == (8, 10, 4) and logo_pixels[0, 0].tolist() == [250, 0, 0, 128]
    assert logo_pixels[7, 9].tolist() == [250, 0, 0, 255]

    text = describe(path, cfg)
    for expected in ("Photoshop PSD file poster.psd: 32x24 pixels, RGB, 8 bit, 3 channels, 300 ppi",
                     "2 layers, 1 groups, 1 hidden; top first", "  - Group 1: group, normal",
                     "    - Logò ✓: pixel, 10x8 at (6, 4), multiply, opacity 50%, hidden",
                     "  - Background: pixel, 32x24 at (0, 0), normal, opacity 100%"):
        assert expected in text, (expected, text)
    assert short_description(path, cfg) == "Photoshop PSD 32x24 RGB 8-bit, 2 layers; shown as its composite image"


def test_psd_variants_16_bit_raw_grayscale_cmyk_zip_psb_alpha(tmp_path, cfg):
    from engine.formats.photos.convert import preview_image

    base = gradient()
    path = tmp_path / "deep.psd"
    path.write_bytes(build_psd(base, depth=16, compression=0))
    assert np.array_equal(np.asarray(preview_image(path, cfg)[0]), base)

    gray = tmp_path / "gray.psd"
    gray.write_bytes(build_psd(base[..., :1], mode=1))
    image = np.asarray(preview_image(gray, cfg)[0])
    assert image.shape == (24, 32, 3) and np.array_equal(image[..., 1], base[..., 0])

    cmyk = np.zeros((4, 4, 4), np.uint8)
    cmyk[...] = (255, 0, 255, 255)                     # inverted: no cyan, full magenta, no yellow, no black
    cmyk_path = tmp_path / "print.psd"
    cmyk_path.write_bytes(build_psd(cmyk, mode=4))
    assert np.asarray(preview_image(cmyk_path, cfg)[0])[0, 0].tolist() == [255, 0, 255]

    zipped = tmp_path / "zip.psd"
    zipped.write_bytes(build_psd(base, compression=3))
    assert np.array_equal(np.asarray(preview_image(zipped, cfg)[0]), base)

    psb = layered_psd(tmp_path, name="big.psb", long=True)
    from engine.formats.photos.psd import read_psd
    assert read_psd(psb, cfg.max_bytes).format == "PSB"
    assert np.array_equal(np.asarray(preview_image(psb, cfg)[0]), gradient())

    alpha = np.concatenate([base, np.full(base.shape[:2] + (1,), 90, np.uint8)], -1)
    transparent = tmp_path / "alpha.psd"
    transparent.write_bytes(build_psd(alpha, layers=[{"name": "L", "top": 0, "left": 0, "pixels": alpha}],
                                      merged_alpha=True))
    image = preview_image(transparent, cfg)[0]
    assert image.mode == "RGBA" and np.asarray(image)[0, 0, 3] == 90


def test_psd_damaged_files_fail_readably(tmp_path, cfg):
    from engine.formats.photos.convert import describe, preview_image

    bad = tmp_path / "bad.psd"
    bad.write_bytes(b"GIF89a" + b"\x00" * 40)
    with pytest.raises(PhotoError, match="not a Photoshop file"):
        describe(bad, cfg)
    truncated = tmp_path / "cut.psd"
    truncated.write_bytes(layered_psd(tmp_path).read_bytes()[:200])
    with pytest.raises(PhotoError):
        preview_image(truncated, cfg)
    huge = tmp_path / "huge.psd"
    header = b"8BPS" + struct.pack(">H", 1) + b"\x00" * 6 + struct.pack(">HIIHH", 3, 30000, 30000, 8, 3)
    huge.write_bytes(header + b"\x00" * 16)
    with pytest.raises(PhotoError, match="over the limit"):
        preview_image(huge, cfg)


# --------------------------------------------------------------------------- #
# Camera RAW
# --------------------------------------------------------------------------- #

def test_dng_largest_preview_exif_and_sensor(tmp_path, cfg):
    from engine.formats.photos import raw
    from engine.formats.photos.convert import describe, preview_image, short_description

    path = tmp_path / "IMG_0001.dng"
    path.write_bytes(build_dng())
    info = raw.read_raw(path, cfg.max_bytes)
    assert info.container == "TIFF" and info.format == "Adobe DNG"
    assert [(p.width, p.height) for p in info.previews] == [(96, 64), (16, 12)]
    assert info.sensor == (6000, 4000) and info.bits == 14
    assert info.exif["camera"] == "Canon EOS Test" and info.exif["exposure"] == "1/250 s"
    assert info.exif["aperture"] == "f/2.8" and info.exif["iso"] == 400 and info.exif["lens"] == "EF 50mm f/1.8"
    image, note = preview_image(path, cfg)
    assert image.size == (96, 64) and "not a development" in note
    text = describe(path, cfg)
    for expected in ("Adobe DNG camera RAW file IMG_0001.dng (TIFF container).", "Camera: Canon EOS Test",
                     "Lens: EF 50mm f/1.8", "Exposure: 1/250 s", "ISO: 400", "Taken: 2026:10:09 12:30:00",
                     "Sensor data: 6000x4000, 14 bit", "Embedded JPEG previews: 96x64, 16x12",
                     "the camera's embedded JPEG preview (the camera's own rendering), not a development",
                     "DNG version: 1.4.0.0"):
        assert expected in text, (expected, text)
    if not raw.rawpy_available():
        assert "needs rawpy (LibRaw), not installed" in text
    assert "not a development" in short_description(path, cfg)


def test_raw_orientation_is_applied(tmp_path, cfg):
    from engine.formats.photos.convert import preview_image

    path = tmp_path / "portrait.cr2"
    path.write_bytes(build_dng(orientation=6))
    image, _ = preview_image(path, cfg)
    assert image.size == (64, 96)                        # rotated 90 degrees clockwise
    top_right = np.asarray(image.convert("RGB"))[2, 61]
    assert top_right[2] > 150                            # the blue top-left corner moved to the top right


def test_raw_full_development_with_rawpy(tmp_path, cfg):
    from engine.formats.photos import raw
    from engine.formats.photos.convert import describe, preview_image

    pytest.importorskip("rawpy")
    path = tmp_path / "bayer.dng"
    path.write_bytes(build_cfa_dng())
    assert raw.read_raw(path, cfg.max_bytes).sensor == (64, 48)
    assert "rawpy (LibRaw) is installed: convert_photo with develop=true" in describe(path, cfg)
    fast, note = preview_image(path, cfg)                       # default: the embedded preview, fast
    assert fast.size == (32, 24) and note == raw.PREVIEW_NOTE
    developed, note = preview_image(path, cfg, develop=True)
    assert developed.size == (64, 48) and note.startswith("full development of the RAW sensor data by rawpy")
    red, green, blue = np.asarray(developed)[24, 32].tolist()
    assert red > green > blue                                   # the Bayer data is red > green > blue
    with pytest.raises(PhotoError, match="over the limit"):
        raw.develop(path, cfg.max_bytes, 100)


def test_raw_development_falls_back_to_the_preview(tmp_path, cfg, monkeypatch):
    import sys

    from engine.formats.photos.convert import preview_image

    path = tmp_path / "IMG_0001.dng"
    path.write_bytes(build_dng())                               # the "sensor data" is 1 KB of junk
    image, note = preview_image(path, cfg, develop=True)
    assert image.size == (96, 64) and "not a development" in note and "full development not possible" in note
    monkeypatch.setitem(sys.modules, "rawpy", None)             # rawpy missing: the same fallback, said clearly
    image, note = preview_image(path, cfg, develop=True)
    assert image.size == (96, 64) and "rawpy (LibRaw) is not installed" in note
    from engine.formats.photos.convert import describe
    assert "needs rawpy (LibRaw), not installed" in describe(path, cfg)


def test_raf_cr3_and_scan_fallback(tmp_path, cfg):
    from engine.formats.photos import raw

    raf = tmp_path / "DSCF1.RAF"
    raf.write_bytes(build_raf())
    info = raw.read_raw(raf, cfg.max_bytes)
    assert info.container == "RAF" and info.preview.width == 80 and info.exif["camera"] == "FUJIFILM X-T5"

    cr3 = tmp_path / "IMG_2.CR3"
    cr3.write_bytes(build_cr3())
    info = raw.read_raw(cr3, cfg.max_bytes)
    assert info.container == "ISO-BMFF" and info.exif["camera"] == "Canon EOS R5"
    assert [(p.width, p.height) for p in info.previews] == [(160, 120), (120, 80), (32, 24)]

    unknown = tmp_path / "P1.ORF"                        # a TIFF whose preview pointer is hidden (maker note)
    ifd, values = tiff_entries([(0x0100, 4, 1, struct.pack("<I", 10))], 8)
    unknown.write_bytes(b"IIRO" + struct.pack("<I", 8) + ifd + values + b"\x00" * 50 + jpeg_bytes(100, 70) + b"\x00" * 30)
    info = raw.read_raw(unknown, cfg.max_bytes)
    assert info.preview is not None and (info.preview.width, info.preview.height) == (100, 70)


def test_lossless_raw_data_is_never_a_preview(tmp_path, cfg):
    from engine.formats.photos import raw

    lossless = b"\xff\xd8\xff\xc3\x00\x0b\x0e\x00\x80\x00\x80\x01\x01\x11\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + \
        b"\x12" * 40 + b"\xff\xd9"
    path = tmp_path / "x.nef"
    path.write_bytes(b"MM\x00*" + struct.pack(">I", 8) + b"\x00\x00" + b"\x00" * 4 + lossless)
    info = raw.read_raw(path, cfg.max_bytes)
    assert info.preview is None and info.lossless_streams == 1
    with pytest.raises(PhotoError, match="no embedded JPEG preview"):
        raw.preview_jpeg(path, cfg.max_bytes)
    junk = tmp_path / "junk.arw"
    junk.write_bytes(b"hello world" * 10)
    with pytest.raises(PhotoError, match="unknown header"):
        raw.read_raw(junk, cfg.max_bytes)


# --------------------------------------------------------------------------- #
# EXR
# --------------------------------------------------------------------------- #

def hdr_planes(height=20, width=18):
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    return {"R": x / 4, "G": y / 8, "B": np.full((height, width), 0.25, np.float32), "A": np.ones((height, width), np.float32)}


@pytest.mark.parametrize("compression", ["none", "rle", "zips", "zip"])
@pytest.mark.parametrize("pixel_type", ["half", "float"])
def test_exr_written_and_read_back(tmp_path, cfg, compression, pixel_type):
    from engine.formats.photos.exr import exr_planes, read_exr, write_exr

    planes = hdr_planes()
    path = write_exr(tmp_path / f"{compression}_{pixel_type}.exr", planes, compression, pixel_type)
    exr = read_exr(path, cfg.max_bytes)
    part = exr.parts[0]
    assert part.compression_name == {"none": "NO", "rle": "RLE", "zips": "ZIPS", "zip": "ZIP"}[compression]
    assert [c.name for c in part.channels] == ["A", "B", "G", "R"] and {c.type_name for c in part.channels} == {pixel_type}
    assert (part.width, part.height) == (18, 20)
    _, decoded = exr_planes(path, cfg.max_bytes, cfg.max_pixels)
    for name, plane in planes.items():
        expected = plane.astype(np.float16).astype(np.float32) if pixel_type == "half" else plane
        assert np.array_equal(decoded[name], expected), name


def test_exr_uint_channel_tiled_file_and_description(tmp_path, cfg):
    from engine.formats.photos.convert import describe, preview_image, short_description
    from engine.formats.photos.exr import exr_planes, write_exr

    ids = (np.arange(12 * 10, dtype=np.uint32).reshape(12, 10) * 1000)
    path = write_exr(tmp_path / "ids.exr", {"id": ids}, "zip", "uint")
    _, decoded = exr_planes(path, cfg.max_bytes, cfg.max_pixels)
    assert decoded["id"].dtype == np.uint32 and np.array_equal(decoded["id"], ids)
    assert preview_image(path, cfg)[0].size == (10, 12)

    tiled = tmp_path / "tiled.exr"
    tiled.write_bytes(build_tiled_exr())
    _, decoded = exr_planes(tiled, cfg.max_bytes, cfg.max_pixels)
    assert decoded["Y"].shape == (5, 7) and float(decoded["Y"][4, 6]) == 46.0

    hdr = write_exr(tmp_path / "sky.exr", hdr_planes(), "zip", "half")
    text = describe(hdr, cfg)
    for expected in ("OpenEXR file sky.exr: 18x20 pixels, scanlineimage, ZIP compression.",
                     "4 channels: A (half), B (half), G (half), R (half)", "dataWindow (box2i): (0, 0, 17, 19)",
                     "lineOrder (lineOrder): increasing Y", "R: min 0, max 4.25"):
        assert expected in text, (expected, text)
    assert short_description(hdr, cfg) == "OpenEXR 18x20 ABGR ZIP; shown as a tone-mapped preview"


def build_tiled_exr() -> bytes:
    """One HALF channel Y, 7x5 pixels in 4x4 tiles, uncompressed, ONE_LEVEL."""
    values = np.arange(35, dtype=np.float32).reshape(5, 7) + np.arange(5)[:, None] * 3
    channel_list = b"Y\x00" + struct.pack("<iB3xii", 1, 0, 1, 1) + b"\x00"
    attributes = [("channels", "chlist", channel_list), ("compression", "compression", b"\x00"),
                  ("dataWindow", "box2i", struct.pack("<4i", 0, 0, 6, 4)),
                  ("displayWindow", "box2i", struct.pack("<4i", 0, 0, 6, 4)), ("lineOrder", "lineOrder", b"\x00"),
                  ("pixelAspectRatio", "float", struct.pack("<f", 1)), ("screenWindowCenter", "v2f", b"\x00" * 8),
                  ("screenWindowWidth", "float", struct.pack("<f", 1)), ("tiles", "tiledesc", struct.pack("<IIB", 4, 4, 0))]
    header = bytearray(b"\x76\x2f\x31\x01" + struct.pack("<I", 2 | 0x200))
    for name, kind, raw in attributes:
        header += name.encode() + b"\x00" + kind.encode() + b"\x00" + struct.pack("<i", len(raw)) + raw
    header += b"\x00"
    chunks = []
    for ty in range(2):
        for tx in range(2):
            tile = values[ty * 4:ty * 4 + 4, tx * 4:tx * 4 + 4].astype("<f2")
            data = b"".join(row.tobytes() for row in tile)
            chunks.append(struct.pack("<iiiii", tx, ty, 0, 0, len(data)) + data)
    position = len(header) + 8 * len(chunks)
    offsets = []
    for chunk in chunks:
        offsets.append(position)
        position += len(chunk)
    return bytes(header) + struct.pack(f"<{len(offsets)}Q", *offsets) + b"".join(chunks)


def test_exr_tone_mapping(tmp_path, cfg):
    from engine.formats.photos.exr import tone_map

    bright = {"R": np.full((4, 4), 50.0, np.float32), "G": np.full((4, 4), 50.0, np.float32),
              "B": np.full((4, 4), 50.0, np.float32)}
    bright["R"][0, 0] = 5000.0
    pixels = np.asarray(tone_map(bright))
    assert pixels.dtype == np.uint8 and 0 < pixels[1, 1, 0] < 255 and pixels[0, 0, 0] >= pixels[1, 1, 0]
    ldr = {"R": np.full((2, 2), 0.5, np.float32), "G": np.zeros((2, 2), np.float32), "B": np.zeros((2, 2), np.float32)}
    assert np.asarray(tone_map(ldr))[0, 0].tolist() == [188, 0, 0]          # linear 0.5 -> sRGB 188
    layered = {"beauty.R": ldr["R"], "beauty.G": ldr["G"], "beauty.B": ldr["B"], "depth.Z": ldr["G"]}
    assert np.asarray(tone_map(layered))[0, 0].tolist() == [188, 0, 0]
    nan = {"R": np.array([[np.nan, np.inf]], np.float32), "G": np.zeros((1, 2), np.float32), "B": np.zeros((1, 2), np.float32)}
    assert np.asarray(tone_map(nan)).shape == (1, 2, 3)


def test_exr_unsupported_compression_keeps_header_and_preview(tmp_path, cfg):
    from engine.formats.photos.convert import describe, preview_image
    from engine.formats.photos.exr import write_exr

    preview = struct.pack("<II", 2, 1) + bytes((255, 0, 0, 255, 0, 255, 0, 255))
    path = write_exr(tmp_path / "piz.exr", hdr_planes(), "none", "half", attributes={"preview": ("preview", preview)})
    data = bytearray(path.read_bytes())
    marker = data.index(b"compression\x00compression\x00") + len(b"compression\x00compression\x00") + 4
    data[marker] = 4                                                 # PIZ
    path.write_bytes(bytes(data))
    image, note = preview_image(path, cfg)
    assert image.size == (2, 1) and "preview attribute" in note and "PIZ needs OpenEXR's own codec" in note
    text = describe(path, cfg)
    assert "PIZ compression" in text and "Pixels not decoded: EXR compression PIZ needs OpenEXR's own codec" in text
    no_preview = write_exr(tmp_path / "piz2.exr", hdr_planes(), "none", "half")
    data = bytearray(no_preview.read_bytes())
    data[marker] = 8
    no_preview.write_bytes(bytes(data))
    with pytest.raises(PhotoError, match="DWAA needs OpenEXR"):
        preview_image(no_preview, cfg)
    with pytest.raises(PhotoError, match="not an OpenEXR"):
        preview_image(_write(tmp_path / "fake.exr", b"\x00" * 64), cfg)


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_exr_damaged_chunks(tmp_path, cfg):
    from engine.formats.photos.exr import exr_planes, write_exr

    path = write_exr(tmp_path / "cut.exr", hdr_planes(), "zip", "half")
    path.write_bytes(path.read_bytes()[:-40])
    with pytest.raises(PhotoError):
        exr_planes(path, cfg.max_bytes, cfg.max_pixels)


# --------------------------------------------------------------------------- #
# HEIF / HEIC / AVIF
# --------------------------------------------------------------------------- #

def test_heic_structure_without_decoding(tmp_path, cfg):
    from engine.formats.photos.convert import describe, short_description
    from engine.formats.photos.heif import decoder_for, read_heif

    path = tmp_path / "IMG_1234.HEIC"
    path.write_bytes(build_heif(rotation=1, alpha=True))
    info = read_heif(path, cfg.max_bytes)
    assert (info.format, info.coding, info.width, info.height, info.bit_depth, info.rotation) == \
        ("HEIC", "HEVC (H.265)", 4032, 3024, 10, 90)
    assert info.alpha and info.images == 1 and info.exif["camera"] == "Apple iPhone 15 Pro"
    assert info.exif["orientation"] == 6
    text = describe(path, cfg)
    assert "HEIC image IMG_1234.HEIC (brand heic): HEVC (H.265), 4032x3024 pixels, 10 bit, rotated 90 degrees" in text
    assert "Camera: Apple iPhone 15 Pro" in text
    if decoder_for(info) is None:
        assert "pillow-heif (libheif) is needed to see the pixels" in text
        assert "cannot be shown" in short_description(path, cfg)


def test_heic_without_decoder_says_what_to_install(tmp_path, cfg, monkeypatch):
    import sys

    from engine.formats.photos.convert import describe, preview_image, short_description

    monkeypatch.setitem(sys.modules, "pillow_heif", None)
    monkeypatch.setitem(sys.modules, "pillow_avif", None)
    path = tmp_path / "IMG_1.heic"
    path.write_bytes(build_heif())
    assert "pillow-heif (libheif) is needed to see the pixels" in describe(path, cfg)
    assert "cannot be shown" in short_description(path, cfg)
    with pytest.raises(PhotoError, match="pillow-heif"):
        preview_image(path, cfg)


def test_avif_and_heif_errors(tmp_path, cfg):
    from engine.formats.photos.heif import read_heif

    avif = tmp_path / "a.avif"
    avif.write_bytes(build_heif(brand=b"avif", coding=b"av01", width=640, height=480, exif=False, bits=8))
    info = read_heif(avif, cfg.max_bytes)
    assert (info.format, info.coding, info.width, info.height, info.exif) == ("AVIF", "AV1", 640, 480, {})
    other = tmp_path / "movie.heic"
    other.write_bytes(box(b"ftyp", b"isom\x00\x00\x00\x00mp41") + box(b"mdat", b"x"))
    with pytest.raises(PhotoError, match="not a HEIF"):
        read_heif(other, cfg.max_bytes)


def test_avif_decoded_by_pillow_when_supported(tmp_path, cfg):
    from PIL import features

    from engine.formats.photos.convert import preview_image

    if not features.check("avif"):
        pytest.skip("this Pillow has no AVIF support")
    path = tmp_path / "real.avif"
    Image.new("RGB", (40, 30), (0, 128, 255)).save(path, "AVIF")
    image, note = preview_image(path, cfg)
    assert image.size == (40, 30) and "AVIF image decoded" in note


def test_file_size_limit(tmp_path):
    from engine.formats.photos.convert import PhotoConfig, describe

    path = layered_psd(tmp_path)
    with pytest.raises(PhotoError, match="file too large"):
        describe(path, PhotoConfig(max_file_mb=0))


@pytest.mark.filterwarnings("ignore")
def test_damaged_files_only_raise_photo_errors(tmp_path, cfg):
    """Random byte changes and truncations of every crafted format: a readable PhotoError, never a crash."""
    import random

    from engine.formats.photos.convert import describe, preview_image
    from engine.formats.photos.exr import write_exr

    seeds = {"psd": build_psd(gradient()), "dng": build_dng(), "raf": build_raf(), "cr3": build_cr3(),
             "heic": build_heif(), "exr": write_exr(tmp_path / "s.exr", hdr_planes(), "zip", "half").read_bytes()}
    rng = random.Random(7)
    for suffix, data in seeds.items():
        for _ in range(60):
            mutated = bytearray(data)
            for _ in range(rng.randint(1, 8)):
                mutated[rng.randrange(len(mutated))] = rng.randrange(256)
            if rng.random() < 0.25:
                mutated = mutated[:rng.randrange(1, len(mutated))]
            path = _write(tmp_path / f"fuzz.{suffix}", bytes(mutated))
            for function in (describe, preview_image):
                try:
                    function(path, cfg)
                except (PhotoError, OSError):
                    pass


# --------------------------------------------------------------------------- #
# convert_photo: EXIF, ICC profile and orientation of the saved image (F100)
# --------------------------------------------------------------------------- #

@functools.cache
def srgb_profile() -> bytes:
    """Made once: the profile header holds its creation time."""
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def big_endian_exif() -> bytes:
    """A Photoshop-style big-endian EXIF block: IFD0 (Make, Model, Orientation 8), EXIF IFD (ExposureTime 1/125,
    FNumber 5.6, ISO 200, a MakerNote) and GPS IFD (45 deg 30' N, 9 deg 11' E)."""
    def ifd(entries, start, next_ifd=0):
        values_at = start + 2 + 12 * len(entries) + 4
        head, values = struct.pack(">H", len(entries)), b""
        for tag, kind, count, raw in sorted(entries):
            if len(raw) <= 4:
                head += struct.pack(">HHI", tag, kind, count) + raw.ljust(4, b"\x00")
            else:
                head += struct.pack(">HHII", tag, kind, count, values_at + len(values))
                values += raw + b"\x00" * (len(raw) % 2)
        return head + struct.pack(">I", next_ifd) + values

    def rationals(*pairs):
        return b"".join(struct.pack(">II", n, d) for n, d in pairs)

    exif_at, gps_at = 200, 400
    ifd0 = ifd([(0x010F, 2, 6, b"Nikon\x00"), (0x0110, 2, 9, b"NIKON Z6\x00"), (0x0112, 3, 1, struct.pack(">H", 8)),
                (0x8769, 4, 1, struct.pack(">I", exif_at)), (0x8825, 4, 1, struct.pack(">I", gps_at))], 8)
    exif = ifd([(0x829A, 5, 1, rationals((1, 125))), (0x829D, 5, 1, rationals((56, 10))),
                (0x8827, 3, 1, struct.pack(">H", 200)), (0x927C, 7, 12, b"Nikon\x00\x02\x10\x00\x00MM")], exif_at)
    gps = ifd([(0x0001, 2, 2, b"N\x00"), (0x0002, 5, 3, rationals((45, 1), (30, 1), (0, 1))),
               (0x0003, 2, 2, b"E\x00"), (0x0004, 5, 3, rationals((9, 1), (11, 1), (0, 1)))], gps_at)
    block = bytearray(b"MM\x00*" + struct.pack(">I", 8) + ifd0)
    block += b"\x00" * (exif_at - len(block)) + exif
    block += b"\x00" * (gps_at - len(block)) + gps
    return bytes(block)


def convert(path: Path, fmt: str, tmp_path: Path, **arguments):
    from engine.tools.media.photos import ConvertPhotoTool

    outputs = tmp_path / "outputs"
    outputs.mkdir(exist_ok=True)
    lines, files = ConvertPhotoTool._convert(path, photo_family(path), fmt, arguments, outputs, f"out_{fmt}")
    return "\n".join(lines), files[0]


@pytest.mark.parametrize("fmt", ["jpeg", "png", "tiff", "webp"])
def test_convert_photo_keeps_exif_icc_and_orientation(tmp_path, fmt):
    """The camera JPEG inside a RAW carries EXIF orientation 6 (90 degrees clockwise) and an sRGB profile: the saved
    image is upright (blue corner at the top right), says Orientation 1, keeps the profile byte for byte, the
    preview's own EXIF tags and the container's ones it lacks (lens, exposure, ISO)."""
    preview_exif = Image.Exif()
    preview_exif[0x0112] = 6
    preview_exif[0x010E] = "test chart"
    preview_exif.get_ifd(0x8769)[0x9003] = "2026:11:30 08:00:00"
    buffer = io.BytesIO()
    image = Image.new("RGB", (96, 64), (200, 30, 30))
    image.paste((10, 10, 220), (0, 0, 48, 32))
    image.save(buffer, "JPEG", quality=95, exif=preview_exif.tobytes(), icc_profile=srgb_profile())
    path = tmp_path / "portrait.dng"
    path.write_bytes(build_dng(large=buffer.getvalue()))
    text, target = convert(path, fmt, tmp_path)
    assert "EXIF kept" in text and "ICC profile kept" in text
    with Image.open(target) as saved:
        assert saved.size == (64, 96)
        pixels = np.asarray(saved.convert("RGB")).astype(int)
        assert pixels[4, 59, 2] > 150 and pixels[4, 59, 0] < 100            # blue: the top-left corner, rotated
        assert pixels[90, 4, 0] > 150 and pixels[90, 4, 2] < 100            # red elsewhere
        assert saved.info.get("icc_profile") == srgb_profile()
        exif = saved.getexif()
        assert exif[0x0112] == 1
        assert exif[0x010E] == "test chart" and exif[0x010F] == "Canon" and exif[0x0110] == "Canon EOS Test"
        details = exif.get_ifd(0x8769)
        assert details[0x9003] == "2026:11:30 08:00:00"                     # the preview's own date wins
        assert details[0xA434] == "EF 50mm f/1.8" and details[0x8827] == 400
        assert float(details[0x829D]) == pytest.approx(2.8)
    # The source is untouched; a second conversion never overwrites the first
    _text, second = convert(path, fmt, tmp_path)
    assert second != target and target.is_file()


def test_convert_photo_container_exif_big_endian_psd_and_icc_checks(tmp_path):
    from engine.formats.photos.tiff import parse_tiff

    # RAW whose preview has no EXIF: the container's tags, orientation applied to the pixels and reset to 1
    path = tmp_path / "IMG_0002.cr2"
    path.write_bytes(build_dng(orientation=6))
    text, target = convert(path, "jpeg", tmp_path)
    assert "EXIF kept" in text and "ICC profile" not in text
    with Image.open(target) as saved:
        assert saved.size == (64, 96) and saved.getexif()[0x0112] == 1
        assert saved.getexif().get_ifd(0x8769)[0x9003] == "2026:10:09 12:30:00"

    # PSD with a big-endian EXIF resource and an sRGB profile: values byte-swapped exactly, GPS kept, the maker
    # note dropped; the profile kept
    psd = tmp_path / "edited.psd"
    psd.write_bytes(build_psd(gradient(), resources_extra={0x040F: srgb_profile(), 0x0422: big_endian_exif()}))
    text, target = convert(psd, "png", tmp_path)
    assert "EXIF kept" in text and "ICC profile kept" in text
    with Image.open(target) as saved:
        exif = saved.getexif()
        assert (exif[0x010F], exif[0x0110], exif[0x0112]) == ("Nikon", "NIKON Z6", 1)
        details = exif.get_ifd(0x8769)
        assert details[0x829A] == pytest.approx(1 / 125) and details[0x829D] == pytest.approx(5.6)
        assert details[0x8827] == 200 and 0x927C not in details
        gps = exif.get_ifd(0x8825)
        assert gps[1] == "N" and tuple(float(v) for v in gps[2]) == (45.0, 30.0, 0.0) and gps[3] == "E"
        assert saved.info.get("icc_profile") == srgb_profile()
    raw = target.read_bytes()
    assert parse_tiff(raw[raw.index(b"eXIf") + 4:]).endian == "<"

    # A CMYK document: its pixels become RGB, so its CMYK profile is left out (a wrong profile is worse than none)
    cmyk_profile = bytearray(srgb_profile())
    cmyk_profile[16:20] = b"CMYK"
    cmyk = tmp_path / "print.psd"
    planes = np.dstack([gradient()[..., :3], np.full((24, 32, 1), 20, np.uint8)])
    cmyk.write_bytes(build_psd(planes, mode=4, resources_extra={0x040F: bytes(cmyk_profile)}))
    text, target = convert(cmyk, "tiff", tmp_path)
    assert "ICC profile not kept: it describes CMYK colours, the saved pixels are RGB" in text
    with Image.open(target) as saved:
        assert "icc_profile" not in saved.info

    # EXR: no EXIF, no profile, no note
    from engine.formats.photos.exr import write_exr

    exr = write_exr(tmp_path / "hdr.exr", hdr_planes(), "zip", "half")
    text, target = convert(exr, "png", tmp_path)
    assert "EXIF" not in text and "ICC" not in text


def test_container_exif_of_cr3_raf_and_damaged_files(tmp_path, cfg):
    from engine.formats.photos.psd import embedded_metadata
    from engine.formats.photos.raw import container_exif

    for name, data, make in (("a.cr3", build_cr3(), "Canon"), ("b.raf", build_raf(), "FUJIFILM")):
        block = container_exif(_write(tmp_path / name, data), cfg.max_bytes, (10, 20))
        exif = Image.Exif()
        exif.load(block)
        assert exif[0x010F] == make and exif[0x0112] == 1
    assert container_exif(_write(tmp_path / "plain.dng", b"II*\x00" + struct.pack("<I", 8) + b"\x00" * 16),
                          cfg.max_bytes) is None
    import random

    rng = random.Random(11)
    seeds = {"psd": build_psd(gradient(), resources_extra={0x0422: big_endian_exif()}), "dng": build_dng(),
             "cr3": build_cr3(), "raf": build_raf()}
    for suffix, data in seeds.items():
        for _ in range(40):
            mutated = bytearray(data)
            for _ in range(rng.randint(1, 8)):
                mutated[rng.randrange(len(mutated))] = rng.randrange(256)
            path = _write(tmp_path / f"fuzz.{suffix}", bytes(mutated))
            try:
                if suffix == "psd":
                    embedded_metadata(path, cfg.max_bytes)
                else:
                    container_exif(path, cfg.max_bytes)
            except (PhotoError, OSError):
                pass


def test_convert_photo_heic_keeps_exif_and_icc(tmp_path):
    pillow_heif = pytest.importorskip("pillow_heif")
    if not pillow_heif.libheif_info().get("encoders"):
        pytest.skip("this libheif has no HEIF encoder")
    pillow_heif.register_heif_opener()
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    image = Image.new("RGB", (48, 32), (200, 30, 30))
    image.paste((10, 10, 220), (0, 0, 24, 16))
    path = tmp_path / "phone.heic"
    image.save(path, "HEIF", exif=exif.tobytes(), icc_profile=srgb_profile(), quality=90)
    text, target = convert(path, "jpeg", tmp_path)
    assert "EXIF kept" in text and "ICC profile kept" in text
    with Image.open(target) as saved:
        assert saved.size == (48, 32) and saved.getexif()[0x010F] == "Apple" and saved.getexif()[0x0112] == 1
        assert saved.info.get("icc_profile") == srgb_profile()
