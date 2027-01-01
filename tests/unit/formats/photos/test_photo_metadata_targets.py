"""
F100: what convert_photo writes into each target format, read back by readers that are not the code under test.

Behaviour checked:
  - jpeg / png / tiff / webp hold EXIF and an ICC profile: both are written (JPEG APP1 / APP2, PNG eXIf / iCCP, TIFF
    tags 0x8769 / 0x8773, WebP EXIF / ICCP chunks); the orientation is applied to the pixels and the tag reset to 1;
  - the GPS position is left out unless keep_gps=true (the existing privacy rule), and the result says so;
  - XMP and comments of the decoded source are never copied, a profile left out for its colour space is not written
    back by Pillow's defaults either, and an EXR result says which metadata it could not hold;
  - HEIC (pillow-heif) and AVIF (Pillow's own plugin) sources, when the installed plugins can encode a test file.
Readers: a byte-level reader of the four containers written here (no Pillow, no engine code), Pillow's getexif /
info["icc_profile"], and exiftool when it is installed (skipped otherwise).
"""

from __future__ import annotations

import io
import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, features

from tests.unit.formats.photos.test_photo_metadata import convert, srgb_profile
from tests.unit.formats.photos.test_photos_formats import build_dng

TARGETS = ("jpeg", "png", "tiff", "webp")
XMP = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
       b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="45,30.0N"/></rdf:RDF>'
       b'</x:xmpmeta>')


# --------------------------------------------------------------------------- #
# An independent reader: the EXIF block and ICC profile of each container, from the bytes
# --------------------------------------------------------------------------- #

def container_metadata(data: bytes) -> dict[str, bytes]:
    """{"exif": TIFF-structured EXIF bytes, "icc": profile bytes} found in a JPEG / PNG / WebP / TIFF file."""
    found: dict[str, bytes] = {}
    if data[:2] == b"\xff\xd8":
        at, icc_parts = 2, {}
        while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] not in (0xDA, 0xD9):
            marker, length = data[at + 1], struct.unpack(">H", data[at + 2:at + 4])[0]
            body = data[at + 4:at + 2 + length]
            if marker == 0xE1 and body[:6] == b"Exif\x00\x00":
                found["exif"] = body[6:]
            elif marker == 0xE2 and body[:12] == b"ICC_PROFILE\x00":
                icc_parts[body[12]] = body[14:]
            elif marker == 0xFE:
                found["comment"] = body
            at += 2 + length
        if icc_parts:
            found["icc"] = b"".join(icc_parts[key] for key in sorted(icc_parts))
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        at = 8
        while at + 8 <= len(data):
            length, kind = struct.unpack(">I4s", data[at:at + 8])
            body = data[at + 8:at + 8 + length]
            if kind == b"eXIf":
                found["exif"] = body
            elif kind == b"iCCP":
                found["icc"] = zlib.decompress(body[body.index(b"\x00") + 2:])
            elif kind in (b"iTXt", b"tEXt", b"zTXt"):
                found["text"] = body
            at += 12 + length
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        at = 12
        while at + 8 <= len(data):
            kind, length = struct.unpack("<4sI", data[at:at + 8])
            body = data[at + 8:at + 8 + length]
            if kind == b"EXIF":
                found["exif"] = body[6:] if body[:6] == b"Exif\x00\x00" else body
            elif kind == b"ICCP":
                found["icc"] = body
            elif kind == b"XMP ":
                found["xmp"] = body
            at += 8 + length + (length & 1)
    elif data[:4] in (b"II*\x00", b"MM\x00*"):
        tags = ifd_tags(data, struct.unpack(data[:2] == b"II" and "<I" or ">I", data[4:8])[0])
        found["exif"] = data                                       # the file is the TIFF structure
        if 0x8773 in tags:
            found["icc"] = tags[0x8773]
    return found


def ifd_tags(tiff: bytes, at: int) -> dict[int, bytes]:
    """The raw value bytes of the tags of the IFD at `at` (types 1, 2, 3, 4, 7 are enough here)."""
    endian = "<" if tiff[:2] == b"II" else ">"
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}
    count = struct.unpack(endian + "H", tiff[at:at + 2])[0]
    tags = {}
    for index in range(count):
        tag, kind, number = struct.unpack(endian + "HHI", tiff[at + 2 + 12 * index:at + 10 + 12 * index])
        field = tiff[at + 10 + 12 * index:at + 14 + 12 * index]
        length = sizes.get(kind, 1) * number
        if length > 4:
            offset = struct.unpack(endian + "I", field)[0]
            field = tiff[offset:offset + length]
        tags[tag] = field[:length]
    return tags


def exif_facts(exif: bytes) -> dict:
    """Orientation, Make and whether a GPS IFD exists, read from IFD0 of a TIFF-structured EXIF block."""
    endian = "<" if exif[:2] == b"II" else ">"
    tags = ifd_tags(exif, struct.unpack(endian + "I", exif[4:8])[0])
    return {"orientation": struct.unpack(endian + "H", tags[0x0112][:2])[0] if 0x0112 in tags else None,
            "make": tags.get(0x010F, b"").rstrip(b"\x00").decode("latin-1"), "gps": 0x8825 in tags}


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

def portrait_exif() -> bytes:
    exif = Image.Exif()
    exif[0x0112] = 6                                    # 90 degrees clockwise
    exif[0x010F] = "TestCam"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (45.0, 30.0, 0.0)
    return exif.tobytes()


def landscape() -> Image.Image:
    image = Image.new("RGB", (48, 32), (200, 30, 30))
    image.paste((10, 10, 220), (0, 0, 24, 16))           # top-left blue: shows the orientation
    return image


def heic_source(tmp_path: Path) -> Path:
    pillow_heif = pytest.importorskip("pillow_heif")
    if not pillow_heif.libheif_info().get("encoders"):
        pytest.skip("this libheif has no HEIF encoder")
    pillow_heif.register_heif_opener()
    path = tmp_path / "phone.heic"
    landscape().save(path, "HEIF", exif=portrait_exif(), icc_profile=srgb_profile(), quality=90)
    return path


def avif_source(tmp_path: Path) -> Path:
    if not features.check("avif"):
        pytest.skip("this Pillow has no AVIF plugin")
    path = tmp_path / "phone.avif"
    try:
        landscape().save(path, "AVIF", exif=portrait_exif(), icc_profile=srgb_profile(), quality=90)
    except (OSError, ValueError) as exc:
        pytest.skip(f"no AVIF encoder: {exc}")
    return path


def raw_source(tmp_path: Path, **save) -> Path:
    buffer = io.BytesIO()
    landscape().save(buffer, "JPEG", quality=95, exif=portrait_exif(), **{"icc_profile": srgb_profile(), **save})
    path = tmp_path / "camera.dng"
    path.write_bytes(build_dng(large=buffer.getvalue()))
    return path


SOURCES = {"heic": heic_source, "avif": avif_source, "raw": raw_source}


@pytest.mark.parametrize("fmt", TARGETS)
@pytest.mark.parametrize("source", list(SOURCES))
def test_every_target_holds_exif_icc_and_upright_pixels(tmp_path, source, fmt):
    path = SOURCES[source](tmp_path)
    text, target = convert(path, fmt, tmp_path)
    assert "EXIF kept, orientation set to normal" in text and "ICC profile kept" in text
    assert "GPS position not kept (keep_gps=true keeps it)" in text
    found = container_metadata(target.read_bytes())
    assert found["icc"] == srgb_profile()
    assert exif_facts(found["exif"]) == {"orientation": 1, "make": "TestCam", "gps": False}
    with Image.open(target) as saved:                  # Pillow agrees, and the pixels are upright
        assert saved.size == (32, 48) and saved.getexif()[0x0112] == 1 and not saved.getexif().get_ifd(0x8825)
        assert saved.info.get("icc_profile") == srgb_profile()
        pixels = np.asarray(saved.convert("RGB")).astype(int)
        assert pixels[3, 28, 2] > 150 and pixels[3, 28, 0] < 100           # blue: now the top-right corner
        assert pixels[44, 3, 0] > 150 and pixels[44, 3, 2] < 100
    text, target = convert(path, fmt, tmp_path, keep_gps=True)           # asked for: the position is kept
    assert "GPS" not in text
    assert exif_facts(container_metadata(target.read_bytes())["exif"])["gps"]
    with Image.open(target) as saved:
        gps = saved.getexif().get_ifd(0x8825)
        assert gps[1] == "N" and tuple(float(v) for v in gps[2]) == (45.0, 30.0, 0.0)


@pytest.mark.parametrize("fmt", TARGETS)
def test_xmp_comment_and_a_mismatched_profile_never_leak(tmp_path, fmt):
    """The camera JPEG carries an XMP packet repeating the position, a comment and a profile for GRAY colours on RGB
    pixels: none of them reaches the result (PNG and TIFF would write the decoder's profile by default)."""
    gray = bytearray(srgb_profile())
    gray[16:20] = b"GRAY"
    path = raw_source(tmp_path, xmp=XMP, comment=b"private note", icc_profile=bytes(gray))
    text, target = convert(path, fmt, tmp_path)
    assert "ICC profile not kept: it describes GRAY colours, the saved pixels are RGB" in text
    assert "XMP and comment not copied" in text and "GPS position not kept" in text
    data = target.read_bytes()
    assert b"GPSLatitude" not in data and b"private note" not in data
    found = container_metadata(data)
    assert "icc" not in found and not {"xmp", "comment", "text"} & set(found)
    assert exif_facts(found["exif"]) == {"orientation": 1, "make": "TestCam", "gps": False}


def test_exr_result_says_what_it_could_not_hold(tmp_path):
    text, target = convert(raw_source(tmp_path), "exr", tmp_path)
    assert target.suffix == ".exr" and "the source's EXIF and ICC profile not written" in text
    plain = tmp_path / "plain.dng"
    plain.write_bytes(build_dng())                     # container EXIF only, no profile
    text, _target = convert(plain, "exr", tmp_path)
    assert "the source's EXIF not written" in text and "ICC" not in text


EXIFTOOL = shutil.which("exiftool")


@pytest.mark.skipif(not EXIFTOOL, reason="exiftool not installed")
@pytest.mark.parametrize("fmt", TARGETS)
def test_exiftool_reads_the_same_metadata(tmp_path, fmt):
    _text, target = convert(raw_source(tmp_path), fmt, tmp_path)
    run = subprocess.run([EXIFTOOL, "-j", "-n", "-G1", "-a", str(target)], capture_output=True, text=True,
                         timeout=60, check=True)
    tags = json.loads(run.stdout)[0]
    assert tags.get("IFD0:Orientation") == 1 and tags.get("IFD0:Make") == "TestCam"
    assert not any(key.startswith(("GPS:", "XMP")) for key in tags)
    assert any(key.startswith("ICC") for key in tags)
