"""
Chord diagrams drawn with Pillow: a sheet of fretboard boxes, one per chord, in rows.

Each box: the chord name, x / o over the strings that are muted / open, the nut (a thick line) when the shape starts
at the first fret or the base fret written beside the first row ("5fr"), five frets, a dot per fretted string and a
bar for a barre. The lowest string is on the left, as in every method book.
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.musician_files.chords import Fingering

FRETS_SHOWN = 5
MAX_DIAGRAMS = 120


def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_diagrams(chords: list[tuple[str, Fingering | None]], target: Path, strings: int = 6, per_row: int = 8,
                  scale: float = 1.0) -> Path:
    """A PNG of the diagrams (a chord without a fingering gets an empty box with "?")."""
    from PIL import Image, ImageDraw

    chords = chords[:MAX_DIAGRAMS]
    if not chords:
        raise ValueError("no chords to draw")
    gap = int(16 * scale)                          # between two strings
    fret_h = int(20 * scale)
    grid_w = gap * (strings - 1)
    cell_w = grid_w + int(56 * scale)
    cell_h = fret_h * FRETS_SHOWN + int(70 * scale)
    columns = max(1, min(per_row, len(chords)))
    rows = (len(chords) + columns - 1) // columns
    image = Image.new("RGB", (columns * cell_w + int(10 * scale), rows * cell_h + int(10 * scale)), "white")
    draw = ImageDraw.Draw(image)
    name_font, small = _font(int(15 * scale)), _font(int(11 * scale))
    ink, muted = (20, 20, 20), (120, 120, 120)
    for index, (name, fingering) in enumerate(chords):
        x0 = int(10 * scale) + (index % columns) * cell_w + int(18 * scale)
        y0 = int(10 * scale) + (index // columns) * cell_h + int(38 * scale)
        width = draw.textlength(name, font=name_font)
        draw.text((x0 + grid_w / 2 - width / 2, y0 - int(36 * scale)), name, fill=ink, font=name_font)
        for s in range(strings):
            x = x0 + s * gap
            draw.line([(x, y0), (x, y0 + fret_h * FRETS_SHOWN)], fill=ink, width=max(1, int(scale)))
        for f in range(FRETS_SHOWN + 1):
            y = y0 + f * fret_h
            draw.line([(x0, y), (x0 + grid_w, y)], fill=ink, width=max(1, int(scale)))
        if fingering is None or len(fingering.frets) != strings:
            draw.text((x0 + grid_w / 2 - 4 * scale, y0 + fret_h * 2), "?", fill=muted, font=name_font)
            continue
        base = fingering.base_fret
        if base <= 1:
            draw.rectangle([x0, y0 - int(4 * scale), x0 + grid_w, y0], fill=ink)
        else:
            draw.text((x0 + grid_w + int(5 * scale), y0 + int(3 * scale)), f"{base}fr", fill=ink, font=small)
        radius = int(6 * scale)
        if fingering.barre:
            row = fingering.barre - base
            covered = [i for i, f in enumerate(fingering.frets) if f >= fingering.barre]
            if covered and 0 <= row < FRETS_SHOWN:
                y = y0 + row * fret_h + fret_h / 2
                draw.rounded_rectangle([x0 + covered[0] * gap - radius, y - radius, x0 + covered[-1] * gap + radius,
                                        y + radius], radius=radius, fill=ink)
        for s, fret in enumerate(fingering.frets):
            x = x0 + s * gap
            if fret < 0:
                draw.text((x - 4 * scale, y0 - int(18 * scale)), "x", fill=ink, font=small)
            elif fret == 0:
                draw.ellipse([x - 4 * scale, y0 - int(15 * scale), x + 4 * scale, y0 - int(7 * scale)], outline=ink,
                             width=max(1, int(scale)))
            else:
                row = fret - base
                if 0 <= row < FRETS_SHOWN:
                    y = y0 + row * fret_h + fret_h / 2
                    draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=ink)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG")
    return target
