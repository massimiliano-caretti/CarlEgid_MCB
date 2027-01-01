"""
PDFs made in the tests with pypdf alone (no reportlab): text pages, a document with bookmarks, a real fillable form
(text field, check box with its on / off appearances, combo box, radio group, read-only field) and a scanned page (a
picture of text saved as PDF by Pillow, no text layer).
"""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject,
                           TextStringObject)


def _name(value: str) -> NameObject:
    return NameObject(value)


def _bytes(writer: PdfWriter) -> bytes:
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _helvetica(writer: PdfWriter):
    return writer._add_object(DictionaryObject({
        _name("/Type"): _name("/Font"), _name("/Subtype"): _name("/Type1"), _name("/BaseFont"): _name("/Helvetica"),
        _name("/Encoding"): _name("/WinAnsiEncoding")}))


def text_pages(pages: list[list[str]], width: float = 612, height: float = 792) -> bytes:
    """A PDF with one page per list of lines, in Helvetica 14."""
    writer = PdfWriter()
    font = _helvetica(writer)
    for lines in pages:
        page = writer.add_blank_page(width, height)
        page[_name("/Resources")] = DictionaryObject({_name("/Font"): DictionaryObject({_name("/F1"): font})})
        content = DecodedStreamObject()
        content.set_data("".join(f"BT /F1 14 Tf 72 {height - 72 - 20 * row} Td ({text}) Tj ET\n"
                                 for row, text in enumerate(lines)).encode("latin-1"))
        page[_name("/Contents")] = writer._add_object(content)
    return _bytes(writer)


def with_outline(count: int, title: str) -> bytes:
    """`count` pages "<title> page n", an outline: "<title> start" (page 1) with one child per page."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pages([[f"{title} page {n + 1}"]
                                                                   for n in range(count)]))))
    parent = writer.add_outline_item(f"{title} start", 0)
    for index in range(count):
        writer.add_outline_item(f"{title} p{index + 1}", index, parent=parent)
    return _bytes(writer)


def outline_titles(data: bytes | Path) -> list[tuple[str, int, int]]:
    """(title, depth, page from 0) of every bookmark, in order (of the PDF's bytes or file)."""
    reader = PdfReader(data if isinstance(data, Path) else io.BytesIO(data))
    found: list[tuple[str, int, int]] = []

    def walk(items, depth):
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
            else:
                found.append((item.title, depth, reader.get_destination_page_number(item)))

    walk(reader.outline, 0)
    return found


def _rect(*values: float) -> ArrayObject:
    return ArrayObject([FloatObject(value) for value in values])


def _appearance(writer: PdfWriter, operations: str):
    stream = DecodedStreamObject()
    stream.set_data(operations.encode())
    stream.update({_name("/Type"): _name("/XObject"), _name("/Subtype"): _name("/Form"), _name("/BBox"): _rect(0, 0, 16, 16)})
    return writer._add_object(stream)


def fillable_form() -> bytes:
    """
    An application form: name (text), agree (check box, on state /Yes), country (combo box: Italy | France), size
    (radio group: /S | /M), code (read-only text, value "X1").
    """
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(text_pages([["Application form", "Name:", "", "Agree:"]]))))
    page = writer.pages[0]
    font = _helvetica(writer)

    def widget(name: str | None, kind: str | None, rect, **extra) -> DictionaryObject:
        entry = DictionaryObject({_name("/Type"): _name("/Annot"), _name("/Subtype"): _name("/Widget"),
                                  _name("/Rect"): rect, _name("/F"): NumberObject(4),
                                  _name("/P"): page.indirect_reference})
        if name:
            entry[_name("/T")] = TextStringObject(name)
        if kind:
            entry[_name("/FT")] = _name(kind)
        entry.update({_name(key): value for key, value in extra.items()})
        return entry

    look = TextStringObject("/Helv 12 Tf 0 g")
    on, off = _appearance(writer, "0 g 3 3 10 10 re f"), _appearance(writer, "")
    states = lambda state: DictionaryObject({_name("/N"): DictionaryObject({_name(state): on, _name("/Off"): off})})  # noqa: E731
    name = widget("name", "/Tx", _rect(120, 690, 400, 710), **{"/DA": look})
    agree = widget("agree", "/Btn", _rect(120, 650, 136, 666), **{"/V": _name("/Off"), "/AS": _name("/Off"),
                                                                    "/AP": states("/Yes")})
    country = widget("country", "/Ch", _rect(120, 610, 300, 630), **{
        "/Ff": NumberObject(1 << 17), "/DA": look,
        "/Opt": ArrayObject([TextStringObject("Italy"), TextStringObject("France")])})
    code = widget("code", "/Tx", _rect(120, 570, 300, 590), **{"/Ff": NumberObject(1), "/DA": look,
                                                                 "/V": TextStringObject("X1")})
    refs = [writer._add_object(entry) for entry in (name, agree, country, code)]
    size = DictionaryObject({_name("/FT"): _name("/Btn"), _name("/T"): TextStringObject("size"),
                             _name("/Ff"): NumberObject(1 << 15), _name("/V"): _name("/Off")})
    size_ref = writer._add_object(size)
    kids = []
    for index, state in enumerate(("/S", "/M")):
        kid = widget(None, None, _rect(120 + 30 * index, 530, 136 + 30 * index, 546),
                     **{"/AS": _name("/Off"), "/AP": states(state), "/Parent": size_ref})
        kids.append(writer._add_object(kid))
    size[_name("/Kids")] = ArrayObject(kids)
    page[_name("/Annots")] = ArrayObject([*refs, *kids])
    writer._root_object[_name("/AcroForm")] = DictionaryObject({
        _name("/Fields"): ArrayObject([*refs, size_ref]), _name("/DA"): TextStringObject("/Helv 0 Tf 0 g"),
        _name("/DR"): DictionaryObject({_name("/Font"): DictionaryObject({_name("/Helv"): font})})})
    return _bytes(writer)


def scanned_page(lines: tuple[str, ...] = ("Invoice number 4711", "Searchable scanned page")) -> bytes:
    """A page that is only a picture of text (200 dpi, A4-ish): no text layer, as a scanner makes it."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 64)
    except OSError:
        font = ImageFont.load_default(size=64)
    for row, text in enumerate(lines):
        draw.text((150, 300 + 150 * row), text, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PDF", resolution=200)
    return buffer.getvalue()
