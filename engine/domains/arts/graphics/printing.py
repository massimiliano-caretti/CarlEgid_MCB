"""
Print-ready files and screen-printing separations.

print_ready(): the artwork at the trim size plus the bleed on every side, at the print resolution, optionally with
crop marks in a slug around the bleed (registration black, 0.25 pt, starting 2 mm outside the bleed so they never
print on the piece), converted to CMYK through an ICC profile (Little CMS, via Pillow ImageCms: the profile the
printer gives, else one found on this computer, else the naive formula, said in the notes), saved as a TIFF and a PDF
whose TrimBox and BleedBox are set (pypdf), so the printer's RIP knows the finished size. PDF/X-3 through Ghostscript
when installed (its PDFX_def.ps with the chosen profile as the output intent).

Bleed of the artwork:
- cover:  the artwork is scaled to cover the trim + bleed (keep important content inside the safe margin);
- mirror: the artwork covers the trim exactly and the bleed is made by mirroring its edges;
- none:   the artwork already includes the bleed (it is scaled to the trim + bleed size).

separations(): a picture reduced to N inks (the colours given, or the N dominant ones), each pixel assigned to the
nearest ink in CIE Lab, one positive film per ink (black = ink) and the coverage of each ink; the substrate colour
(the garment) is left without ink. Halftoning of gradients is the RIP's job and is not done here.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import tempfile
from pathlib import Path

from engine.domains.arts.graphics import DesignError, colour, sizes

BLEED_MODES = ("cover", "mirror", "none")
MARK_GAP_MM = 2.0
MARK_LENGTH_MM = 5.0
SLUG_MM = 9.0
GS_TIMEOUT_S = 300
PROFILE_PATTERNS = {
    "linux": ("/usr/share/color/icc/**/*FOGRA39*.icc", "/usr/share/color/icc/**/*ISOcoated*.icc",
              "/usr/share/color/icc/**/*GRACoL*.icc", "/usr/share/color/icc/**/*SWOP*.icc",
              "~/.local/share/icc/*FOGRA39*.icc", "~/.color/icc/*FOGRA39*.icc",
              "/usr/share/color/icc/ghostscript/default_cmyk.icc", "/usr/share/ghostscript/*/iccprofiles/default_cmyk.icc"),
    "windows": ("C:/Windows/System32/spool/drivers/color/*FOGRA39*.icc", "C:/Windows/System32/spool/drivers/color/*ISO*Coated*.icc",
                "C:/Windows/System32/spool/drivers/color/*CMYK*.icc", "C:/Program Files/gs/*/iccprofiles/default_cmyk.icc"),
    "macos": ("~/Library/ColorSync/Profiles/*FOGRA39*.icc", "/Library/ColorSync/Profiles/*FOGRA39*.icc",
              "/Library/ColorSync/Profiles/*.icc", "/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc",
              "/opt/homebrew/share/ghostscript/*/iccprofiles/default_cmyk.icc"),
}


def find_cmyk_profile(os_name: str) -> Path | None:
    """A CMYK output profile installed on this computer (FOGRA39 / ISO Coated first), or None."""
    from PIL import ImageCms

    for pattern in PROFILE_PATTERNS.get(os_name, ()):
        for found in sorted(glob.glob(os.path.expanduser(pattern), recursive=True)):
            try:
                if ImageCms.getProfileInfo(found) is not None and \
                        ImageCms.ImageCmsProfile(found).profile.xcolor_space.strip() == "CMYK":
                    return Path(found)
            except (OSError, ValueError, AttributeError, ImageCms.PyCMSError):
                continue
    return None


def profile_name(path: Path) -> str:
    from PIL import ImageCms

    try:
        return ImageCms.getProfileDescription(str(path)).strip() or Path(path).stem
    except (OSError, ImageCms.PyCMSError):
        return Path(path).stem


def to_cmyk(image, profile: Path | None, intent: str = "relative"):
    """(CMYK image, note): colour-managed from sRGB to the profile, or the naive formula without one."""
    from PIL import Image, ImageCms

    rgba = image.convert("RGBA")
    flat = Image.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    if profile is None:
        return flat.convert("CMYK"), ("NOT colour-managed: no CMYK ICC profile was given or found, the naive formula "
                                      "was used; ask the printer for their profile (e.g. FOGRA39 / ISO Coated v2)")
    intents = {"perceptual": ImageCms.Intent.PERCEPTUAL, "relative": ImageCms.Intent.RELATIVE_COLORIMETRIC,
               "saturation": ImageCms.Intent.SATURATION, "absolute": ImageCms.Intent.ABSOLUTE_COLORIMETRIC}
    try:
        converted = ImageCms.profileToProfile(flat, ImageCms.createProfile("sRGB"), str(profile), outputMode="CMYK",
                                              renderingIntent=intents.get(intent, ImageCms.Intent.RELATIVE_COLORIMETRIC),
                                              flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
    except (ImageCms.PyCMSError, OSError) as exc:
        raise DesignError(f"the ICC conversion failed: {exc}") from exc
    kind = f"{intent} colorimetric intent, black point compensation" if intent in ("relative", "absolute") else \
        f"{intent} intent"
    return converted, f"converted from sRGB to {profile_name(profile)} ({kind})"


def _mirror_bleed(art, bleed_px: int):
    from PIL import Image, ImageOps

    width, height = art.size
    canvas = Image.new(art.mode, (width + 2 * bleed_px, height + 2 * bleed_px))
    canvas.paste(art, (bleed_px, bleed_px))
    if bleed_px <= 0:
        return canvas
    b = min(bleed_px, width, height)
    left, right = ImageOps.mirror(art.crop((0, 0, b, height))), ImageOps.mirror(art.crop((width - b, 0, width, height)))
    canvas.paste(left.resize((bleed_px, height)), (0, bleed_px))
    canvas.paste(right.resize((bleed_px, height)), (bleed_px + width, bleed_px))
    top = ImageOps.flip(canvas.crop((0, bleed_px, canvas.width, bleed_px + b)))
    bottom = ImageOps.flip(canvas.crop((0, bleed_px + height - b, canvas.width, bleed_px + height)))
    canvas.paste(top.resize((canvas.width, bleed_px)), (0, 0))
    canvas.paste(bottom.resize((canvas.width, bleed_px)), (0, bleed_px + height))
    return canvas


def compose(art, trim_mm: tuple[float, float], bleed_mm: float, ppi: float, bleed_mode: str = "cover",
            crop_marks: bool = True):
    """(RGBA page image, geometry in px and mm): the artwork with bleed, crop marks in the slug."""
    from PIL import Image, ImageDraw

    from engine.domains.arts.graphics.layout import fit

    if bleed_mode not in BLEED_MODES:
        raise DesignError(f"bleed_mode: one of {', '.join(BLEED_MODES)}")
    width_mm, height_mm = trim_mm
    if width_mm <= 0 or height_mm <= 0 or bleed_mm < 0 or not 50 <= ppi <= 2400:
        raise DesignError("trim size positive, bleed 0 or more, ppi 50-2400")
    trim_px = (sizes.mm_to_px(width_mm, ppi), sizes.mm_to_px(height_mm, ppi))
    bleed_px = sizes.mm_to_px(bleed_mm, ppi) if bleed_mm else 0
    full = (trim_px[0] + 2 * bleed_px, trim_px[1] + 2 * bleed_px)
    if full[0] * full[1] > 400_000_000:
        raise DesignError("the page would exceed 400 megapixels: lower the ppi (large formats are seen from afar)")
    if bleed_mode == "mirror":
        piece = _mirror_bleed(fit(art, *trim_px, mode="cover", background=(255, 255, 255)), bleed_px)
    else:
        piece = fit(art, *full, mode="cover", background=(255, 255, 255))
    slug_px = sizes.mm_to_px(SLUG_MM, ppi) if crop_marks else 0
    page = Image.new("RGBA", (full[0] + 2 * slug_px, full[1] + 2 * slug_px), (255, 255, 255, 255))
    page.alpha_composite(piece, (slug_px, slug_px))
    if crop_marks:
        draw = ImageDraw.Draw(page)
        line = max(1, round(0.25 / 72 * ppi))
        gap = bleed_px + sizes.mm_to_px(MARK_GAP_MM, ppi)
        length = sizes.mm_to_px(MARK_LENGTH_MM, ppi)
        x0, y0 = slug_px + bleed_px, slug_px + bleed_px                     # trim corners
        x1, y1 = x0 + trim_px[0], y0 + trim_px[1]
        for x in (x0, x1):
            for y, sign in ((y0, -1), (y1, 1)):
                draw.line([(x, y + sign * gap), (x, y + sign * (gap + length))], fill=(0, 0, 0, 255), width=line)
        for y in (y0, y1):
            for x, sign in ((x0, -1), (x1, 1)):
                draw.line([(x + sign * gap, y), (x + sign * (gap + length), y)], fill=(0, 0, 0, 255), width=line)
    to_mm = 25.4 / ppi
    geometry = {"ppi": ppi, "trim_px": list(trim_px), "bleed_px": bleed_px, "slug_px": slug_px,
                "page_px": list(page.size), "page_mm": [round(page.width * to_mm, 2), round(page.height * to_mm, 2)],
                "trim_mm": [width_mm, height_mm], "bleed_mm": bleed_mm, "crop_marks": crop_marks,
                "bleed_mode": bleed_mode}
    return page, geometry


def set_boxes(pdf_path: Path, geometry: dict) -> None:
    """TrimBox and BleedBox of every page from the geometry (points)."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject

    reader = PdfReader(str(pdf_path))
    writer = PdfWriter(clone_from=reader)
    point = 72 / geometry["ppi"]
    mm = 72 / 25.4                                   # the boxes are exact millimetres (pixels are rounded up)
    slug, bleed = geometry["slug_px"] * point, geometry["bleed_mm"] * mm
    trim_w, trim_h = geometry["trim_mm"][0] * mm, geometry["trim_mm"][1] * mm
    for page in writer.pages:
        page.bleedbox = RectangleObject([slug, slug, slug + trim_w + 2 * bleed, slug + trim_h + 2 * bleed])
        page.trimbox = RectangleObject([slug + bleed, slug + bleed, slug + bleed + trim_w, slug + bleed + trim_h])
    temporary = pdf_path.with_suffix(".boxes.pdf")
    with open(temporary, "wb") as handle:
        writer.write(handle)
    temporary.replace(pdf_path)


def write_pdf(image, target: Path, geometry: dict, title: str = "") -> Path:
    image.save(target, "PDF", resolution=float(geometry["ppi"]), title=title or target.stem)
    set_boxes(target, geometry)
    return target


def pdfx_definition(template: str, profile: Path, title: str) -> str:
    """Ghostscript's PDFX_def.ps with the output profile, its name and the document title filled in."""
    def ps_string(text: str) -> str:
        return "(" + re.sub(r"([()\\])", r"\\\1", text) + ")"

    name = profile_name(profile)
    identifier = "FOGRA39" if "fogra39" in name.lower() or "fogra39" in profile.name.lower() else name
    text = re.sub(r"/ICCProfile \([^)]*\) def", lambda _m: f"/ICCProfile {ps_string(str(profile))} def", template)
    text = re.sub(r"/Title \([^)]*\)", lambda _m: f"/Title {ps_string(title or 'Print file')}", text)
    text = re.sub(r"/OutputConditionIdentifier \([^)]*\)",
                  lambda _m: f"/OutputConditionIdentifier {ps_string(identifier)}", text)
    text = re.sub(r"/Info \([^)]*\)", lambda _m: f"/Info {ps_string(name)}", text)
    if "/ICCProfile" not in text:
        raise DesignError("Ghostscript's PDFX_def.ps has an unexpected layout")
    return text


def find_pdfx_template(gs_program: str) -> Path | None:
    roots = [Path(gs_program).resolve().parent.parent / "share" / "ghostscript", Path("/usr/share/ghostscript"),
             Path("/usr/local/share/ghostscript"), Path("/opt/homebrew/share/ghostscript"),
             Path(gs_program).resolve().parent.parent / "lib"]
    for root in roots:
        for found in sorted(root.glob("**/PDFX_def.ps")) if root.is_dir() else []:
            return found
    return None


def pdfx(source_pdf: Path, target: Path, profile: Path, gs_program: str, geometry: dict, title: str = "") -> str:
    """A PDF/X-3 by Ghostscript (sandboxed), boxes set again afterwards; returns Ghostscript's notes."""
    from engine.formats.common.programs import ConversionFailed, run_program

    template = find_pdfx_template(gs_program)
    if template is None:
        raise DesignError("Ghostscript's PDFX_def.ps was not found: the PDF/X step is skipped")
    with tempfile.TemporaryDirectory(prefix="carlegid-pdfx-") as folder:
        work = Path(folder)
        definition = work / "PDFX_def.ps"
        local_profile = work / "output.icc"
        shutil.copyfile(profile, local_profile)
        definition.write_text(pdfx_definition(template.read_text(encoding="latin-1"), local_profile, title),
                              encoding="latin-1")
        source = work / "in.pdf"
        shutil.copyfile(source_pdf, source)
        out = work / "out.pdf"
        try:
            output = run_program([gs_program, "-dPDFX", "-dBATCH", "-dNOPAUSE", "-dQUIET", "-dNOOUTERSAVE",
                                  f"--permit-file-read={local_profile}", "-sDEVICE=pdfwrite",
                                  "-sColorConversionStrategy=CMYK", "-sProcessColorModel=DeviceCMYK",
                                  "-dPDFSETTINGS=/prepress", f"-sOutputFile={out}", str(definition), str(source)],
                                 work, timeout_s=GS_TIMEOUT_S, readable=[work])
        except ConversionFailed as exc:
            raise DesignError(f"Ghostscript could not write the PDF/X: {exc}") from exc
        if not out.is_file():
            raise DesignError("Ghostscript wrote no PDF/X")
        set_boxes(out, geometry)
        shutil.copyfile(out, target)
    return output.strip()[:500]


# --------------------------------------------------------------------------- #
# Screen printing
# --------------------------------------------------------------------------- #

def separations(image, inks: list | None = None, count: int = 4, substrate=None) -> tuple[list, dict]:
    """([(ink hex, film image L)], report): each visible pixel assigned to the nearest ink in CIE Lab."""
    import numpy as np
    from PIL import Image

    rgba = image.convert("RGBA")
    array = np.asarray(rgba)
    visible = array[..., 3] > 127
    if not visible.any():
        raise DesignError("the picture has no visible pixels")
    if inks:
        palette = [colour.parse(ink) for ink in inks]
    else:
        from engine.domains.arts.graphics.checks import raster_colours

        palette = [colour.parse(key) for key in list(raster_colours(rgba, max(1, min(12, int(count)))))]
        palette = palette[:max(1, min(12, int(count)))]
    substrate_rgb = colour.parse(substrate) if substrate is not None else None
    references = palette + ([substrate_rgb] if substrate_rgb else [])
    labs = np.array([colour.lab(c) for c in references])
    rgb = array[..., :3].reshape(-1, 3)
    unique, inverse = np.unique(rgb, axis=0, return_inverse=True)
    unique_lab = np.array([colour.lab(tuple(int(v) for v in row)) for row in unique])
    nearest = np.argmin(((unique_lab[:, None, :] - labs[None, :, :]) ** 2).sum(-1), axis=1)
    assigned = nearest[inverse.reshape(-1)].reshape(array.shape[:2])
    films, coverage = [], []
    total = int(visible.sum())
    for index, ink in enumerate(palette):
        mask = visible & (assigned == index)
        film = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8), "L")
        films.append((colour.hex_of(ink), film))
        coverage.append({"ink": colour.hex_of(ink), "coverage_percent_of_design": round(100 * mask.sum() / total, 2)})
    report = {"inks": coverage, "substrate": colour.hex_of(substrate_rgb) if substrate_rgb else None,
              "left_unprinted_percent": round(100 * (visible & (assigned == len(palette))).sum() / total, 2)
              if substrate_rgb else 0.0,
              "note": "solid positives (black = ink); gradients need halftoning in the RIP; print in the order light "
                      "to dark, with an underbase white on dark garments"}
    return films, report
