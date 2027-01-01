"""
Graphics formats: SVG, layered raster files, fonts, palettes, icons, animations, multi-page TIFF, Lottie, Illustrator /
EPS and JPEG XL, read, written and previewed (standard library + Pillow + numpy; programs only when installed).

  raster.py     CarlEgid's own small vector painter (paths, transforms, fills with holes, strokes, text) on Pillow,
                supersampled: the fallback SVG rasterizer and the Lottie frame renderer
  svg.py        SVG reading (size, elements, text, layers, embedded images, scripts, external references),
                sanitising, create_svg's shape list -> SVG, PNG rendering through CarlEgid's headless browser
                (Playwright Chromium, JavaScript off, no network) or the built-in rasterizer
  layered.py    Krita .kra and OpenRaster .ora (zip: stack / maindoc XML + layers + mergedimage.png): read and write
  xcf.py        GIMP .xcf reader (layers, groups, masks; uncompressed, RLE and zlib tiles; 8 / 16 / 32-bit, half and
                float precision) composited by CarlEgid; the faithful export through GIMP when installed
  fonts.py      TrueType / OpenType / collections / WOFF (zlib) tables read in the engine (name, OS/2, head, maxp,
                post, cmap, fvar); WOFF2 decompressed by fontTools in the agent's Python; scripts covered; sample sheet
  palettes.py   Adobe .ase, Photoshop .aco, GIMP .gpl: read and write; swatch image
  icons.py      Windows .ico / .cur and Apple .icns: entries read, written from an image
  animation.py  GIF / APNG / animated WebP frames and timings, multi-page TIFF pages, contact sheets, GIF / APNG / WebP
                writing
  lottie.py     Lottie .json / .lottie (dotLottie zip): composition, layers, assets; shape layers drawn frame by frame
  vector.py     Adobe Illustrator .ai (the PDF inside, through pypdf + pdftoppm) and EPS / .ai of the PostScript era
                (Ghostscript when installed; the TIFF preview of a DOS EPS otherwise)
  formats.py    one entry point for the rest of CarlEgid: the description of a file, its one-line description, the
                preview image

Every reader treats the file as hostile: offsets and lengths are bounds-checked, decompression is capped, element,
layer and frame counts and pixels are limited, XML with entity declarations is refused, zip containers go through
the safe-archive checks, scripts are never run (an SVG is drawn with JavaScript off and no network), programs run
in the sandbox. The tool layer is engine/tools/media/graphics/ (create_svg, convert_graphic, inspect_graphic).
"""

from __future__ import annotations

import functools
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

SVG_SUFFIXES = frozenset({".svg", ".svgz"})
LAYERED_SUFFIXES = frozenset({".kra", ".ora", ".xcf"})
FONT_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2"})
PALETTE_SUFFIXES = frozenset({".ase", ".aco", ".gpl"})
ICON_SUFFIXES = frozenset({".ico", ".cur", ".icns"})
ANIMATION_SUFFIXES = frozenset({".gif", ".apng"})          # .png / .webp only when animated (looked up in the file)
TIFF_SUFFIXES = frozenset({".tif", ".tiff"})
LOTTIE_SUFFIXES = frozenset({".lottie"})                  # a Lottie .json is recognised by its content
VECTOR_SUFFIXES = frozenset({".ai", ".eps", ".epsf", ".epsi"})
JXL_SUFFIXES = frozenset({".jxl"})

FAMILY_SUFFIXES = {"svg": SVG_SUFFIXES, "layered": LAYERED_SUFFIXES, "font": FONT_SUFFIXES,
                   "palette": PALETTE_SUFFIXES, "icon": ICON_SUFFIXES, "animation": ANIMATION_SUFFIXES,
                   "tiff": TIFF_SUFFIXES, "lottie": LOTTIE_SUFFIXES, "vector": VECTOR_SUFFIXES, "jxl": JXL_SUFFIXES}
MAX_LOTTIE_SNIFF_BYTES = 64 * 1024 * 1024


class GraphicsError(ValueError):
    """A graphics file that cannot be read or written (damaged, unsupported variant, too large): the text says why."""


# What a damaged or hostile file can make a parser raise beyond GraphicsError: the entry points turn them into it
DAMAGE_ERRORS = (struct.error, IndexError, KeyError, TypeError, ValueError, zlib.error, EOFError, OverflowError,
                 AttributeError, UnicodeError, RecursionError)      # RecursionError: JSON / XML nested too deeply


def guarded(function):
    """Decorator of the readers' entry points: any parsing failure of a damaged file becomes a GraphicsError."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except GraphicsError:
            raise
        except DAMAGE_ERRORS as exc:
            raise GraphicsError(f"damaged or unsupported file ({type(exc).__name__}: {exc})") from exc
    return wrapper


@dataclass
class Limits:
    """Bounds applied to every file (graphics settings; the defaults until configure() runs)."""
    max_file_mb: int = 512
    max_megapixels: int = 120
    max_layers: int = 500
    max_frames: int = 1000
    max_elements: int = 500_000
    preview_px: int = 1600

    @property
    def max_bytes(self) -> int:
        return int(self.max_file_mb) * 1024 * 1024

    @property
    def max_pixels(self) -> int:
        return int(self.max_megapixels) * 1_000_000


_LIMITS = Limits()


def configure(settings) -> None:
    """Applies the `graphics` settings section (engine/core/settings/ GraphicsSettings)."""
    global _LIMITS
    if settings is None:
        return
    _LIMITS = Limits(**{k: getattr(settings, k) for k in Limits.__dataclass_fields__ if hasattr(settings, k)})


def limits() -> Limits:
    return _LIMITS


def check_size(path: Path, cap: int | None = None) -> int:
    """The file's size, GraphicsError beyond the limit."""
    size = Path(path).stat().st_size
    cap = cap or _LIMITS.max_bytes
    if size > cap:
        raise GraphicsError(f"file too large ({size:,} bytes; the limit is {cap:,})")
    return size


def check_pixels(width: int, height: int, what: str = "image") -> None:
    if width <= 0 or height <= 0:
        raise GraphicsError(f"{what} has no size ({width}x{height})")
    if width * height > _LIMITS.max_pixels:
        raise GraphicsError(f"{what} too large ({width}x{height} pixels; the limit is {_LIMITS.max_megapixels} MP)")


def _animated_png(path: Path) -> bool:
    """A PNG with an acTL chunk before its first IDAT (APNG)."""
    try:
        with open(path, "rb") as handle:
            if handle.read(8) != b"\x89PNG\r\n\x1a\n":
                return False
            for _ in range(64):
                head = handle.read(8)
                if len(head) < 8:
                    return False
                length, kind = struct.unpack(">I4s", head)
                if kind == b"acTL":
                    return True
                if kind == b"IDAT":
                    return False
                handle.seek(length + 4, 1)
    except OSError:
        return False
    return False


def _animated_webp(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
    except OSError:
        return False
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP" and head[12:16] == b"VP8X" and bool(head[20] & 0x02)


def _lottie_json(path: Path) -> bool:
    """A JSON file whose top object has the keys of a Lottie animation (v, fr, ip, op, layers)."""
    try:
        if path.stat().st_size > MAX_LOTTIE_SNIFF_BYTES:
            return False
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return False
    text = head.decode("utf-8", errors="ignore").lstrip("﻿ \t\r\n")
    if not text.startswith("{"):
        return False
    return all(f'"{key}"' in text for key in ("fr", "ip", "op")) and ('"layers"' in text or '"v"' in text)


def graphic_family(path: Path | str) -> str | None:
    """"svg", "layered", "font", "palette", "icon", "animation", "tiff", "lottie", "vector", "jxl" or None."""
    path = Path(path)
    suffix = path.suffix.lower()
    for family, suffixes in FAMILY_SUFFIXES.items():
        if suffix in suffixes:
            return family
    if suffix == ".png" and _animated_png(path):
        return "animation"
    if suffix == ".webp" and _animated_webp(path):
        return "animation"
    if suffix == ".json" and _lottie_json(path):
        return "lottie"
    return None


def is_graphic_file(path: Path | str) -> bool:
    return graphic_family(path) is not None
