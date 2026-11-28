"""
Photo and imaging formats the vision models and the browser cannot open by themselves (Pillow + numpy only).

  psd.py      Photoshop PSD / PSB: header, layers (names, visibility, blend modes, opacity, bounds, groups), the
              composite image (raw, RLE / PackBits, ZIP channels; 1/8/16/32 bit; RGB, grayscale, CMYK, Lab,
              indexed, duotone -> RGB) and the layer images
  tiff.py     TIFF / EXIF reader (IFD chains, SubIFDs, EXIF and GPS IFDs) shared by the RAW containers and HEIF
  jpeg.py     embedded JPEG streams: extent (marker walk), size from the SOF segment, EXIF from APP1
  raw.py      camera RAW: CR2 / NEF / ARW / DNG / ORF / RW2 / PEF (TIFF containers), RAF (Fujifilm header),
              CR3 (ISO-BMFF): EXIF and the largest embedded JPEG preview. That preview is the CAMERA's rendering,
              not a development of the sensor data; a full development needs rawpy (LibRaw), used when installed
  bmff.py     ISO-BMFF boxes (HEIF / HEIC / AVIF / CR3): brands, items, properties (ispe, pixi, irot), EXIF item
  heif.py     HEIF / HEIC / AVIF: dimensions, depth, rotation, EXIF without decoding; pixels only through an
              installed decoder (pillow-heif, pillow-avif-plugin, or Pillow's own AVIF support)
  exr.py      OpenEXR: header attributes, channels; scanline and tiled parts with NO / RLE / ZIPS / ZIP
              compression, half / float / uint; a tone-mapped preview; a writer (uncompressed, RLE, ZIPS, ZIP).
              PIZ / PXR24 / B44 / DWA give a clear message (the header and the embedded preview are still read)
  convert.py  one entry point for the rest of CarlEgid: the description of a file, the RGB(A) preview image,
              the bytes sent to a vision model (engine/llm/context_builder.encode_image), the browser preview
              (GET /api/files/{id}?preview=1) and the PNG given to ComfyUI by edit_image / upscale_image

Every reader treats the file as hostile: offsets and lengths are bounds-checked, decompression is capped at the
expected size, element counts and pixels are limited, nothing in a file is executed.
"""

from __future__ import annotations

import functools
import struct
import zlib
from pathlib import Path

PSD_SUFFIXES = frozenset({".psd", ".psb"})
RAW_SUFFIXES = frozenset({".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng", ".orf", ".raf", ".rw2",
                          ".pef"})
EXR_SUFFIXES = frozenset({".exr"})
HEIF_SUFFIXES = frozenset({".heic", ".heif", ".hif", ".avif"})
PHOTO_SUFFIXES = PSD_SUFFIXES | RAW_SUFFIXES | EXR_SUFFIXES | HEIF_SUFFIXES

# Media types registered for them (engine/storage/file_store.py), defined in engine/core/media_types.py
from engine.core.media_types import PHOTO_MIME_TYPES as PHOTO_MIME_TYPES  # noqa: E402


class PhotoError(ValueError):
    """A photo file that cannot be read (damaged, unsupported variant, too large): the message says why."""


# What a damaged or hostile file can make a parser raise beyond PhotoError (a field read past the end, an index
# out of range, a value of the wrong kind): the public entry points turn them into PhotoError
DAMAGE_ERRORS = (struct.error, IndexError, KeyError, TypeError, ValueError, zlib.error, EOFError, OverflowError)


def guarded(function):
    """Decorator of the readers' entry points: any parsing failure of a damaged file becomes a PhotoError."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PhotoError:
            raise
        except DAMAGE_ERRORS as exc:
            raise PhotoError(f"damaged or unsupported file ({type(exc).__name__}: {exc})") from exc
    return wrapper


def photo_family(path: Path | str) -> str | None:
    """"psd", "raw", "exr", "heif" or None, from the file name."""
    suffix = Path(path).suffix.lower()
    if suffix in PSD_SUFFIXES:
        return "psd"
    if suffix in RAW_SUFFIXES:
        return "raw"
    if suffix in EXR_SUFFIXES:
        return "exr"
    if suffix in HEIF_SUFFIXES:
        return "heif"
    return None


def is_photo_file(path: Path | str) -> bool:
    return photo_family(path) is not None
