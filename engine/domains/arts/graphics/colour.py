"""
Colour computations: spaces, WCAG contrast, CIEDE2000, harmonies, tints and shades, colour-vision deficiency.

Conventions: colours are sRGB triples of 0-255 integers; linear RGB and XYZ use the sRGB primaries and the D65 white
(IEC 61966-2-1); CIE Lab uses D65 (the reference white of sRGB, no adaptation); OKLab follows Björn Ottosson (2020).

- WCAG 2.x contrast ratio = (L1 + 0.05) / (L2 + 0.05) of the relative luminances; thresholds of WCAG 2.2: text AA
  4.5:1 (large text 3:1), AAA 7:1 (large 4.5:1), non-text UI components and graphics 3:1 (SC 1.4.11).
- CIEDE2000 (Sharma, Wu, Dalal 2005): about 1 = just noticeable, 2-3 = noticeable side by side, above 5 = a
  different colour. Brand checks use a tolerance the user can change.
- CMYK here is the device-independent NAIVE formula (no ink, no paper, no dot gain): good to show the idea, never a
  print value. Print values come from an ICC profile (printing.py) or the printer's own proof.
- Colour-vision deficiency: Machado, Oliveira, Fernandes (2009) matrices at severity 1.0, applied in linear RGB;
  achromatopsia is the luminance alone.
- Pantone and other spot-colour libraries are proprietary: nothing here names or reproduces them.
"""

from __future__ import annotations

import colorsys
import math

from engine.domains.arts.graphics import DesignError

WCAG_LEVELS = {"AA": 4.5, "AA large": 3.0, "AAA": 7.0, "AAA large": 4.5, "UI / graphics": 3.0}
WHITE_D65 = (0.95047, 1.0, 1.08883)
MACHADO = {
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}
DEFICIENCIES = tuple(MACHADO) + ("achromatopsia",)
HARMONIES = {"complementary": (0, 180), "analogous": (0, -30, 30), "triadic": (0, 120, 240),
             "split-complementary": (0, 150, 210), "tetradic": (0, 60, 180, 240), "square": (0, 90, 180, 270)}
MAX_COLOURS = 64


def parse(value) -> tuple[int, int, int]:
    """#rgb / #rrggbb / [r, g, b] / rgb(...) / a CSS colour name -> (r, g, b)."""
    from engine.formats.graphics import GraphicsError
    from engine.formats.graphics.palettes import parse_colour

    try:
        return parse_colour(value)
    except GraphicsError as exc:
        raise DesignError(str(exc)) from None


def hex_of(rgb) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(round(c)) for c in rgb))


def _clamp255(value: float) -> int:
    return max(0, min(255, int(round(value))))


# --------------------------------------------------------------------------- #
# Spaces
# --------------------------------------------------------------------------- #

def to_linear(channel: float) -> float:
    """One sRGB channel 0-255 -> linear light 0-1."""
    c = channel / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def from_linear(value: float) -> int:
    value = max(0.0, min(1.0, value))
    c = 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055
    return _clamp255(255 * c)


def linear_rgb(rgb) -> tuple[float, float, float]:
    return tuple(to_linear(c) for c in rgb)


def relative_luminance(rgb) -> float:
    r, g, b = linear_rgb(rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def xyz(rgb) -> tuple[float, float, float]:
    r, g, b = linear_rgb(rgb)
    return (0.4124564 * r + 0.3575761 * g + 0.1804375 * b, 0.2126729 * r + 0.7151522 * g + 0.0721750 * b,
            0.0193339 * r + 0.1191920 * g + 0.9503041 * b)


def lab(rgb) -> tuple[float, float, float]:
    """CIE L*a*b* (D65)."""
    def f(t):
        return t ** (1 / 3) if t > (6 / 29) ** 3 else t / (3 * (6 / 29) ** 2) + 4 / 29

    x, y, z = (value / white for value, white in zip(xyz(rgb), WHITE_D65))
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def oklab(rgb) -> tuple[float, float, float]:
    r, g, b = linear_rgb(rgb)
    long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    medium = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    short = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
            1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
            0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short)


def oklch(rgb) -> tuple[float, float, float]:
    lightness, a, b = oklab(rgb)
    return lightness, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360


def hsl(rgb) -> tuple[float, float, float]:
    """(hue degrees, saturation %, lightness %)."""
    h, light, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    return h * 360, s * 100, light * 100


def from_hsl(hue: float, saturation: float, lightness: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hls_to_rgb((hue % 360) / 360, max(0, min(100, lightness)) / 100,
                                  max(0, min(100, saturation)) / 100)
    return _clamp255(r * 255), _clamp255(g * 255), _clamp255(b * 255)


def naive_cmyk(rgb) -> tuple[float, float, float, float]:
    """Percentages of the naive (not colour-managed) RGB -> CMYK formula."""
    r, g, b = (c / 255 for c in rgb)
    k = 1 - max(r, g, b)
    if k >= 1:
        return 0.0, 0.0, 0.0, 100.0
    return tuple(round(100 * v, 1) for v in ((1 - r - k) / (1 - k), (1 - g - k) / (1 - k), (1 - b - k) / (1 - k), k))


def describe(rgb) -> dict:
    """Every representation of one colour, rounded for reading."""
    h, s, light = hsl(rgb)
    lab_values = lab(rgb)
    ok = oklch(rgb)
    return {"hex": hex_of(rgb), "rgb": list(rgb), "hsl": [round(h, 1), round(s, 1), round(light, 1)],
            "lab_d65": [round(v, 2) for v in lab_values], "oklch": [round(ok[0], 4), round(ok[1], 4), round(ok[2], 1)],
            "cmyk_naive_percent": list(naive_cmyk(rgb)), "relative_luminance": round(relative_luminance(rgb), 4),
            "contrast_on_white": round(contrast_ratio(rgb, (255, 255, 255)), 2),
            "contrast_on_black": round(contrast_ratio(rgb, (0, 0, 0)), 2)}


# --------------------------------------------------------------------------- #
# Contrast and differences
# --------------------------------------------------------------------------- #

def contrast_ratio(first, second) -> float:
    a, b = relative_luminance(first), relative_luminance(second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def wcag(ratio: float) -> dict[str, bool]:
    """Which WCAG 2.2 thresholds a contrast ratio passes (compared on the exact ratio, never the rounded one)."""
    return {level: ratio >= threshold for level, threshold in WCAG_LEVELS.items()}


def contrast_report(foreground, background) -> dict:
    ratio = contrast_ratio(foreground, background)
    return {"foreground": hex_of(foreground), "background": hex_of(background), "ratio": round(ratio, 2),
            "passes": wcag(ratio)}


def contrast_matrix(colours: list) -> list[dict]:
    """Every pair of a palette (each unordered pair once), best contrast first."""
    pairs = []
    for i, first in enumerate(colours):
        for second in colours[i + 1:]:
            pairs.append(contrast_report(first, second))
    return sorted(pairs, key=lambda item: -item["ratio"])


def delta_e_2000(first, second) -> float:
    """CIEDE2000 between two sRGB colours."""
    return delta_e_lab(lab(first), lab(second))


def delta_e_lab(first, second) -> float:
    """CIEDE2000 between two CIE Lab colours (kL = kC = kH = 1)."""
    l1, a1, b1 = first
    l2, a2, b2 = second
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    c_mean = (c1 + c2) / 2
    g = 0.5 * (1 - math.sqrt(c_mean ** 7 / (c_mean ** 7 + 25 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if c1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if c2p else 0.0
    dl, dc = l2 - l1, c2p - c1p
    if c1p * c2p == 0:
        dh = 0.0
    elif abs(h2p - h1p) <= 180:
        dh = h2p - h1p
    else:
        dh = h2p - h1p - 360 if h2p > h1p else h2p - h1p + 360
    dh_big = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dh / 2))
    l_mean, cp_mean = (l1 + l2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        h_mean = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        h_mean = (h1p + h2p) / 2
    else:
        h_mean = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(h_mean - 30)) + 0.24 * math.cos(math.radians(2 * h_mean))
         + 0.32 * math.cos(math.radians(3 * h_mean + 6)) - 0.20 * math.cos(math.radians(4 * h_mean - 63)))
    d_theta = 30 * math.exp(-(((h_mean - 275) / 25) ** 2))
    r_c = 2 * math.sqrt(cp_mean ** 7 / (cp_mean ** 7 + 25 ** 7))
    s_l = 1 + 0.015 * (l_mean - 50) ** 2 / math.sqrt(20 + (l_mean - 50) ** 2)
    s_c = 1 + 0.045 * cp_mean
    s_h = 1 + 0.015 * cp_mean * t
    r_t = -math.sin(math.radians(2 * d_theta)) * r_c
    return math.sqrt((dl / s_l) ** 2 + (dc / s_c) ** 2 + (dh_big / s_h) ** 2 + r_t * (dc / s_c) * (dh_big / s_h))


def nearest(colour, palette: list) -> tuple[int, float]:
    """(index in the palette, CIEDE2000) of the closest palette colour."""
    if not palette:
        raise DesignError("an empty palette")
    distances = [delta_e_2000(colour, reference) for reference in palette]
    index = min(range(len(distances)), key=distances.__getitem__)
    return index, distances[index]


# --------------------------------------------------------------------------- #
# Harmonies, tints and shades
# --------------------------------------------------------------------------- #

def harmony(base, kind: str) -> list[tuple[int, int, int]]:
    """Hue rotations in HSL (the colour wheel of screen design tools), saturation and lightness kept."""
    if kind not in HARMONIES:
        raise DesignError(f"harmony: one of {', '.join(HARMONIES)}")
    h, s, light = hsl(base)
    return [from_hsl(h + offset, s, light) for offset in HARMONIES[kind]]


def mix(first, second, ratio: float) -> tuple[int, int, int]:
    """Mixed in linear light (how light really adds up), ratio 0 = first, 1 = second."""
    a, b = linear_rgb(first), linear_rgb(second)
    return tuple(from_linear(x + (y - x) * ratio) for x, y in zip(a, b))


def tints_and_shades(base, steps: int = 4) -> dict[str, list[tuple[int, int, int]]]:
    """`steps` tints (towards white) and shades (towards black) at even OKLab lightness steps."""
    steps = max(1, min(12, int(steps)))
    tints, shades = [], []
    for index in range(1, steps + 1):
        tints.append(_towards(base, (255, 255, 255), index / (steps + 1)))
        shades.append(_towards(base, (0, 0, 0), index / (steps + 1)))
    return {"tints": tints, "shades": shades}


def _towards(base, target, share: float) -> tuple[int, int, int]:
    """The colour whose OKLab lightness is `share` of the way to the target's, found by bisection of the mix."""
    start, goal = oklab(base)[0], oklab(target)[0]
    wanted = start + (goal - start) * share
    low, high = 0.0, 1.0
    for _ in range(30):
        middle = (low + high) / 2
        value = oklab(mix(base, target, middle))[0]
        if (value < wanted) == (goal > start):
            low = middle
        else:
            high = middle
    return mix(base, target, (low + high) / 2)


# --------------------------------------------------------------------------- #
# Colour-vision deficiency
# --------------------------------------------------------------------------- #

def simulate(rgb, deficiency: str) -> tuple[int, int, int]:
    if deficiency == "achromatopsia":
        grey = from_linear(relative_luminance(rgb))
        return grey, grey, grey
    if deficiency not in MACHADO:
        raise DesignError(f"deficiency: one of {', '.join(DEFICIENCIES)}")
    linear = linear_rgb(rgb)
    return tuple(from_linear(sum(m * c for m, c in zip(row, linear))) for row in MACHADO[deficiency])


def simulate_image(image, deficiency: str):
    """The picture as seen with the deficiency (same Machado matrices, applied per pixel with numpy)."""
    import numpy as np
    from PIL import Image

    rgba = image.convert("RGBA")
    array = np.asarray(rgba, dtype=np.float64)
    rgb = array[..., :3] / 255.0
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    if deficiency == "achromatopsia":
        luminance = linear @ np.array([0.2126, 0.7152, 0.0722])
        out = np.repeat(luminance[..., None], 3, axis=-1)
    elif deficiency in MACHADO:
        out = linear @ np.array(MACHADO[deficiency]).T
    else:
        raise DesignError(f"deficiency: one of {', '.join(DEFICIENCIES)}")
    out = np.clip(out, 0.0, 1.0)
    encoded = np.where(out <= 0.0031308, 12.92 * out, 1.055 * out ** (1 / 2.4) - 0.055)
    result = np.concatenate([np.round(encoded * 255), array[..., 3:]], axis=-1).astype(np.uint8)
    return Image.fromarray(result, "RGBA")


def confusions(colours: list, threshold: float = 10.0) -> list[dict]:
    """
    Pairs of a palette that stay distinct for normal vision but become hard to tell apart with a deficiency:
    CIEDE2000 of the simulated pair below `threshold` while the original pair is at least 1.5 times as far apart.
    """
    found = []
    for i, first in enumerate(colours):
        for j in range(i + 1, len(colours)):
            second = colours[j]
            original = delta_e_2000(first, second)
            for deficiency in DEFICIENCIES:
                seen = delta_e_2000(simulate(first, deficiency), simulate(second, deficiency))
                if seen < threshold and original >= 1.5 * seen:
                    found.append({"colours": [hex_of(first), hex_of(second)], "deficiency": deficiency,
                                  "delta_e_seen": round(seen, 2), "delta_e_normal": round(original, 2)})
    return found
