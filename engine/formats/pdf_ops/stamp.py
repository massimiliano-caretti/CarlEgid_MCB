"""
Watermarks and encryption.

  watermark(data, text | stamp, pages, opacity, under)
        a text (Helvetica, WinAnsi characters: Latin scripts) drawn diagonally across the page centre in grey at the
        opacity, sized to the page; or the first page of another PDF scaled to fit and centred (drawn as it is: its
        own transparency); over the content (default) or under it
  encrypt(data, password, owner_password, allow)
        AES-256 (pypdf with the `cryptography` package); `allow`: what a reader without the owner password may do
        (print, copy, edit, annotate, fill_forms, assemble, accessibility, print_high), all when omitted
  decrypt(data, password)
        the same document without encryption (the right password is needed: CarlEgid never guesses one)
"""

from __future__ import annotations

import math

from engine.formats.pdf_ops import PdfOpsError, is_encrypted, open_pdf, page_ranges, to_bytes

PERMISSIONS = ("print", "copy", "edit", "annotate", "fill_forms", "assemble", "accessibility", "print_high")
MAX_WATERMARK_CHARS = 200
AVERAGE_WIDTH = 0.55                    # Helvetica's mean glyph width in em, when the metrics table is not there


# --------------------------------------------------------------------------- #
# Watermark
# --------------------------------------------------------------------------- #

def _text_width(text: str, size: float) -> float:
    """The width of the text in Helvetica at `size` points (Adobe's core metrics as shipped with pypdf)."""
    try:
        from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS      # a private table: only the centring needs it

        widths = CORE_FONT_METRICS["Helvetica"].character_widths
        return sum(widths.get(char, widths["default"]) for char in text) * size / 1000
    except (ImportError, KeyError, AttributeError):
        return len(text) * AVERAGE_WIDTH * size


def _escape(text: str) -> bytes:
    try:
        raw = text.encode("cp1252")
    except UnicodeEncodeError:
        raise PdfOpsError("watermark text: only Latin characters can be drawn with the built-in font; for another "
                          "script give a PDF page as the stamp") from None
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _text_stamp(writer, text: str, width: float, height: float, opacity: float):
    """A page of the given size with the text across its diagonal (a new page object of `writer`)."""
    from pypdf.generic import DecodedStreamObject, DictionaryObject, FloatObject, NameObject

    page = writer.add_blank_page(width, height)
    writer.remove_page(page)                          # only its object is used, merged into the real pages
    angle = math.atan2(height, width)
    diagonal = math.hypot(width, height)
    size = max(8.0, min(160.0, 0.75 * diagonal / max(_text_width(text, 1.0), 0.5)))
    shift = _text_width(text, size) / 2
    cos, sin = math.cos(angle), math.sin(angle)
    # origin so the text's middle sits on the page centre (the baseline lowered by a third of the size)
    x = width / 2 - cos * shift + sin * size / 3
    y = height / 2 - sin * shift - cos * size / 3
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    state = DictionaryObject({NameObject("/Type"): NameObject("/ExtGState"), NameObject("/ca"): FloatObject(opacity),
                              NameObject("/CA"): FloatObject(opacity)})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/CgWm"): writer._add_object(font)}),
        NameObject("/ExtGState"): DictionaryObject({NameObject("/CgGs"): writer._add_object(state)})})
    content = (b"q /CgGs gs 0.5 g BT /CgWm %.2f Tf %.5f %.5f %.5f %.5f %.2f %.2f Tm (" % (size, cos, sin, -sin, cos, x, y)
               + _escape(text) + b") Tj ET Q")
    stream = DecodedStreamObject()
    stream.set_data(content)
    page[NameObject("/Contents")] = writer._add_object(stream)
    return page


def watermark(data: bytes, text: str = "", stamp: bytes | None = None, pages=None, opacity: float = 0.25,
              under: bool = False) -> tuple[bytes, int]:
    """(the PDF with the watermark on the chosen pages, how many pages got it)."""
    from pypdf import PdfWriter, Transformation

    text = str(text or "").strip()
    if bool(text) == (stamp is not None):
        raise PdfOpsError("watermark: give a text or a stamp PDF, exactly one")
    if len(text) > MAX_WATERMARK_CHARS:
        raise PdfOpsError(f"watermark text: at most {MAX_WATERMARK_CHARS} characters")
    try:
        opacity = float(opacity)
    except (TypeError, ValueError):
        raise PdfOpsError("opacity: a number from 0.05 to 1") from None
    if not 0.05 <= opacity <= 1:
        raise PdfOpsError("opacity: a number from 0.05 to 1")
    reader = open_pdf(data)
    chosen = page_ranges(pages or "", len(reader.pages))
    writer = PdfWriter(clone_from=reader)
    stamp_page = open_pdf(stamp, "the stamp PDF").pages[0] if stamp is not None else None
    cache: dict[tuple[float, float], object] = {}
    for index in chosen:
        page = writer.pages[index]
        box = page.cropbox
        width, height = float(box.width), float(box.height)
        if stamp_page is None:
            key = (round(width, 1), round(height, 1))
            if key not in cache:
                cache[key] = _text_stamp(writer, text, width, height, opacity)
            overlay, transform = cache[key], Transformation()
        else:
            overlay = stamp_page
            size = stamp_page.cropbox
            scale = min(width / float(size.width), height / float(size.height))
            transform = Transformation().translate(-float(size.left), -float(size.bottom)).scale(scale, scale)
            transform = transform.translate((width - float(size.width) * scale) / 2,
                                            (height - float(size.height) * scale) / 2)
        page.merge_transformed_page(overlay, transform.translate(float(box.left), float(box.bottom)), over=not under)
    return to_bytes(writer), len(chosen)


# --------------------------------------------------------------------------- #
# Encryption
# --------------------------------------------------------------------------- #

def _permissions(allow) -> int:
    from pypdf.constants import UserAccessPermissions as P

    flags = {"print": P.PRINT, "edit": P.MODIFY, "copy": P.EXTRACT, "annotate": P.ADD_OR_MODIFY,
             "fill_forms": P.FILL_FORM_FIELDS, "accessibility": P.EXTRACT_TEXT_AND_GRAPHICS,
             "assemble": P.ASSEMBLE_DOC, "print_high": P.PRINT_TO_REPRESENTATION}
    if allow is None:
        return P.all()
    names = [allow] if isinstance(allow, str) else list(allow)
    names = [part.strip().lower() for name in names for part in str(name).split(",") if part.strip()]
    unknown = [name for name in names if name not in flags]
    if unknown:
        raise PdfOpsError(f"allow: unknown {', '.join(unknown)} (known: {', '.join(PERMISSIONS)})")
    value = P(0)
    for name in names:
        value |= flags[name]
    return value


def encrypt(data: bytes, password: str, owner_password: str | None = None, allow=None) -> bytes:
    from pypdf import PdfWriter

    if not password:
        raise PdfOpsError("encrypt needs a password (the one that opens the PDF)")
    reader = open_pdf(data)
    writer = PdfWriter(clone_from=reader)
    try:
        writer.encrypt(user_password=str(password), owner_password=str(owner_password or password),
                       permissions_flag=_permissions(allow), algorithm="AES-256")
    except (ImportError, NotImplementedError) as error:
        raise PdfOpsError(f"AES-256 encryption needs the cryptography package ({error})") from None
    return to_bytes(writer)


def decrypt(data: bytes, password: str) -> bytes:
    from pypdf import PdfWriter

    if not is_encrypted(data):
        raise PdfOpsError("the PDF is not encrypted: nothing to decrypt")
    reader = open_pdf(data, password=str(password or ""))   # "" opens a file protected only by an owner password
    writer = PdfWriter(clone_from=reader)
    return to_bytes(writer)
