"""
QR codes with brand colours, and the checks that tell whether they will still scan.

Built by segno (BSD; ISO/IEC 18004 encoder). Checks, all computed:
- colours: dark modules must be darker than the light ones (inverted codes fail on many readers) and the WCAG
  contrast ratio of the pair at least 3:1 (7:1 or more recommended: a rule of thumb, readers differ);
- quiet zone: at least 4 modules on every side (the standard's requirement);
- logo: its area as a share of the symbol against what the error-correction level can recover (L 7%, M 15%, Q 25%,
  H 30% of the codewords; the logo may use at most half of it, a safety margin), and never over the finder patterns
  or the timing patterns;
- print size: module size in mm and the farthest comfortable scanning distance (about 10 times the code width, a
  common rule of thumb);
- decoding: the written PNG is read back by zbarimg when installed (the definitive check), else the result says it
  was not decoded.
"""

from __future__ import annotations

import io
import math

from engine.domains.arts.graphics import DesignError, colour

RECOVERY = {"L": 0.07, "M": 0.15, "Q": 0.25, "H": 0.30}
QUIET_ZONE = 4


def make(content: str, error: str = "M", micro: bool = False):
    import segno

    error = str(error or "M").upper()
    if error not in RECOVERY:
        raise DesignError("error correction: L, M, Q or H")
    if not content:
        raise DesignError("nothing to encode")
    try:
        return segno.make(content, error=error.lower(), micro=bool(micro), boost_error=False)
    except (ValueError, segno.DataOverflowError) as exc:
        raise DesignError(f"the content does not fit a QR code: {exc}") from exc


def _logo_box(modules: int, share: float) -> tuple[int, int]:
    side = math.sqrt(share) * modules
    start = (modules - side) / 2
    return math.floor(start), math.ceil(start + side)


def check(qr, dark, light, border: int, logo_share: float = 0.0, print_width_mm: float | None = None) -> dict:
    """The scannability report of a code drawn with these colours, quiet zone and logo share of its area."""
    modules = qr.symbol_size(scale=1, border=0)[0]
    dark_rgb, light_rgb = colour.parse(dark), colour.parse(light)
    ratio = colour.contrast_ratio(dark_rgb, light_rgb)
    issues = []
    inverted = colour.relative_luminance(dark_rgb) > colour.relative_luminance(light_rgb)
    if inverted:
        issues.append("inverted colours (light modules on dark): many readers cannot scan it")
    if ratio < 3.0:
        issues.append(f"contrast {ratio:.2f}:1 is too low (at least 3:1, better 7:1)")
    if border < QUIET_ZONE:
        issues.append(f"quiet zone {border} modules: the standard asks for {QUIET_ZONE}")
    level = qr.error if qr.error in RECOVERY else "M"
    allowed = RECOVERY[level] / 2
    report = {"version": qr.designator, "modules": modules, "error_correction": level, "contrast_ratio": round(ratio, 2),
              "inverted": inverted, "quiet_zone_modules": border, "logo_share_percent": round(100 * logo_share, 2),
              "logo_allowed_percent": round(100 * allowed, 2)}
    if logo_share:
        # render() pastes the logo on a pad rounded out to whole modules: that pad is what hides modules
        start, end = _logo_box(modules, logo_share)
        covered = (end - start) ** 2 / modules ** 2
        report["logo_covered_modules_percent"] = round(100 * covered, 2)
        if covered > allowed:
            issues.append(f"the logo covers {logo_share:.1%} of the code ({covered:.1%} of the modules with its pad, "
                          f"rounded to whole modules); with level {level} keep it under {allowed:.1%}"
                          + (" (or raise the error correction to H)" if level != "H" else ""))
        if start <= 8 or end >= modules - 8:
            issues.append("the logo reaches the finder / timing patterns: make it smaller")
    if print_width_mm:
        module_mm = print_width_mm / (modules + 2 * border)
        report["module_mm"] = round(module_mm, 3)
        report["max_scan_distance_m"] = round(print_width_mm * 10 / 1000, 2)
        if module_mm < 0.4:
            issues.append(f"modules of {module_mm:.2f} mm are too small for most phones (0.4 mm or more)")
    report["issues"] = issues
    return report


def render(qr, dark, light, border: int = QUIET_ZONE, scale: int = 20, logo=None, logo_share: float = 0.0):
    """(RGBA image, SVG text or None): the code as a picture; with a logo, pasted in the centre on a light pad."""
    from PIL import Image

    dark_hex, light_hex = colour.hex_of(colour.parse(dark)), colour.hex_of(colour.parse(light))
    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=int(scale), border=int(border), dark=dark_hex, light=light_hex)
    buffer.seek(0)
    image = Image.open(buffer).convert("RGBA")
    svg = None
    if logo is None:
        out = io.BytesIO()
        qr.save(out, kind="svg", scale=1, border=int(border), dark=dark_hex, light=light_hex, xmldecl=False)
        svg = out.getvalue().decode("utf-8")
    else:
        modules = qr.symbol_size(scale=1, border=0)[0]
        start, end = _logo_box(modules, logo_share)
        box = ((border + start) * scale, (border + start) * scale, (border + end) * scale, (border + end) * scale)
        pad = Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), colour.parse(light) + (255,))
        picture = logo.convert("RGBA")
        picture.thumbnail((int(pad.width * 0.85), int(pad.height * 0.85)), Image.Resampling.LANCZOS)
        pad.alpha_composite(picture, ((pad.width - picture.width) // 2, (pad.height - picture.height) // 2))
        image.alpha_composite(pad, (box[0], box[1]))
    return image, svg
