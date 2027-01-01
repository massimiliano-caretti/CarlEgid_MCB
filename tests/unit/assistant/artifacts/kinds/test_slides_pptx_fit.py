"""
The .pptx's shrink on overflow (slides_pptx_build.py on font_metrics.py), checked by opening the file with python-pptx
and laying its text out again independently: each paragraph broken into lines word by word with the letters' own
widths read from the font files by Pillow (with kerning: Liberation Sans, Arial's metrics, in place of Calibri; Noto
Serif in place of Georgia), lines of 1.22 em (Calibri's single spacing), the bullets' indent and the space after a
paragraph as the file sets them. A long text fits its box, a short one keeps its size, a shrunk one is not smaller
than it needs (the next size up would not fit), and every text box shrinks on overflow when edited in an office
program (normAutofit, not a box that grows off the slide).
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds

pptx = pytest.importorskip("pptx")
ImageFont = pytest.importorskip("PIL.ImageFont")

FONTS = {("sans", False): "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         ("sans", True): "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
         ("serif", False): "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
         ("serif", True): "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf"}
LINE, EMU_PT = 1.22, 12700
LONG = "\n".join(f"- Point {n}: the probe measured the dust of the outer ring, then sent the readings home over "
                 f"seventeen hours of quiet radio" for n in range(1, 9))
DECK = ("# Short\n\n- One line only\n\n---\n\n# A very long journey\n\n" + LONG + "\n\n---\n\n"
        "# " + "An extraordinarily long title that keeps going well past the width of a single line on the slide "
        "and then some more words\n\n- **Bold** words *and* plain ones")


def _font(name: str, bold: bool, points: float):
    family = "serif" if name in ("Georgia",) else "sans"
    path = FONTS[(family, bool(bold))]
    if not Path(path).is_file():
        pytest.skip(f"{path} not installed")
    return ImageFont.truetype(path, max(1, round(points * 20)))   # 20x: Pillow measures in whole pixels


def _lines(paragraph, room: float) -> tuple[int, float]:
    """(the lines the paragraph takes in `room` points, its largest size) as an office program breaks them."""
    words: list[tuple[str, object, float, bool]] = []
    size = 0.0
    for run in paragraph.runs:
        points = run.font.size.pt
        size = max(size, points)
        font = _font(run.font.name, run.font.bold, points)
        for at, piece in enumerate(run.text.split(" ")):
            if piece:
                words.append((piece, font, points, at > 0 or not words))
    count, used = 1, 0.0
    for piece, font, points, spaced in words:
        wide = font.getlength(piece) / 20
        space = font.getlength(" ") / 20 if spaced and used else 0.0
        if used and used + space + wide > room:
            count, used = count + 1, wide
        else:
            used += space + wide
        while used > room:                                     # a word longer than the line
            count, used = count + 1, used - room
    return count, size


def _needed(frame, width: float) -> float:
    total = 0.0
    for paragraph in frame.paragraphs:
        props = paragraph._p.pPr
        indent = int(props.get("marL", "0")) / EMU_PT if props is not None else 0.0
        count, size = _lines(paragraph, width - indent)
        after = paragraph.space_after.pt if paragraph.space_after is not None else 0.0
        total += count * size * LINE + after
    return total


def _frames(data: bytes):
    deck = pptx.Presentation(io.BytesIO(data))
    for number, slide in enumerate(deck.slides, 1):
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                yield number, shape


def _scaled(frame, factor: float):
    class Paragraph:                                           # the frame's paragraphs at another size
        def __init__(self, paragraph):
            self._p, self.runs, self.space_after = paragraph._p, [Run(run) for run in paragraph.runs], None
            if paragraph.space_after is not None:
                self.space_after = type("S", (), {"pt": paragraph.space_after.pt * factor})()

    class Run:
        def __init__(self, run):
            self.text, self.font = run.text, type("F", (), {"name": run.font.name, "bold": run.font.bold,
                                                              "size": type("Z", (), {"pt": run.font.size.pt * factor})()})()
    return type("Frame", (), {"paragraphs": [Paragraph(p) for p in frame.paragraphs]})()


@pytest.mark.parametrize("theme", ["minimal", "academic"])           # Calibri; Georgia
def test_the_text_of_every_box_fits_and_is_no_smaller_than_it_needs(theme):
    result = kinds.export("slides", "pptx", {"slides.md": f"<!-- theme: {theme} -->\n\n" + DECK}, "Fit")
    assert result.ok, result.message
    sizes: dict[int, list[float]] = {}
    for number, shape in _frames(result.content):
        frame = shape.text_frame
        width, height = shape.width / EMU_PT, shape.height / EMU_PT
        needed = _needed(frame, width)
        assert needed <= height + 0.5, (theme, number, frame.text[:40], needed, height)
        assert frame._txBody.bodyPr.find(pptx.oxml.ns.qn("a:normAutofit")) is not None, (number, frame.text[:30])
        size = max(run.font.size.pt for paragraph in frame.paragraphs for run in paragraph.runs)
        sizes.setdefault(number, []).append(size)
        if size not in (22.0, 34.0):                            # shrunk: the next size up would not fit
            assert _needed(_scaled(frame, 1.08), width) > height, (theme, number, frame.text[:40], size)
    assert sizes[1] == [34.0, 22.0]                            # a short slide keeps its sizes
    assert sizes[2][0] == 34.0 and sizes[2][1] < 22.0          # the long body shrank, its title did not
    assert sizes[3][0] < 34.0                                  # the long title shrank to fit its box
