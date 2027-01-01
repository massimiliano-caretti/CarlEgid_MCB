"""
E-book and comic formats beyond EPUB (EPUB itself is in document_loaders.py).

  FB2 / FB2.ZIP / FBZ   FictionBook XML with the standard library: nested <section>s with their titles become
                        "section N · Part > Chapter", the notes body becomes "notes", the description gives title,
                        authors and date; images (base64 <binary>) are skipped
  MOBI / AZW / AZW3 /   a pure-Python reader of the Palm database: the text records (uncompressed or PalmDOC LZ77,
  PRC / PDB             trailing entries removed), the EXTH metadata (title, author, date) and parts at the page
                        breaks and headings; KF8 (AZW3) text is read the same way. HUFF/CDIC compression, eReader
                        PDB and anything the reader cannot decode go to Calibre (ebook-convert -> EPUB), then MuPDF
                        (mutool, MOBI only). DRM (encryption field of the MOBI header, KFX DRMION containers) is
                        detected and reported: CarlEgid never tries to remove it
  CBZ / CBR / CB7 / CBT comics: the pages are images inside an archive (zip / rar / 7z / tar), read by the safe
                        extractor; the loader lists the pages (as pages without text: OCR candidates, at most
                        MAX_COMIC_PAGES) and the ComicInfo.xml metadata; the knowledge index reads them through its
                        OCR engine (engine/knowledge/ocr.py: Tesseract or the vision model) with comic_page_images()
  DjVu                  the text layer with djvutxt (DjVuLibre; one S-expression per page, so a page without
                        text keeps its place and is listed as such), else Calibre, else a message
  CHM                   the help file extracted by the safe extractor (7-Zip), pages in the order of its table of
                        contents (.hhc) with their titles, else Calibre
  HTMLZ / TXTZ          Calibre's zipped HTML / text: read directly
  LIT LRF RB SNB TCR    Calibre only (ebook-convert -> EPUB)
  PML AZW4
"""

from __future__ import annotations

import logging
import re
import struct
import tempfile
from pathlib import Path

from engine.knowledge.loaders.documents import (LINES_PER_TEXT_SECTION, LoadedDocument, Section, _iso_date, html_text,
                                               load_epub_document, markdown_table)
from engine.formats.common.programs import djvu_pages, ebook_convert, has_program, missing_message, mutool_pages
from engine.formats.common.safety import DrmProtected, FormatUnavailable, SafeZip, UnsafeDocument, safe_xml

logger = logging.getLogger(__name__)

MAX_COMIC_PAGES = 300                    # comic pages listed as OCR candidates (the index has its own OCR page cap)
MAX_MUTOOL_PAGES = 2000
MAX_EBOOK_TEXT_BYTES = 128 * 1024 * 1024  # decompressed text of one MOBI (books are a few MB)
COMIC_EXTENSIONS = {".cbz", ".cbr", ".cb7", ".cbt"}
COMIC_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".jp2", ".avif"}


def _converted_epub(path: Path, extractor: str) -> LoadedDocument:
    """path converted by Calibre to EPUB in a temporary folder, read by the EPUB reader."""
    with tempfile.TemporaryDirectory(prefix="carlegid-ebook-") as tmp:
        document = load_epub_document(ebook_convert(path, Path(tmp)))
    document.extractor = extractor
    return document


def load_calibre_document(path: Path) -> LoadedDocument:
    """Formats only Calibre reads (LIT, LRF, RB, SNB, TCR, PML, AZW4...): ebook-convert to EPUB."""
    return _converted_epub(path, "calibre")


def _mutool_document(path: Path, extractor: str) -> LoadedDocument:
    with tempfile.TemporaryDirectory(prefix="carlegid-mutool-") as tmp:
        pages = mutool_pages(path, Path(tmp), MAX_MUTOOL_PAGES)
    sections = [Section(text, f"page {number}") for number, text in enumerate(pages, 1) if len(text.strip()) >= 20]
    empty = [number for number, text in enumerate(pages, 1) if len(text.strip()) < 20]
    return LoadedDocument(sections, pages_without_text=empty, extractor=extractor)


# ---------------------------------------------------------------------------
# FictionBook (FB2)
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _fb2_text(element) -> str:
    """Text of an FB2 block: paragraphs on their own lines, poems verse by verse, tables as Markdown."""
    name = _local(element.tag)
    if name == "table":
        rows = [[" ".join("".join(cell.itertext()).split()) for cell in row if _local(cell.tag) in ("td", "th")]
                for row in element if _local(row.tag) == "tr"]
        return markdown_table(rows)
    if name == "empty-line":
        return ""
    if name in ("poem", "stanza", "cite", "epigraph", "annotation"):
        return "\n".join(part for part in (_fb2_text(child) for child in element) if part is not None)
    if name == "image":
        return None
    text = " ".join("".join(element.itertext()).split())
    return text


def _fb2_sections(body, label: str, sections: list[Section], counter: list[int], trail: list[str]) -> None:
    for child in body:
        if _local(child.tag) != "section":
            continue
        title = next((" ".join("".join(t.itertext()).split()) for t in child if _local(t.tag) == "title"), "")
        here = [*trail, title[:60]] if title else trail
        blocks = [text for t in child if _local(t.tag) not in ("section", "title")
                  for text in [_fb2_text(t)] if text]
        if blocks or title:
            counter[0] += 1
            heading = " > ".join(here)
            text = "\n".join(([title] if title else []) + blocks)
            if blocks:
                where = f"{label} {counter[0]}" if label == "section" else label
                sections.append(Section(text, f"{where} · {heading[:100]}" if heading else where))
        _fb2_sections(child, label, sections, counter, here)


def fb2_document(data: bytes) -> LoadedDocument:
    # The images (base64 <binary> elements) can be most of the file: dropped before parsing
    data = re.sub(rb"<binary\b[^>]*>.*?</binary>", b"", data, flags=re.DOTALL)
    root = safe_xml(data)
    if _local(root.tag) != "FictionBook":
        raise ValueError("not a FictionBook (FB2) document: invalid root element")
    sections: list[Section] = []
    counter = [0]
    for body in (child for child in root if _local(child.tag) == "body"):
        label = "notes" if (body.get("name") or "").lower() in ("notes", "comments", "footnotes") else "section"
        intro = [text for child in body if _local(child.tag) in ("title", "epigraph") for text in [_fb2_text(child)] if text]
        if intro and label == "section" and not sections:
            sections.append(Section("\n".join(intro), "title page"))
        _fb2_sections(body, label, sections, counter, [])
    title = author = date = ""
    info = next((element for element in root.iter() if _local(element.tag) == "title-info"), None)
    if info is not None:
        for element in info:
            name = _local(element.tag)
            if name == "book-title" and not title:
                title = " ".join("".join(element.itertext()).split())
            elif name == "author" and not author:
                parts = {_local(part.tag): (part.text or "").strip() for part in element}
                author = " ".join(p for p in (parts.get("first-name"), parts.get("middle-name"), parts.get("last-name")) if p) \
                    or parts.get("nickname", "")
            elif name == "date" and not date:
                date = _iso_date(element.get("value") or element.text or "")
    if info is not None and not sections:
        annotation = next((element for element in info if _local(element.tag) == "annotation"), None)
        if annotation is not None and _fb2_text(annotation):
            sections.append(Section(_fb2_text(annotation), "annotation"))
    return LoadedDocument(sections, title, date, [], author, "fb2-xml")


def load_fb2_document(path: Path) -> LoadedDocument:
    """FB2, or a zip holding one (.fb2.zip / .fbz)."""
    head = path.read_bytes()[:4] if path.stat().st_size >= 4 else b""
    if head.startswith(b"PK"):
        with SafeZip(path) as archive:
            inner = next((name for name in archive.namelist() if name.lower().endswith(".fb2")), None)
            if inner is None:
                raise ValueError("the zip holds no .fb2 book")
            return fb2_document(archive.read(inner))
    return fb2_document(path.read_bytes())


# ---------------------------------------------------------------------------
# MOBI / AZW / AZW3 / PRC / PDB (Palm database)
# ---------------------------------------------------------------------------

class MobiNeedsConverter(ValueError):
    """The book is valid but its text cannot be decoded here (HUFF/CDIC compression, eReader, Topaz...)."""


class NotAnEbook(ValueError):
    """Not a Palm database e-book (a .pdb can be a protein structure or debug symbols): never handed to a converter."""


# Palm database e-books Calibre reads but this reader does not: eReader, zTXT, Plucker
PALM_EBOOK_TYPES = {b"PNRdPPrs", b"zTXTGPlm", b"DataPlkr"}


def palmdoc_decompress(data: bytes, limit: int) -> bytes:
    """PalmDOC LZ77 decompression (bounded: UnsafeDocument beyond limit bytes, ValueError on corrupt data)."""
    out = bytearray()
    index, size = 0, len(data)
    while index < size:
        byte = data[index]
        index += 1
        if byte == 0 or 0x09 <= byte <= 0x7F:
            out.append(byte)
        elif byte <= 0x08:
            out += data[index:index + byte]
            index += byte
        elif byte <= 0xBF:
            if index >= size:
                break
            pair = (byte << 8) | data[index]
            index += 1
            distance, length = (pair >> 3) & 0x7FF, (pair & 0x07) + 3
            if distance == 0 or distance > len(out):
                raise ValueError("corrupt PalmDOC data (invalid back reference)")
            for _ in range(length):
                out.append(out[-distance])
        else:
            out += b" " + bytes([byte ^ 0x80])
        if len(out) > limit:
            raise UnsafeDocument("decompressed text too large (possible decompression bomb)")
    return bytes(out)


def _trailing_size(record: bytes, flags: int) -> int:
    """Bytes of the trailing entries at the end of a MOBI text record (extra data flags of the header)."""
    def entry(size: int) -> int:
        value, shift = 0, 0
        while size > 0:
            byte = record[size - 1]
            value |= (byte & 0x7F) << shift
            shift += 7
            size -= 1
            if byte & 0x80 or shift >= 28:
                break
        return value

    total, bits = 0, flags >> 1
    while bits:
        if bits & 1:
            total += entry(len(record) - total)
        bits >>= 1
    if flags & 1 and len(record) > total:
        total += (record[len(record) - total - 1] & 0x3) + 1
    return min(total, len(record))


def _mobi_parts(markup: str) -> list[Section]:
    """Parts of the book at the page breaks and the main headings, located "part N · heading"."""
    pieces = re.split(r"<mbp:pagebreak[^>]*>|(?=<h[12][\s>])", markup, flags=re.IGNORECASE)
    sections = []
    for piece in pieces:
        text = html_text(piece)
        if not text.strip():
            continue
        heading = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", piece, re.IGNORECASE | re.DOTALL)
        title = " ".join(re.sub(r"<[^>]+>", " ", heading.group(1)).split()) if heading else ""
        number = len(sections) + 1
        sections.append(Section(text, f"part {number}" + (f" · {title[:60]}" if title else "")))
    return sections


def mobi_document(data: bytes) -> LoadedDocument:
    """Text and metadata of a Palm database e-book (MOBI 6 / KF8 / PalmDOC)."""
    if data.startswith(b"\xeaDRMION\xee"):
        raise DrmProtected("this Kindle book (KFX DRMION)")
    if data.startswith(b"TPZ") or data[:4] == b"CONT":
        raise MobiNeedsConverter("Topaz / KFX Kindle format")
    if len(data) < 78 + 8:
        raise NotAnEbook("not a Palm database e-book: truncated header")
    kind = data[60:68]
    count = struct.unpack(">H", data[76:78])[0]
    if count < 2 or 78 + 8 * count > len(data):
        raise NotAnEbook("not a Palm database e-book: invalid record list")
    offsets = [struct.unpack(">I", data[78 + 8 * i:82 + 8 * i])[0] for i in range(count)] + [len(data)]
    if any(b < a for a, b in zip(offsets, offsets[1:])) or offsets[0] >= len(data):
        raise NotAnEbook("not a Palm database e-book: invalid record offsets")
    record = lambda number: data[offsets[number]:offsets[number + 1]]   # noqa: E731
    header = record(0)
    if kind in PALM_EBOOK_TYPES:
        raise MobiNeedsConverter(f"Palm e-book of type {kind.decode('latin-1', 'replace')!r}")
    if kind not in (b"BOOKMOBI", b"TEXtREAd"):
        raise NotAnEbook(f"not a Palm database e-book (type {kind.decode('latin-1', 'replace')!r})")
    compression, text_length, text_records = struct.unpack(">HxxIH", header[:10])
    if text_length > MAX_EBOOK_TEXT_BYTES:
        raise UnsafeDocument(f"declared text too large ({text_length:,} bytes)")
    encoding, flags, title, author, date = "cp1252", 0, "", "", ""
    if kind == b"BOOKMOBI":
        if struct.unpack(">H", header[12:14])[0] != 0:
            raise DrmProtected("this MOBI/AZW book")
        if header[16:20] == b"MOBI":
            mobi_length, codepage = struct.unpack(">I", header[20:24])[0], struct.unpack(">I", header[28:32])[0]
            encoding = "utf-8" if codepage == 65001 else "cp1252"
            if mobi_length >= 0xE4 and len(header) >= 0xF4:
                flags = struct.unpack(">H", header[0xF2:0xF4])[0]
            name_offset, name_length = struct.unpack(">II", header[0x54:0x5C])
            title = header[name_offset:name_offset + name_length].decode(encoding, errors="replace")
            exth = 16 + mobi_length
            if struct.unpack(">I", header[0x80:0x84])[0] & 0x40 and header[exth:exth + 4] == b"EXTH":
                entries = struct.unpack(">I", header[exth + 8:exth + 12])[0]
                position = exth + 12
                for _ in range(min(entries, 1000)):
                    if position + 8 > len(header):
                        break
                    key, size = struct.unpack(">II", header[position:position + 8])
                    if size < 8:
                        break
                    value = header[position + 8:position + size].decode(encoding, errors="replace").strip()
                    if key == 100 and not author:
                        author = value
                    elif key == 503 and value:
                        title = value
                    elif key == 106 and not date:
                        date = _iso_date(value)
                    position += size
    else:
        title = data[:32].split(b"\x00", 1)[0].decode("cp1252", errors="replace")
    if compression not in (1, 2):
        raise MobiNeedsConverter("HUFF/CDIC compression" if compression == 17480 else f"compression {compression}")
    text = bytearray()
    for number in range(1, min(text_records, count - 1) + 1):
        chunk = record(number)
        chunk = chunk[:len(chunk) - _trailing_size(chunk, flags)] if flags else chunk
        text += palmdoc_decompress(chunk, MAX_EBOOK_TEXT_BYTES) if compression == 2 else chunk
        if len(text) > MAX_EBOOK_TEXT_BYTES:
            raise UnsafeDocument("decompressed text too large")
    content = bytes(text).decode(encoding, errors="replace")
    if kind == b"TEXtREAd" and "<" not in content[:2000]:
        lines = content.splitlines()
        sections = [Section("\n".join(lines[i:i + LINES_PER_TEXT_SECTION]), f"lines {i + 1}-{min(i + LINES_PER_TEXT_SECTION, len(lines))}")
                    for i in range(0, len(lines), LINES_PER_TEXT_SECTION) if "".join(lines[i:i + LINES_PER_TEXT_SECTION]).strip()]
    else:
        sections = _mobi_parts(content)
    return LoadedDocument(sections, title.strip(), date, [], author, "mobi")


def _plain_text_document(path: Path) -> LoadedDocument | None:
    """A .pdb that is plain text (Protein Data Bank structures are): read as text; None when it is binary."""
    head = path.read_bytes()[:4096]
    if not head or b"\x00" in head:
        return None
    from engine.knowledge.loaders.documents import load_text

    return LoadedDocument(load_text(path), extractor="text")


def load_mobi_document(path: Path) -> LoadedDocument:
    """The pure reader first; Calibre, then MuPDF, for the e-books it cannot decode."""
    try:
        return mobi_document(path.read_bytes())
    except NotAnEbook:
        text = _plain_text_document(path) if path.suffix.lower() == ".pdb" else None
        if text is not None:
            return text
        raise
    except MobiNeedsConverter as exc:
        reason = str(exc)
    except (ValueError, struct.error) as exc:
        if isinstance(exc, (DrmProtected, UnsafeDocument)):
            raise
        reason = f"the text records could not be decoded ({exc})"
    logger.info("MOBI reader could not read %s (%s): trying the conversion programs", path.name, reason)
    if has_program("calibre"):
        return _converted_epub(path, "calibre")
    if has_program("mupdf") and path.suffix.lower() in (".mobi", ".prc", ".azw"):
        return _mutool_document(path, "mutool")
    raise FormatUnavailable(f"{path.name}: {reason}; " + missing_message(("calibre",), path.suffix.lower()))


# ---------------------------------------------------------------------------
# Comics (CBZ / CBR / CB7 / CBT)
# ---------------------------------------------------------------------------

def _natural(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def is_comic_book(path: Path) -> bool:
    return path.suffix.lower() in COMIC_EXTENSIONS


def _comic_page_names(names: list[str]) -> list[str]:
    pages = [name for name in names if Path(name).suffix.lower() in COMIC_IMAGES
             and not any(part.startswith((".", "__MACOSX")) for part in Path(name).parts)]
    return sorted(pages, key=_natural)


def _comic_info(markup: bytes) -> tuple[Section | None, str, str, str]:
    """(section with the metadata, title, author, date) of a ComicInfo.xml."""
    try:
        root = safe_xml(markup)
    except Exception as exc:                            # metadata only: the pages are still listed
        logger.info("ComicInfo.xml not read: %s", exc)
        return None, "", "", ""
    values = {_local(child.tag): " ".join((child.text or "").split()) for child in root}
    series, number, title = values.get("Series", ""), values.get("Number", ""), values.get("Title", "")
    full_title = " ".join(p for p in (series, f"#{number}" if number else "", f"- {title}" if title and series else title) if p)
    lines = [f"{key}: {values[key]}" for key in ("Series", "Number", "Title", "Writer", "Penciller", "Publisher",
                                                  "Year", "Genre", "LanguageISO", "Summary") if values.get(key)]
    date = f"{values.get('Year', '')}-{int(values.get('Month') or 1):02d}-{int(values.get('Day') or 1):02d}" \
        if values.get("Year", "").isdigit() and (values.get("Month") or "1").isdigit() and (values.get("Day") or "1").isdigit() else ""
    return (Section("\n".join(lines), "comic information") if lines else None), full_title, values.get("Writer", ""), _iso_date(date)


def load_comic_document(path: Path) -> LoadedDocument:
    """The pages of a comic as OCR candidates (images), plus its ComicInfo.xml metadata."""
    from engine.tools.files.inspect import ArchiveError, ArchiveUnsafe, list_archive, safe_extract

    info = None
    try:
        if path.suffix.lower() == ".cbz":
            with SafeZip(path) as archive:
                names = archive.namelist()
                found = next((name for name in names if Path(name).name.lower() == "comicinfo.xml"), None)
                info = archive.read(found, 4 * 1024 * 1024) if found else None
        else:
            names = [member.name for member in list_archive(path) if member.kind == "file"]
            found = next((name for name in names if Path(name).name.lower() == "comicinfo.xml"), None)
            if found:
                with tempfile.TemporaryDirectory(prefix="carlegid-comic-") as tmp:
                    report = safe_extract(path, Path(tmp))
                    target = next((f for f in report.files if f.name.lower() == "comicinfo.xml"), None)
                    info = target.read_bytes()[:4 * 1024 * 1024] if target else None
    except ArchiveUnsafe as exc:
        raise UnsafeDocument(f"comic archive refused: {exc}") from exc
    except ArchiveError as exc:
        raise FormatUnavailable(f"the comic {path.name} cannot be opened here: {exc}") from exc
    pages = _comic_page_names(names)
    section, title, author, date = _comic_info(info) if info else (None, "", "", "")
    return LoadedDocument([section] if section else [], title, date, list(range(1, min(len(pages), MAX_COMIC_PAGES) + 1)),
                          author, "comic")


def comic_page_images(path: Path, folder: Path) -> list[Path]:
    """The page images of a comic, safely extracted into folder, in reading order (for the OCR engines)."""
    from engine.tools.files.inspect import ArchiveUnsafe, safe_extract

    try:
        report = safe_extract(path, folder)
    except ArchiveUnsafe as exc:
        raise UnsafeDocument(f"comic archive refused: {exc}") from exc
    by_name = {file.relative_to(folder).as_posix(): file for file in report.files}
    return [by_name[name] for name in _comic_page_names(list(by_name))][:MAX_COMIC_PAGES]


# ---------------------------------------------------------------------------
# DjVu
# ---------------------------------------------------------------------------

def load_djvu_document(path: Path) -> LoadedDocument:
    if has_program("djvulibre"):
        with tempfile.TemporaryDirectory(prefix="carlegid-djvu-") as tmp:
            pages = djvu_pages(path, Path(tmp))             # one string per page, "" for a page without text
        sections = [Section(text.strip(), f"page {number}") for number, text in enumerate(pages, 1) if len(text.strip()) >= 20]
        empty = [number for number, text in enumerate(pages, 1) if len(text.strip()) < 20]
        return LoadedDocument(sections, pages_without_text=empty, extractor="djvutxt")
    if has_program("calibre"):
        return _converted_epub(path, "calibre")
    raise FormatUnavailable(missing_message(("djvulibre", "calibre"), path.suffix.lower()))


# ---------------------------------------------------------------------------
# CHM (Microsoft compiled HTML help)
# ---------------------------------------------------------------------------

def _decode_html(data: bytes) -> str:
    declared = re.search(rb"charset=[\"']?([\w-]+)", data[:4000], re.IGNORECASE)
    for codec in ([declared.group(1).decode("ascii", "ignore")] if declared else []) + ["utf-8", "cp1252"]:
        try:
            return data.decode(codec)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def chm_toc(markup: str) -> list[tuple[str, str]]:
    """(title, page path) in the order of a .hhc table of contents (<param name="Name"> / <param name="Local">)."""
    entries = []
    for block in re.findall(r"<object[^>]*>(.*?)</object>", markup, re.IGNORECASE | re.DOTALL):
        params = {name.lower(): value for name, value in
                  re.findall(r"<param\s+name=\"([^\"]+)\"\s+value=\"([^\"]*)\"", block, re.IGNORECASE)}
        if params.get("local"):
            entries.append((params.get("name", ""), params["local"].split("#", 1)[0].replace("\\", "/")))
    return entries


def load_chm_document(path: Path) -> LoadedDocument:
    from engine.tools.files.inspect import ArchiveError, ArchiveUnsafe, safe_extract

    with tempfile.TemporaryDirectory(prefix="carlegid-chm-") as tmp:
        folder = Path(tmp)
        try:
            report = safe_extract(path, folder)
        except ArchiveUnsafe as exc:
            raise UnsafeDocument(f"CHM file refused: {exc}") from exc
        except ArchiveError as exc:
            if has_program("calibre"):
                return _converted_epub(path, "calibre")
            raise FormatUnavailable(missing_message(("7z", "calibre"), path.suffix.lower())) from exc
        files = {file.relative_to(folder).as_posix().lower(): file for file in report.files}
        pages = [name for name in sorted(files, key=_natural) if name.endswith((".htm", ".html"))
                 and not Path(name).name.startswith(("#", "$"))]
        toc_file = next((files[name] for name in sorted(files) if name.endswith(".hhc")), None)
        order: list[tuple[str, str]] = []
        listed: set[str] = set()                          # the pages already in `order` (a help file has thousands)
        if toc_file is not None:
            for title, local in chm_toc(_decode_html(toc_file.read_bytes())):
                name = local.lstrip("/").lower()
                if name in files and name not in listed:
                    order.append((title, name))
                    listed.add(name)
        order += [("", name) for name in pages if name not in listed]
        sections = []
        for title, name in order:
            markup = _decode_html(files[name].read_bytes())
            text = html_text(markup)
            if not text.strip():
                continue
            if not title:
                found = re.search(r"<title[^>]*>(.*?)</title>", markup, re.IGNORECASE | re.DOTALL)
                title = " ".join(found.group(1).split()) if found else ""
            sections.append(Section(text, f"page {len(sections) + 1}" + (f" · {title[:60]}" if title else "")))
    return LoadedDocument(sections, extractor="chm")


# ---------------------------------------------------------------------------
# HTMLZ / TXTZ (Calibre's zipped HTML and text)
# ---------------------------------------------------------------------------

def load_htmlz_document(path: Path) -> LoadedDocument:
    with SafeZip(path) as archive:
        names = archive.namelist()
        main = next((n for n in names if n.lower() in ("index.html", "index.htm", "index.txt", "index.text")), None) \
            or next((n for n in names if n.lower().endswith((".html", ".htm", ".txt"))), None)
        if main is None:
            raise ValueError("the archive holds no HTML or text file")
        content = _decode_html(archive.read(main))
        title = author = date = ""
        opf = next((n for n in names if n.lower().endswith(".opf")), None)
        if opf:
            try:
                root = safe_xml(archive.read(opf, 4 * 1024 * 1024))
                values = {_local(e.tag): (e.text or "").strip() for e in root.iter() if _local(e.tag) in ("title", "creator", "date")}
                title, author, date = values.get("title", ""), values.get("creator", ""), _iso_date(values.get("date", ""))
            except Exception as exc:                    # metadata only
                logger.info("metadata.opf not read: %s", exc)
    if main.lower().endswith((".html", ".htm")):
        sections = _mobi_parts(content)
    else:
        lines = content.splitlines()
        sections = [Section("\n".join(lines[i:i + LINES_PER_TEXT_SECTION]), f"lines {i + 1}-{min(i + LINES_PER_TEXT_SECTION, len(lines))}")
                    for i in range(0, len(lines), LINES_PER_TEXT_SECTION) if "".join(lines[i:i + LINES_PER_TEXT_SECTION]).strip()]
    return LoadedDocument(sections, title, date, [], author, "htmlz")
