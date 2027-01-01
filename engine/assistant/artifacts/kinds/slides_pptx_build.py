"""
The .pptx of a deck, drawn slide by slide on blank 16:9 slides with python-pptx (imported by the caller only when it
is installed): each layout's boxes where the page puts them, the theme's background, ink, accent and fonts (the
deck's accent colour and an imported design system's included), bold / italic runs, bullet and numbered lists with
their levels, Markdown tables as real tables (a header row in the accent, the columns' alignment kept), the slide's
alignment and text size, the image of an image-text slide (a file of the version, an asset given to the export, or a
data: image) shown whole or filling its frame (cropped) as the slide says, the speaker notes, the slide's charts
and shapes as native PowerPoint charts, shapes and connectors (slides_pptx_objects.py), and its transition and
builds as PowerPoint's own (slides_pptx_motion.py: the shapes each region and object was drawn as are kept for it).

  draw(deck, colours, title, source) -> bytes
"""

from __future__ import annotations

import base64
import io
import math
import re

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from engine.assistant.artifacts.kinds import font_metrics
from engine.assistant.artifacts.kinds.slides_layouts import on_colour
from engine.assistant.artifacts.kinds.slides_model import Deck, Slide
from engine.assistant.artifacts.kinds import slides_pptx_motion
from engine.assistant.artifacts.kinds.slides_pptx_objects import draw as draw_objects

WIDE, HIGH = Emu(12192000), Emu(6858000)          # 13.333 x 7.5 in, PowerPoint's own 16:9
LEFT = 0.9
FULL = 13.333 - 2 * LEFT
ALIGN = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}
SCALE = {-2: .8, -1: .9, 0: 1, 1: 1.1, 2: 1.22, 3: 1.36}
_ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?(.*)$")
_HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_RUN = re.compile(r"(\*\*[^*]+\*\*|__[^_]+__|(?<![\w*])\*[^*\s][^*]*\*(?!\w)|(?<![\w_])_[^_\s][^_]*_(?!\w))")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MARKS = re.compile(r"~~|==|\+\+|`")
_DATA = re.compile(r"^data:image/(?:png|jpeg|gif|webp|avif);base64,([A-Za-z0-9+/=]+)$")
_ASSET = re.compile(r"/_assets/([A-Za-z0-9_-]{1,64})$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE = re.compile(r"^\s*:?-{1,}:?\s*$")


def _as_png(data: bytes) -> bytes | None:
    """A WebP / AVIF picture (a download_file of the chat, 2026-11-16) as PNG bytes; None without Pillow or for svg."""
    try:
        from PIL import Image as Picture
        with Picture.open(io.BytesIO(data)) as picture:
            out = io.BytesIO()
            picture.convert("RGBA").save(out, "PNG")
            return out.getvalue()
    except Exception:                           # Pillow missing, or not a raster picture it reads
        return None



def _mix(one: str, other: str, share: float) -> str:
    """color-mix(in srgb, one share, other) as #hex (the page's --sl-ink-2 on a slide's own colour)."""
    def channels(hex_colour: str) -> list[int]:
        text = hex_colour.lstrip("#")
        text = "".join(ch * 2 for ch in text) if len(text) == 3 else text
        return [int(text[at:at + 2], 16) for at in (0, 2, 4)]
    return "#" + "".join(f"{round(a * share + b * (1 - share)):02x}" for a, b in zip(channels(one), channels(other)))

class _Region(str):
    """A region's Markdown that remembers its region (its own colour and size: Slide.styles)."""
    region = ""


def _region(text: str, name: str) -> _Region:
    made = _Region(text)
    made.region = name
    return made


REGION_SCALE = {-2: .8, -1: .9, 1: 1.15, 2: 1.32, 3: 1.52}   # slides.css .sl-r[data-rsize]


def _rgb(hex_colour: str) -> RGBColor:
    text = hex_colour.lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return RGBColor.from_string(text[:6].upper())
    except ValueError:
        return RGBColor(0x2B, 0x26, 0x20)


def _font(stack: str) -> str:
    """The first family of a CSS font list that an office suite knows (generic names mapped)."""
    first = stack.split(",")[0].strip().strip("\"'")
    generic = {"system-ui": "Calibri", "-apple-system": "Calibri", "sans-serif": "Calibri", "serif": "Georgia",
               "ui-serif": "Georgia", "monospace": "Consolas"}
    return generic.get(first, first) or "Calibri"


def _blocks(markdown: str) -> list[tuple[str, int, str]]:
    """(kind "bullet" | "number" | "text", level, inline Markdown) of a region's lines."""
    found = []
    fenced = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not stripped or stripped in ("---", "$$") or stripped.startswith("<!--"):
            continue
        if fenced:
            found.append(("text", 0, line))
            continue
        item = _ITEM.match(line)
        if item:
            kind = "number" if item.group(2)[0].isdigit() else "bullet"
            found.append((kind, min(len(item.group(1)) // 2, 4), item.group(3)))
            continue
        heading = _HEADING.match(line)
        found.append(("text", 0, heading.group(1) if heading else stripped.lstrip("> ").rstrip("\\")))
    return found


def _cells(line: str) -> list[str]:
    """The cells of a '| a | b |' line ('\\|' is a bar in a cell)."""
    inner = line.strip()[1:-1] if line.strip().endswith("|") else line.strip()[1:]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", inner)]


def _segments(markdown: str) -> list[tuple[str, object]]:
    """A region cut into ("text", Markdown) and ("table", (rows, aligns)) parts, in order: a table is a header row,
    a '| --- | :-: |' rule and its rows."""
    lines, out, text, index = markdown.splitlines(), [], [], 0
    while index < len(lines):
        if (_TABLE_ROW.match(lines[index]) and index + 1 < len(lines) and _TABLE_ROW.match(lines[index + 1])
                and all(_TABLE_RULE.match(cell) for cell in _cells(lines[index + 1]))):
            if text:
                out.append(("text", "\n".join(text)))
                text = []
            rule = _cells(lines[index + 1])
            aligns = ["center" if cell.startswith(":") and cell.endswith(":") else "right" if cell.endswith(":")
                      else "left" for cell in rule]
            rows = [_cells(lines[index])]
            index += 2
            while index < len(lines) and _TABLE_ROW.match(lines[index]):
                rows.append(_cells(lines[index]))
                index += 1
            width = max(len(row) for row in rows)
            out.append(("table", ([row + [""] * (width - len(row)) for row in rows][:30],
                                  (aligns + ["left"] * width)[:width])))
            continue
        text.append(lines[index])
        index += 1
    if text:
        out.append(("text", "\n".join(text)))
    return [part for part in out if part[0] == "table" or str(part[1]).strip()]


def _runs(paragraph, text: str, size: float, colour: str, font: str, italic: bool = False, bold: bool = False):
    text = _LINK.sub(r"\1", text)
    for part in _RUN.split(text):
        if not part:
            continue
        strong = part.startswith(("**", "__")) and len(part) > 4
        emphasis = not strong and part[0] in "*_" and part[-1] == part[0] and len(part) > 2
        inner = part[2:-2] if strong else part[1:-1] if emphasis else part
        run = paragraph.add_run()
        run.text = _MARKS.sub("", inner).replace("\\", "")
        run.font.size, run.font.name = Pt(size), font
        run.font.bold = bold or strong or None
        run.font.italic = italic or emphasis or None
        run.font.color.rgb = _rgb(colour)


def _bullet(paragraph, kind: str, level: int, colour: str) -> None:
    props = paragraph._p.get_or_add_pPr()
    indent = 342900 + level * 342900
    props.set("marL", str(indent))
    props.set("indent", str(-285750))
    for tag in ("a:buClr", "a:buChar", "a:buAutoNum", "a:buNone"):
        for old in props.findall(qn(tag)):
            props.remove(old)
    colour_el = props.makeelement(qn("a:buClr"), {})
    colour_el.append(colour_el.makeelement(qn("a:srgbClr"), {"val": colour.lstrip("#")[:6].upper()}))
    props.append(colour_el)
    if kind == "number":
        props.append(props.makeelement(qn("a:buAutoNum"), {"type": "arabicPeriod"}))
    else:
        props.append(props.makeelement(qn("a:buChar"), {"char": "•"}))


def _parts(line: str, font: str, bold: bool) -> list[tuple[str, str]]:
    """A paragraph's runs as _runs writes them and font_metrics measures them: [(text, face)], strong ones bold."""
    out = []
    for part in _RUN.split(_LINK.sub(r"\1", line)):
        if not part:
            continue
        strong = part.startswith(("**", "__")) and len(part) > 4
        emphasis = not strong and part[0] in "*_" and part[-1] == part[0] and len(part) > 2
        inner = part[2:-2] if strong else part[1:-1] if emphasis else part
        out.append((_MARKS.sub("", inner).replace("\\", ""), font_metrics.face(font, bold or strong)))
    return out


def _fitted(lines: list[tuple[str, int, str]], width: float, height: float, size: float, font: str = "Calibri",
            bold: bool = False) -> float:
    """The largest font size (points, to 0.1) at which the lines fit the box (inches) as an office program lays them
    out, never below half of `size`: each paragraph broken into lines word by word at its letters' own widths
    (font_metrics.py, a little wide for Calibri and Georgia), lines of 1.22 em, .45 em after a paragraph, a list's
    indent; as the page's own fit (assets/slides_fit.js) does on the screen, so a long text is not cut at the
    slide's edge in PowerPoint either (and the box shrinks its text on overflow when edited there)."""
    parts = [(kind, level, _parts(line, font, bold)) for kind, level, line in lines]

    def tall(points: float) -> float:
        total = 0.0
        for kind, level, runs in parts:
            room = max(width * 72 - (0.375 * (level + 1) * 72 if kind != "text" else 0), points)
            total += len(font_metrics.wrap(runs, room, points)) * points * font_metrics.LINE + points * .45
        return total / 72
    if tall(size) <= height:
        return size
    low, high = size * .5, size
    if tall(low) > height:
        return low
    while high - low > .05:
        middle = (low + high) / 2
        low, high = (middle, high) if tall(middle) <= height else (low, middle)
    return math.floor(low * 10) / 10


def _box(page, left: float, top: float, width: float, height: float, anchor=MSO_ANCHOR.TOP):
    shape = page.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE      # shrink on overflow, as the page: not a box that grows
    frame.vertical_anchor = anchor
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(frame, side, Emu(0))
    return frame


class _Painter:
    def __init__(self, deck: Deck, colours: dict, source):
        self.deck, self.colours, self.source = deck, colours, source
        self.head, self.body = _font(colours.get("head", "")), _font(colours.get("body", ""))

    def text(self, page, slide: Slide, markdown: str, box: tuple, size: float, *args, title: bool = False,
             **options) -> None:
        """_text(), the shapes it drew kept under the region's name (the motion of the slide)."""
        before = {shape.shape_id for shape in page.shapes}
        self._text(page, slide, markdown, box, size, *args, title=title, **options)
        region = getattr(markdown, "region", "")
        if region and markdown.strip():
            made = [shape.shape_id for shape in page.shapes if shape.shape_id not in before]
            if title and page.shapes.title is not None:
                made.insert(0, page.shapes.title.shape_id)
            self.made.setdefault(region, []).extend(made)

    def _text(self, page, slide: Slide, markdown: str, box: tuple, size: float, colour: str = "", head: bool = False,
              italic: bool = False, bold: bool = False, anchor=MSO_ANCHOR.TOP, lists: bool = True,
              title: bool = False) -> None:
        if not markdown.strip():
            return
        parts = _segments(markdown) if lists and not title else [("text", markdown)]
        if any(kind == "table" for kind, _ in parts):
            self._with_tables(page, slide, parts, box, size, colour, italic, bold)
            return
        frame = self._title_frame(page, box, anchor) if title else _box(page, *box, anchor=anchor)
        own = slide.styles.get(getattr(markdown, "region", ""), {})
        size *= SCALE.get(slide.size, 1) * REGION_SCALE.get(own.get("size", 0), 1)
        colour = own.get("color") or colour or self.colours["ink"]
        lines = _blocks(markdown) if lists else [("text", 0, " ".join(markdown.split()))]
        size = _fitted(lines, box[2], box[3], size, self.head if head else self.body, bool(bold))
        first = True
        for kind, level, line in lines:
            paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
            first = False
            paragraph.alignment = ALIGN.get(slide.align, PP_ALIGN.LEFT)
            paragraph.space_after = Pt(size * .45)
            if kind != "text":
                paragraph.level = level
                _bullet(paragraph, kind, level, self.colours["accent"])
            _runs(paragraph, line, size, colour, self.head if head else self.body, italic, bold)

    def _with_tables(self, page, slide: Slide, parts: list, box: tuple, size: float, colour: str, italic: bool,
                     bold: bool) -> None:
        """Text and tables one under the other in the box, each as tall as its lines (a table's text a little
        smaller than the body's when it has many rows)."""
        left, top, width, height = box
        scaled = size * SCALE.get(slide.size, 1)
        most = max((len(value[0]) for kind, value in parts if kind == "table"), default=0)
        cell = min(scaled, 20 if most <= 6 else 15)
        heights = [len(_blocks(value)) * scaled * 1.5 / 72 if kind == "text" else len(value[0]) * cell * 2.0 / 72
                   for kind, value in parts]
        squeeze = min(1.0, height / max(sum(heights), .01))
        for (kind, value), tall in zip(parts, heights):
            tall *= squeeze
            if kind == "text":
                self.text(page, slide, value, (left, top, width, tall), size, colour, italic=italic, bold=bold)
            else:
                self.table(page, value, (left, top, width, tall), cell * min(1.0, squeeze + .15))
            top += tall + .12

    def table(self, page, value: tuple, box: tuple, size: float) -> None:
        rows, aligns = value
        left, top, width, height = box
        shape = page.shapes.add_table(len(rows), len(aligns), Inches(left), Inches(top), Inches(width), Inches(height))
        grid = shape.table
        grid.first_row = True
        c = self.colours
        for r, row in enumerate(rows):
            for k, text in enumerate(row):
                target = grid.cell(r, k)
                target.fill.solid()
                target.fill.fore_color.rgb = _rgb(c["accent"] if r == 0 else c["surface"] if r % 2 else c["bg"])
                target.margin_left = target.margin_right = Inches(.08)
                target.margin_top = target.margin_bottom = Inches(.03)
                target.vertical_anchor = MSO_ANCHOR.MIDDLE
                paragraph = target.text_frame.paragraphs[0]
                paragraph.alignment = ALIGN.get(aligns[k], PP_ALIGN.LEFT)
                _runs(paragraph, text, size, c["on_accent"] if r == 0 else c["ink"], self.body, bold=r == 0)

    @staticmethod
    def _title_frame(page, box: tuple, anchor):
        """The slide's title placeholder moved into the box: an outline (and an import) finds the title there."""
        shape = page.shapes.title
        left, top, width, height = box
        shape.left, shape.top, shape.width, shape.height = Inches(left), Inches(top), Inches(width), Inches(height)
        frame = shape.text_frame
        frame.word_wrap, frame.vertical_anchor = True, anchor
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
            setattr(frame, side, Emu(0))
        frame.paragraphs[0].text = ""
        return frame

    @staticmethod
    def _drop_empty_title(page) -> None:
        shape = page.shapes.title
        if shape is not None and not shape.text_frame.text.strip():
            shape._element.getparent().remove(shape._element)

    def background(self, page, colour: str) -> None:
        fill = page.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(colour)

    def rect(self, page, left: float, top: float, width: float, height: float, colour: str) -> None:
        shape = page.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(colour)
        shape.line.fill.background()
        shape.shadow.inherit = False

    def image(self, page, slide: Slide, box: tuple) -> None:
        data = self._image_bytes(slide.image)
        if not data:
            return
        from pptx.parts.image import Image
        try:
            found = Image.from_blob(data)
            width, height = found.size if found.ext else (0, 0)       # .ext: a format python-pptx embeds
        except Exception:                       # not a picture python-pptx reads (webp, avif, svg...): as a PNG
            data = _as_png(data)
            if data is None:
                return
            width, height = Image.from_blob(data).size
        left, top, box_w, box_h = box
        if slide.fit == "cover" and width and height:              # the frame filled, the overflow cropped evenly
            picture = page.shapes.add_picture(io.BytesIO(data), Inches(left), Inches(top), Inches(box_w), Inches(box_h))
            image_ratio, box_ratio = width / height, box_w / box_h
            if image_ratio < box_ratio:                            # taller than the frame: top and bottom cut
                picture.crop_top = picture.crop_bottom = (1 - image_ratio / box_ratio) / 2
            else:                                                  # wider: the sides cut
                picture.crop_left = picture.crop_right = (1 - box_ratio / image_ratio) / 2
            return
        scale = min(box_w / max(width, 1), box_h / max(height, 1))
        shown_w, shown_h = width * scale, height * scale
        page.shapes.add_picture(io.BytesIO(data), Inches(left + (box_w - shown_w) / 2),
                                Inches(top + (box_h - shown_h) / 2), Inches(shown_w), Inches(shown_h))

    def _image_bytes(self, src: str) -> bytes | None:
        found = _DATA.match(src or "")
        if found:
            return base64.b64decode(found.group(1))
        asset = _ASSET.search(src or "")
        value = self.source.get(f"_assets/{asset.group(1)}" if asset else src)
        return value if isinstance(value, bytes) else None

    def slide(self, deck_pages, slide: Slide) -> None:
        page = deck_pages.add_slide(self.layout)
        c = self.colours
        self.made: dict[str, list[int]] = {}
        drawn: list[list[int]] = []

        def get(name: str) -> _Region:
            return _region(slide.text(name), name)
        bold_cover = self.deck.theme == "bold" and slide.layout in ("title", "section")
        ink = c["on_accent"] if bold_cover else c["ink"]
        ink2 = c["on_accent"] if bold_cover else c["ink2"]
        if slide.background:                                   # the slide's own colour: its text stays readable
            ink = ink2 = on_colour(slide.background)
        self.background(page, slide.background or (c["accent"] if bold_cover else c["surface"] if slide.layout == "section"
                                                    else c["bg"]))
        weight = int(c.get("weight", "600")) >= 600
        if slide.layout == "title":
            self.rect(page, LEFT, 2.25, 1.2, .09, ink if bold_cover else c["accent"])
            self.text(page, slide, get("title"), (LEFT, 2.5, FULL, 1.9), 54, ink, head=True, bold=weight,
                      anchor=MSO_ANCHOR.BOTTOM, lists=False, title=True)
            self.text(page, slide, get("subtitle"), (LEFT, 4.6, FULL, 2.0), 24, ink2)
        elif slide.layout == "section":
            self.rect(page, 0, 0, .2, 7.5, ink if bold_cover else c["accent"])
            self.text(page, slide, get("title"), (LEFT, 2.3, FULL, 1.8), 44, ink, head=True, bold=weight,
                      anchor=MSO_ANCHOR.BOTTOM, lists=False, title=True)
            self.text(page, slide, get("subtitle"), (LEFT, 4.3, FULL, 2.0), 22, ink2)
        elif slide.layout == "quote":
            self.text(page, slide, "“", (LEFT, .9, 1.5, 1.6), 110, c["accent"], head=True, lists=False)
            self.text(page, slide, get("quote"), (1.7, 2.0, 9.9, 3.2), 34, ink, head=True, italic=True,
                      anchor=MSO_ANCHOR.MIDDLE)
            if get("attribution"):
                self.text(page, slide, _region("— " + get("attribution"), "attribution"), (1.7, 5.4, 9.9, .8), 20,
                          ink2, lists=False)
        elif slide.layout == "big-number":
            self.text(page, slide, _region(get("title").upper(), "title"), (LEFT, 1.5, FULL, .7), 18, ink2, lists=False,
                      title=True)
            self.text(page, slide, get("number"), (LEFT, 2.2, FULL, 2.4), 120, c["accent"], head=True, bold=weight,
                      lists=False)
            self.text(page, slide, get("caption"), (LEFT, 4.8, FULL, 1.6), 24, ink)
        else:
            columns = slide.layout in ("two-column", "image-text")
            title_width = FULL
            self.text(page, slide, get("title"), (LEFT, .6, title_width, 1.1), 34, ink, head=True, bold=weight,
                      lists=False, title=True)
            if self.deck.theme == "academic" and get("title"):
                self.rect(page, LEFT, 1.72, FULL, .03, c["accent"])
            half = (FULL - .4) / 2
            if slide.layout == "two-column":
                self.text(page, slide, get("left"), (LEFT, 1.95, half, 4.9), 22, ink)
                self.text(page, slide, get("right"), (LEFT + half + .4, 1.95, half, 4.9), 22, ink)
            elif slide.layout == "image-text":
                self.text(page, slide, get("body"), (LEFT, 1.95, half, 4.9), 22, ink)
                self.image(page, slide, (LEFT + half + .4, 1.95, half, 4.9))
            elif not columns:
                self.text(page, slide, get("body"), (LEFT, 1.95, FULL, 4.9), 22, ink)
        if slide.objects:                                      # charts and shapes, native (slides_pptx_objects.py)
            paints, tones = c, self.deck.theme
            if slide.background:                               # the page's inks on the slide's own colour
                paints = {**c, "ink": ink, "ink2": _mix(ink, slide.background, .78), "bg": slide.background,
                          "surface": slide.background}
                tones = "dark" if ink == "#ffffff" else "warm"
            for item in slide.objects:
                before = {shape.shape_id for shape in page.shapes}
                draw_objects(page, [item], paints, tones)
                drawn.append([shape.shape_id for shape in page.shapes if shape.shape_id not in before])
        self._drop_empty_title(page)
        if slide.transition or slide.builds or any(item.get("build") for item in slide.objects):
            slides_pptx_motion.apply(page, slide, self.made, drawn)
        if slide.notes:
            page.notes_slide.notes_text_frame.text = _LINK.sub(r"\1", _MARKS.sub("", slide.notes.replace("**", "")))


def draw(deck: Deck, colours: dict, title: str, source) -> bytes:
    made = Presentation()
    made.slide_width, made.slide_height = WIDE, HIGH
    made.core_properties.title = title
    painter = _Painter(deck, colours, source)
    painter.layout = made.slide_layouts[5]                  # title only: the title placeholder, nothing else
    for slide in deck.slides:
        painter.slide(made.slides, slide)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()
