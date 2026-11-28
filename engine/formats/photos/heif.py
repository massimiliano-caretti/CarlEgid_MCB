"""
HEIF / HEIC / AVIF still images: what can be known without decoding (ISO-BMFF structure, engine/formats/photos/bmff.py)
and the pixels when a decoder is installed.

The structure gives the brands, the primary image's coding (HEVC hvc1, AV1 av01, a grid of tiles, JPEG), its size
(ispe of the primary item; a grid's own size from its descriptor), the bit depth (pixi), the rotation / mirror to
apply (irot / imir), an alpha plane (auxC), the number of images and thumbnails, and the EXIF block (the Exif item
linked to the image: a 4-byte offset, then a TIFF structure).

Decoding is never bundled: pillow-heif (libheif) for HEIC / HEIF / AVIF, pillow-avif-plugin, or
Pillow's own AVIF support when it was built with libavif. Without them, the description says what to install.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.photos import PhotoError, guarded
from engine.formats.photos.bmff import file_brands, find_box, read_heif_meta
from engine.formats.photos.source import mapped
from engine.formats.photos.tiff import exif_summary, parse_tiff

HEIF_BRANDS = {"heic", "heix", "heim", "heis", "hevc", "hevx", "mif1", "msf1", "avif", "avis", "mif2", "jpeg"}
CODINGS = {"hvc1": "HEVC (H.265)", "hev1": "HEVC (H.265)", "av01": "AV1", "grid": "grid of tiles", "jpeg": "JPEG",
           "iden": "derived image", "iovl": "overlay", "unci": "uncompressed", "vvc1": "VVC (H.266)"}


@dataclass
class HeifInfo:
    format: str                       # "HEIC", "AVIF", "HEIF"
    major_brand: str
    brands: list[str]
    coding: str = ""
    width: int = 0
    height: int = 0
    bit_depth: int = 0
    rotation: int = 0
    mirrored: bool = False
    alpha: bool = False
    images: int = 0
    thumbnails: int = 0
    exif: dict = field(default_factory=dict)
    tiles: int = 0


@guarded
def read_heif(path: Path, max_bytes: int) -> HeifInfo:
    with mapped(path, max_bytes) as data:
        major, compatible = file_brands(data)
        brands = [major] + compatible
        if not major or not HEIF_BRANDS & set(brands):
            raise PhotoError("not a HEIF / HEIC / AVIF file (no image brand in the ftyp box)")
        kind = "AVIF" if {"avif", "avis"} & set(brands) else "HEIC" if {"heic", "heix", "heim", "heis"} & set(brands) else "HEIF"
        info = HeifInfo(kind, major, compatible)
        meta_box = find_box(data, 0, len(data), [b"meta"])
        if meta_box is None:
            raise PhotoError("HEIF file without a meta box (an image sequence only?)")
        meta = read_heif_meta(data, meta_box)
        primary = meta.items.get(meta.primary)
        if primary is None:
            raise PhotoError("HEIF file without a primary image")
        info.coding = CODINGS.get(primary.type, primary.type)
        size = meta.property_of(primary.id, "ispe")
        if size:
            info.width, info.height = size["width"], size["height"]
        if primary.type == "grid":
            info.tiles = len(meta.targets("dimg", primary.id))
            grid = _item_bytes(data, primary.extents)
            if len(grid) >= 8 and not size:
                large = grid[1] & 1
                info.width, info.height = (struct.unpack(">II", grid[4:12]) if large else struct.unpack(">HH", grid[4:8]))
        bits = meta.property_of(primary.id, "pixi")
        if bits is None and info.tiles:
            tile = meta.targets("dimg", primary.id)[0]
            bits = meta.property_of(tile, "pixi")
        if bits and bits.get("bits"):
            info.bit_depth = max(bits["bits"])
        rotation = meta.property_of(primary.id, "irot")
        info.rotation = rotation["angle"] if rotation else 0
        info.mirrored = meta.property_of(primary.id, "imir") is not None
        for aux in meta.referenced("auxl", primary.id):
            urn = (meta.property_of(aux, "auxC") or {}).get("urn", "")
            if "alpha" in urn or urn.endswith(":auxid:1"):
                info.alpha = True
        # One pass over the references (per-item lookups were quadratic in the item count of a hostile file)
        grids = {g for g, item in meta.items.items() if item.type == "grid"}
        thumbnails, tiles, auxiliary = set(), set(), set()
        for ref, source, targets in meta.references:
            if ref == "thmb" and targets and source in meta.items:
                thumbnails.add(source)
            elif ref == "auxl" and targets and source in meta.items:
                auxiliary.add(source)
            elif ref == "dimg" and source in grids:
                tiles.update(t for t in targets if t in meta.items)
        info.thumbnails = len(thumbnails)
        info.images = sum(1 for item in meta.items.values() if item.type in CODINGS and not item.hidden
                          and item.id not in thumbnails | tiles | auxiliary)
        exif_items = [i for i in meta.referenced("cdsc", primary.id) if i in meta.items and meta.items[i].type == "Exif"] or \
                     [i for i, item in meta.items.items() if item.type == "Exif"]
        if exif_items:
            block = _item_bytes(data, meta.items[exif_items[0]].extents)
            if len(block) > 8:
                skip = struct.unpack(">I", block[:4])[0]
                try:
                    info.exif = exif_summary(parse_tiff(block, 4 + skip))
                except (PhotoError, struct.error, IndexError):
                    info.exif = {}
        return info


def _item_bytes(data: bytes, extents: list[tuple[int, int]], limit: int = 16 * 1024 * 1024) -> bytes:
    out = bytearray()
    for offset, length in extents:
        if length == 0:                       # length 0 = to the end of the file
            length = len(data) - offset
        if offset < 0 or offset + length > len(data) or len(out) + length > limit:
            raise PhotoError("HEIF item outside the file")
        out += data[offset:offset + length]
    return bytes(out)


# --------------------------------------------------------------------------- #
# Decoders (optional)
# --------------------------------------------------------------------------- #

def decoder_for(info: HeifInfo) -> str | None:
    """Name of an installed decoder able to open this file, or None."""
    try:
        import pillow_heif  # noqa: F401

        return "pillow-heif"
    except ImportError:
        pass
    if info.format == "AVIF":
        try:
            import pillow_avif  # noqa: F401

            return "pillow-avif-plugin"
        except ImportError:
            pass
        from PIL import features

        if features.check("avif"):
            return "Pillow"
    return None


def missing_decoder_message(info: HeifInfo) -> str:
    if info.format == "AVIF":
        return "no AVIF decoder installed (pillow-heif or pillow-avif-plugin)"
    return "no HEIC / HEIF decoder installed: pillow-heif (libheif) is needed to see the pixels"


def decode_heif(path: Path, info: HeifInfo):
    """The primary image as a Pillow image (rotation applied by the decoder), or PhotoError."""
    decoder = decoder_for(info)
    if decoder is None:
        raise PhotoError(missing_decoder_message(info))
    from PIL import Image, ImageOps

    if decoder == "pillow-heif":
        import pillow_heif

        pillow_heif.register_heif_opener()
        if info.format == "AVIF" and hasattr(pillow_heif, "register_avif_opener"):
            pillow_heif.register_avif_opener()
    elif decoder == "pillow-avif-plugin":
        import pillow_avif  # noqa: F401   (registers the AVIF plugin)
    try:
        with Image.open(path) as image:
            image.load()
            return ImageOps.exif_transpose(image).copy()
    except Exception as exc:                       # the decoder's own error, as text
        raise PhotoError(f"{info.format} image not decoded by {decoder}: {exc}") from exc
