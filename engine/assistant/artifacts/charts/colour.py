"""
Colour arithmetic of the chart checks, pure and fast (a chart is checked in well under a millisecond).

Conventions: sRGB colours are (r, g, b) tuples of 0-255 integers; linear light uses the sRGB transfer function of
IEC 61966-2-1; OKLab / OKLCH follow Björn Ottosson (2020); Delta E is the Euclidean OKLab distance x 100 (the scale of
the categorical-palette method: about 2 = just noticeable, 8 = told apart at a glance). Colour-vision deficiency:
the Machado, Oliveira, Fernandes (2009) matrices at severity 1.0, applied in linear RGB.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache

MACHADO = {
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602),
                   (0.004733, 0.691367, 0.303900)),
}
DEFICIENCIES = tuple(MACHADO)

_HEX = re.compile(r"^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$")
_FUNCTION = re.compile(r"^(rgba?|hsla?)\(\s*([^)]*)\)$")
_LINEAR = tuple((c / 255) / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in range(256))


class ColourError(ValueError):
    """A value that is not a colour this module reads (the text says which forms are read)."""


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _channel(text: str, scale: float) -> float:
    text = text.strip()
    return float(text[:-1]) / 100 * scale if text.endswith("%") else float(text)


@lru_cache(maxsize=1024)
def parse(value: str) -> tuple[int, int, int, float]:
    """#rgb / #rgba / #rrggbb / #rrggbbaa / rgb() / rgba() / hsl() / hsla() / a CSS colour name -> (r, g, b, alpha)."""
    text = str(value).strip().lower()
    match = _HEX.match(text)
    if match:
        digits = match.group(1)
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits)
        alpha = int(digits[6:8], 16) / 255 if len(digits) == 8 else 1.0
        return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16), alpha
    match = _FUNCTION.match(text)
    try:
        if match:
            parts = [part for part in re.split(r"[\s,/]+", match.group(2)) if part]
            if len(parts) not in (3, 4):
                raise ValueError
            alpha = max(0.0, min(1.0, _channel(parts[3], 1.0))) if len(parts) == 4 else 1.0
            if match.group(1).startswith("rgb"):
                r, g, b = (max(0, min(255, round(_channel(part, 255)))) for part in parts[:3])
                return r, g, b, alpha
            hue = float(parts[0].removesuffix("deg"))
            return (*from_hsl(hue, _channel(parts[1], 1.0), _channel(parts[2], 1.0)), alpha)
    except ValueError:
        raise ColourError(f"{value!r} is not a colour (#rrggbb, rgb(), hsl() or a CSS name)") from None
    return (*_named(text, value), 1.0)


def _named(text: str, value) -> tuple[int, int, int]:
    from PIL import ImageColor                      # the CSS names: only when a name is given

    if not re.fullmatch(r"[a-z]{3,24}", text):
        raise ColourError(f"{value!r} is not a colour (#rrggbb, rgb(), hsl() or a CSS name)")
    try:
        return ImageColor.getrgb(text)[:3]
    except ValueError:
        raise ColourError(f"{value!r} is not a colour (#rrggbb, rgb(), hsl() or a CSS name)") from None


def from_hsl(hue: float, saturation: float, lightness: float) -> tuple[int, int, int]:
    import colorsys

    r, g, b = colorsys.hls_to_rgb((hue % 360) / 360, max(0.0, min(1.0, lightness)), max(0.0, min(1.0, saturation)))
    return round(r * 255), round(g * 255), round(b * 255)


def rgb(value) -> tuple[int, int, int]:
    """An opaque sRGB triple: a parsed colour, or a colour text (its alpha ignored: see over())."""
    return tuple(value[:3]) if isinstance(value, tuple) else parse(value)[:3]


def over(value: str, background: str) -> tuple[int, int, int]:
    """The colour as seen on the background (alpha composited in sRGB, as browsers paint it)."""
    r, g, b, alpha = parse(value)
    if alpha >= 1.0:
        return r, g, b
    back = rgb(background)
    return tuple(round(c * alpha + d * (1 - alpha)) for c, d in zip((r, g, b), back))


def hex_of(colour) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, round(c))) for c in colour[:3]))


# --------------------------------------------------------------------------- #
# WCAG contrast
# --------------------------------------------------------------------------- #

def linear(colour) -> tuple[float, float, float]:
    return _LINEAR[colour[0]], _LINEAR[colour[1]], _LINEAR[colour[2]]


def luminance(colour) -> float:
    """WCAG 2.x relative luminance of an sRGB triple."""
    r, g, b = linear(colour)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first, second) -> float:
    a, b = luminance(first), luminance(second)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def mix(first, second, share: float) -> tuple[int, int, int]:
    """CSS color-mix(in srgb, first (1 - share), second share): interpolated in gamma-encoded sRGB."""
    return tuple(round(a + (b - a) * share) for a, b in zip(first, second))


# --------------------------------------------------------------------------- #
# OKLab / OKLCH and colour-vision deficiency
# --------------------------------------------------------------------------- #

def oklab_linear(r: float, g: float, b: float) -> tuple[float, float, float]:
    r, g, b = (min(1.0, max(0.0, v)) for v in (r, g, b))
    long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    medium = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    short = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
            1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
            0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short)


def oklab(colour) -> tuple[float, float, float]:
    return oklab_linear(*linear(colour))


def oklch(colour) -> tuple[float, float, float]:
    """(lightness 0-1, chroma, hue in degrees)."""
    lightness, a, b = oklab(colour)
    return lightness, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360


def _encode(value: float) -> int:
    value = max(0.0, min(1.0, value))
    return round(255 * (12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055))


def from_oklch(lightness: float, chroma: float, hue: float) -> tuple[int, int, int]:
    """The sRGB colour of an OKLCH point; outside the gamut its chroma is lowered (hue and lightness kept)."""
    angle = math.radians(hue)
    while True:
        a, b = chroma * math.cos(angle), chroma * math.sin(angle)
        long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
        medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
        short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
        r = 4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short
        g = -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short
        blue = -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short
        if chroma <= 0 or all(-1e-4 <= v <= 1 + 1e-4 for v in (r, g, blue)):
            return _encode(r), _encode(g), _encode(blue)
        chroma = max(0.0, chroma - 0.002)


def simulate(colour, deficiency: str) -> tuple[float, float, float]:
    """The OKLab of the colour as seen with the deficiency (Machado 2009, severity 1.0)."""
    lin = linear(colour)
    rows = MACHADO[deficiency]
    return oklab_linear(*(row[0] * lin[0] + row[1] * lin[1] + row[2] * lin[2] for row in rows))


def delta_e(first: tuple[float, float, float], second: tuple[float, float, float]) -> float:
    """OKLab distance x 100 of two OKLab points."""
    return 100 * math.dist(first, second)


def hue_family(colour) -> str:
    """"red", "green" or "" (any other hue, or a grey): the two families a red / green encoding is made of."""
    _, chroma, hue = oklch(colour)
    if chroma < 0.06:
        return ""
    if 10 <= hue < 38:                  # crimson to red-orange (pinks and magentas sit below 10, oranges above 38)
        return "red"
    return "green" if 115 <= hue < 160 else ""
