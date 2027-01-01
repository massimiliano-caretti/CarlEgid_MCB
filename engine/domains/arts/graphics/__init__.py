"""
Graphic design and motion graphics computations of the "graphics" domain agent (engine/domains/
graphics.py). Every size, colour, contrast, conversion and check is computed here (standard library + Pillow + numpy;
external programs only when installed, through the sandbox), never written by the model.

  colour.py     colour spaces (sRGB, linear, XYZ, CIE Lab, OKLab / OKLCH, HSL, naive CMYK), WCAG 2.x contrast,
                CIEDE2000 differences, harmonies, tints / shades, colour-vision-deficiency simulation (Machado 2009)
  sizes.py      exact pixel sizes of social / web / print / icon formats, print pixels at a resolution with bleed,
                the effective resolution of an image at a print size, sign letter height for a viewing distance
  images.py     any picture the agent handles (raster, SVG, RAW / HEIF / PSD, layered, EPS / AI) as a Pillow image
  layout.py     one design fitted to many sizes (cover / contain / pad, focal point), e-commerce white backgrounds
  checks.py     design checks: print preflight (pixels, effective ppi, colour mode, ICC profile, PDF boxes, PDF/X),
                brand consistency (colours by CIEDE2000, fonts), font licences
  printing.py   print-ready files: bleed, crop marks, CMYK through an ICC profile, PDF (PDF/X through Ghostscript),
                screen-printing colour separations
  cutpaths.py   SVG geometry flattened to polylines in millimetres, DXF R12 and HPGL writers for plotters, the
                outline of a picture's opaque area (die-cut stickers)
  vectors.py    raster -> SVG (vtracer / potrace), SVG optimisation, SVG recolouring (mono / inverse / greyscale)
  iconsets.py   favicon, Android, iOS, macOS and Windows icon sets from one picture
  mockup.py     a design placed in perspective on a photo (homography solved by numpy)
  qr.py         QR codes with brand colours (segno) and their scannability checks
  motion.py     animation presets drawn frame by frame (GIF / APNG / WebP / MP4), Lottie and CSS-animated SVG
  brandkit.py   the brand guidelines PDF (swatches with their values and contrasts, logo variants, fonts, rules)
  programs.py   the desktop programs run headless (Inkscape, Synfig, rembg, pyftsubset, zbarimg)
"""

from __future__ import annotations


class DesignError(ValueError):
    """A design request that cannot be computed (bad input, unreadable file, missing program): the text says why."""
