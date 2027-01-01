"""
The brand guidelines PDF: pages drawn by Pillow (A4 landscape, 150 ppi) and joined into one PDF.

Pages: cover (name, tagline, primary logo) - logo variants on light and dark grounds - the palette (each colour with
HEX, RGB, CMYK through the ICC profile when one is available, otherwise the naive values marked as such, CIE Lab, and
its WCAG contrast on white and black) - the accessible text pairs of the palette (WCAG AA and better) - typography
(each font named, with a sample drawn in it when its file is given) - the rules (clear space, minimum size, do and
don't). Every number on the pages is computed by engine/domains/arts/graphics/colour.py; the words are the user's.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.arts.graphics import DesignError, colour

PPI = 150
PAGE = (round(297 / 25.4 * PPI), round(210 / 25.4 * PPI))          # A4 landscape
MARGIN = round(15 / 25.4 * PPI)
INK = (25, 25, 25)
GREY = (110, 110, 110)


def _font(size: int, bold: bool = False):
    from engine.formats.graphics import raster

    return raster.font(size, bold=bold)


def _wrap(draw, text: str, face, width: int) -> list[str]:
    lines = []
    for paragraph in str(text or "").splitlines() or [""]:
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}".strip()
            if current and draw.textlength(candidate, font=face) > width:
                lines.append(current)
                current = word
            else:
                current = candidate
        lines.append(current)
    return lines


def _page(title: str):
    from PIL import Image, ImageDraw

    page = Image.new("RGB", PAGE, (255, 255, 255))
    draw = ImageDraw.Draw(page)
    if title:
        draw.text((MARGIN, MARGIN), title, font=_font(40, True), fill=INK)
    return page, draw


def _fit(image, box: tuple[int, int]):
    from PIL import Image

    picture = image.convert("RGBA")
    picture.thumbnail(box, Image.Resampling.LANCZOS)
    return picture


def cmyk_values(rgb, profile: Path | None) -> tuple[list[float], bool]:
    """(C, M, Y, K percentages, colour-managed?)."""
    from PIL import Image

    from engine.domains.arts.graphics.printing import to_cmyk

    if profile is None:
        return list(colour.naive_cmyk(rgb)), False
    converted, _note = to_cmyk(Image.new("RGB", (1, 1), tuple(rgb)), profile)
    return [round(100 * value / 255, 1) for value in converted.getpixel((0, 0))], True


def build(name: str, colours: list[dict], *, tagline: str = "", logos: list[tuple[str, object]] | None = None,
          fonts: list[dict] | None = None, rules: list[str] | None = None, profile: Path | None = None) -> tuple[list, dict]:
    """([page images], summary). colours: [{"name", "colour"}]; logos: [(label, image)]; fonts: [{"name", "role", "path"?}]."""
    from PIL import ImageFont

    from engine.domains.arts.graphics.printing import profile_name

    if not name or not colours:
        raise DesignError("a brand name and at least one colour are needed")
    swatches = [(str(item.get("name") or f"Colour {i + 1}"), colour.parse(item.get("colour") or item.get("hex")))
                for i, item in enumerate(colours[:24])]
    pages = []
    # Cover
    page, draw = _page("")
    draw.text((MARGIN, PAGE[1] // 3), name, font=_font(96, True), fill=INK)
    if tagline:
        draw.text((MARGIN, PAGE[1] // 3 + 130), tagline, font=_font(40), fill=GREY)
    draw.text((MARGIN, PAGE[1] - MARGIN - 30), "Brand guidelines", font=_font(26), fill=GREY)
    if logos:
        picture = _fit(logos[0][1], (PAGE[0] // 3, PAGE[1] // 3))
        page.paste(picture, (PAGE[0] - MARGIN - picture.width, (PAGE[1] - picture.height) // 2), picture)
    pages.append(page)
    # Logo variants
    if logos:
        page, draw = _page("Logo")
        cell_w = (PAGE[0] - 2 * MARGIN) // max(1, min(4, len(logos)))
        dark = swatches[0][1] if colour.relative_luminance(swatches[0][1]) < 0.2 else (30, 30, 30)
        for index, (label, image) in enumerate(logos[:4]):
            x = MARGIN + index * cell_w
            for row, ground in enumerate(((255, 255, 255), dark)):
                y = MARGIN + 90 + row * 300
                draw.rectangle((x + 10, y, x + cell_w - 10, y + 260), fill=ground, outline=(220, 220, 220))
                picture = _fit(image, (cell_w - 60, 220))
                page.paste(picture, (x + (cell_w - picture.width) // 2, y + (260 - picture.height) // 2), picture)
            draw.text((x + 10, MARGIN + 90 + 600), str(label)[:40], font=_font(24), fill=INK)
        pages.append(page)
    # Palette
    page, draw = _page("Colour palette")
    columns = min(4, len(swatches))
    cell_w = (PAGE[0] - 2 * MARGIN) // max(1, columns)
    managed_any = False
    for index, (label, rgb) in enumerate(swatches[:8]):
        x = MARGIN + (index % columns) * cell_w
        y = MARGIN + 80 + (index // columns) * 560
        draw.rectangle((x + 8, y, x + cell_w - 8, y + 240), fill=rgb, outline=(210, 210, 210))
        cmyk, managed = cmyk_values(rgb, profile)
        managed_any = managed_any or managed
        lab = colour.lab(rgb)
        on_white = colour.contrast_ratio(rgb, (255, 255, 255))
        on_black = colour.contrast_ratio(rgb, (0, 0, 0))
        lines = [label, colour.hex_of(rgb), "RGB {} {} {}".format(*rgb),
                 "CMYK {:g} {:g} {:g} {:g}".format(*cmyk) + ("" if managed else " (naive)"),
                 "Lab {:.0f} {:.0f} {:.0f}".format(*lab),
                 f"on white {on_white:.2f}:1 {'AA' if on_white >= 4.5 else 'AA large' if on_white >= 3 else '-'}",
                 f"on black {on_black:.2f}:1 {'AA' if on_black >= 4.5 else 'AA large' if on_black >= 3 else '-'}"]
        for line_index, line in enumerate(lines):
            draw.text((x + 10, y + 252 + line_index * 34), line, font=_font(24, line_index == 0), fill=INK)
    note = ("CMYK through " + profile_name(profile) if profile and managed_any else "CMYK values are the naive formula: ask the printer for their ICC profile")
    draw.text((MARGIN, PAGE[1] - MARGIN - 20), note + ". Spot colours (e.g. Pantone) are not computed here.",
              font=_font(20), fill=GREY)
    pages.append(page)
    # Accessible pairs
    pairs = [pair for pair in colour.contrast_matrix([rgb for _l, rgb in swatches] + [(255, 255, 255), (0, 0, 0)])
             if pair["ratio"] >= 3.0][:12]
    page, draw = _page("Accessible colour pairs (WCAG 2.2)")
    for index, pair in enumerate(pairs):
        x = MARGIN + (index % 3) * ((PAGE[0] - 2 * MARGIN) // 3)
        y = MARGIN + 90 + (index // 3) * 230
        foreground, background = colour.parse(pair["foreground"]), colour.parse(pair["background"])
        draw.rectangle((x, y, x + 360, y + 150), fill=background, outline=(210, 210, 210))
        draw.text((x + 20, y + 40), "Aa Text", font=_font(48, True), fill=foreground)
        level = "AAA" if pair["passes"]["AAA"] else "AA" if pair["passes"]["AA"] else "AA large / UI only"
        draw.text((x, y + 160), f"{pair['foreground']} on {pair['background']}  {pair['ratio']}:1  {level}",
                  font=_font(20), fill=INK)
    pages.append(page)
    # Typography
    if fonts:
        page, draw = _page("Typography")
        y = MARGIN + 100
        for item in fonts[:4]:
            label = f"{item.get('name', 'Font')} - {item.get('role', '')}".strip(" -")
            draw.text((MARGIN, y), label, font=_font(26, True), fill=INK)
            face = None
            if item.get("path"):
                try:
                    face = ImageFont.truetype(str(item["path"]), 56)
                except OSError:
                    face = None
            draw.text((MARGIN, y + 40), "Aa Bb Cc 0123 - The quick brown fox", font=face or _font(56),
                      fill=INK if face else GREY)
            if face is None:
                draw.text((MARGIN, y + 110), "(sample in a substitute font: the font file was not given)",
                          font=_font(20), fill=GREY)
            y += 220
        pages.append(page)
    # Rules
    if rules:
        page, draw = _page("Rules")
        y = MARGIN + 100
        face = _font(28)
        for rule in rules[:30]:
            for line in _wrap(draw, f"- {rule}", face, PAGE[0] - 2 * MARGIN):
                if y > PAGE[1] - MARGIN:
                    break
                draw.text((MARGIN, y), line, font=face, fill=INK)
                y += 40
        pages.append(page)
    summary = {"pages": len(pages), "colours": [{"name": label, **colour.describe(rgb)} for label, rgb in swatches],
               "accessible_pairs": pairs, "cmyk": "ICC profile" if managed_any else "naive formula"}
    return pages, summary


def save_pdf(pages: list, target: Path, title: str) -> Path:
    first, rest = pages[0], pages[1:]
    first.save(target, "PDF", resolution=float(PPI), save_all=True, append_images=rest, title=title)
    return target
