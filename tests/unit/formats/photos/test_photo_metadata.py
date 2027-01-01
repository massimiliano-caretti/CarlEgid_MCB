"""
F100: convert_photo keeps the photo's metadata in png / jpeg / tiff / webp results: the EXIF (orientation reset to 1,
the pixels saved upright; the embedded camera JPEG's tags first, then the RAW container's or the PSD resource's;
big-endian values swapped exactly; the maker note dropped) and the ICC profile when its colour space matches the
saved pixels. Files crafted byte by byte (builders of test_photos_formats.py), results read back with Pillow.
"""

from __future__ import annotations

import functools
import io
import struct
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from engine.formats.photos import PhotoError, photo_family
from tests.unit.formats.photos.test_photos_formats import (_write, build_cr3, build_dng, build_psd, build_raf,
                                                           gradient, hdr_planes)


@pytest.fixture()
def cfg():
    from engine.formats.photos.convert import PhotoConfig

    return PhotoConfig()


def with_resources(psd: bytes, resources: dict[int, bytes]) -> bytes:
    """A PSD from build_psd with more image resources (ICC 0x040F, EXIF 0x0422) appended to its resource section."""
    at = 26 + 4 + struct.unpack(">I", psd[26:30])[0]                    # after the colour mode data
    length = struct.unpack(">I", psd[at:at + 4])[0]
    extra = b"".join(b"8BIM" + struct.pack(">H", key) + b"\x00\x00" + struct.pack(">I", len(data)) + data
                     + b"\x00" * (len(data) % 2) for key, data in resources.items())
    return psd[:at] + struct.pack(">I", length + len(extra)) + psd[at + 4:at + 4 + length] + extra + \
        psd[at + 4 + length:]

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

    # PSD with a big-endian EXIF resource and an sRGB profile: values byte-swapped exactly, the maker note dropped,
    # the profile kept; the GPS position dropped by default (converted files can be shared), kept with keep_gps=true
    psd = tmp_path / "edited.psd"
    psd.write_bytes(with_resources(build_psd(gradient()), {0x040F: srgb_profile(), 0x0422: big_endian_exif()}))
    text, target = convert(psd, "png", tmp_path)
    assert "EXIF kept" in text and "ICC profile kept" in text and "GPS position not kept" in text
    with Image.open(target) as saved:
        exif = saved.getexif()
        assert (exif[0x010F], exif[0x0110], exif[0x0112]) == ("Nikon", "NIKON Z6", 1)
        details = exif.get_ifd(0x8769)
        assert details[0x829A] == pytest.approx(1 / 125) and details[0x829D] == pytest.approx(5.6)
        assert details[0x8827] == 200 and 0x927C not in details
        assert 0x8825 not in exif and not exif.get_ifd(0x8825)
        assert saved.info.get("icc_profile") == srgb_profile()
    raw = target.read_bytes()
    assert parse_tiff(raw[raw.index(b"eXIf") + 4:]).endian == "<"
    text, target = convert(psd, "png", tmp_path, keep_gps=True)
    assert "GPS position not kept" not in text
    with Image.open(target) as saved:
        gps = saved.getexif().get_ifd(0x8825)
        assert gps[1] == "N" and tuple(float(v) for v in gps[2]) == (45.0, 30.0, 0.0) and gps[3] == "E"
    # A RAW container's GPS IFD follows the same rule
    from engine.formats.photos.raw import container_exif
    from engine.formats.photos.tiff import has_gps

    tiff_raw = tmp_path / "gps.dng"
    tiff_raw.write_bytes(big_endian_exif())
    assert not has_gps([container_exif(tiff_raw, 1 << 20)])
    assert has_gps([container_exif(tiff_raw, 1 << 20, keep_gps=True)])

    # A CMYK document: its pixels become RGB, so its CMYK profile is left out (a wrong profile is worse than none)
    cmyk_profile = bytearray(srgb_profile())
    cmyk_profile[16:20] = b"CMYK"
    cmyk = tmp_path / "print.psd"
    planes = np.dstack([gradient()[..., :3], np.full((24, 32, 1), 20, np.uint8)])
    cmyk.write_bytes(with_resources(build_psd(planes, mode=4), {0x040F: bytes(cmyk_profile)}))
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
    seeds = {"psd": with_resources(build_psd(gradient()), {0x0422: big_endian_exif()}), "dng": build_dng(),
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
