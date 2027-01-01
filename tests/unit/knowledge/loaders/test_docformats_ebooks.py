"""
Document formats, e-book group: EPUB 3 with nav / EPUB 2 with NCX titles, footnotes, DRM detection; FB2 and FB2.ZIP;
the pure MOBI / PalmDOC reader (trailing entries, EXTH metadata, DRM, KFX, non-e-book .pdb); comics (pages as OCR
candidates, ComicInfo, the OCR path with a fake vision engine, Tesseract when installed); CHM; DjVu through a fake
djvutxt; HTMLZ; Calibre conversions when Calibre is installed. Hostile zips and XML are refused.
"""

from __future__ import annotations

import asyncio
import io
import struct
import zipfile
from pathlib import Path

import pytest

from engine.knowledge.loaders import documents as loaders
from engine.knowledge.loaders import ebooks as ebook_loaders
from engine.formats.common import programs as format_programs
from engine.knowledge.loaders.documents import load_document, load_document_full
from engine.knowledge.loaders.ebooks import mobi_document, palmdoc_decompress
from engine.formats.common.safety import DrmProtected, FormatUnavailable, UnsafeDocument

CONTAINER = ('<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
             '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')


def make_epub(path: Path, opf: str, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OEBPS/content.opf", opf)
        for name, content in files.items():
            archive.writestr(name, content)
    return path


EPUB3_OPF = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
             '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Night sea</dc:title><dc:creator>Someone</dc:creator></metadata>'
             '<manifest><item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
             '<item id="a" href="text/a.xhtml" media-type="application/xhtml+xml"/><item id="b" href="text/b.xhtml" media-type="application/xhtml+xml"/>'
             '</manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
EPUB3_FILES = {
    "OEBPS/nav.xhtml": '<!DOCTYPE html><html xmlns:epub="http://www.idpf.org/2007/ops"><body><nav epub:type="toc"><ol>'
                       '<li><a href="text/a.xhtml">Departure &amp; wind</a></li><li><a href="text/b.xhtml#top">Arrival</a></li></ol></nav>'
                       '<nav epub:type="landmarks"><a href="text/b.xhtml">Wrong</a></nav></body></html>',
    "OEBPS/text/a.xhtml": "<html><head><title>untitled</title></head><body><p>We left at dawn.<a href='#n1'>1</a></p>"
                          "<aside epub:type='footnote' id='n1'>Dawn was at six.</aside></body></html>",
    "OEBPS/text/b.xhtml": "<html><body><h2>ignored heading</h2><p>We arrived at night.</p></body></html>",
}


def test_epub3_nav_titles_spine_order_and_footnotes(tmp_path):
    document = load_document_full(make_epub(tmp_path / "sea.epub", EPUB3_OPF, EPUB3_FILES))
    assert [s.location for s in document.sections] == ["chapter 1 · Departure & wind", "chapter 2 · Arrival"]
    assert "[Note] Dawn was at six." in document.sections[0].text and document.author == "Someone"


def test_epub2_ncx_titles(tmp_path):
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata/>'
           '<manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
           '<item id="c1" href="c1.html" media-type="application/xhtml+xml"/></manifest><spine toc="ncx"><itemref idref="c1"/></spine></package>')
    ncx = ('<?xml version="1.0"?><!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">'
           '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap><navPoint id="p1"><navLabel><text>The First Chapter</text>'
           '</navLabel><content src="c1.html#start"/></navPoint></navMap></ncx>')
    document = load_document_full(make_epub(tmp_path / "old.epub", opf, {"OEBPS/toc.ncx": ncx, "OEBPS/c1.html": "<p>Once upon a time.</p>"}))
    assert [s.location for s in document.sections] == ["chapter 1 · The First Chapter"]


def test_epub_drm_detected_but_font_obfuscation_is_fine(tmp_path):
    def encryption(algorithm: str, uri: str) -> str:
        return ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
                f'<enc:EncryptedData><enc:EncryptionMethod Algorithm="{algorithm}"/><enc:CipherData>'
                f'<enc:CipherReference URI="{uri}"/></enc:CipherData></enc:EncryptedData></encryption>')

    locked = make_epub(tmp_path / "locked.epub", EPUB3_OPF,
                       {**EPUB3_FILES, "META-INF/encryption.xml": encryption("http://www.w3.org/2001/04/xmlenc#aes128-cbc", "OEBPS/text/a.xhtml")})
    with pytest.raises(DrmProtected) as error:
        load_document(locked)
    assert "DRM" in str(error.value) and "does not remove" in str(error.value)
    adept = make_epub(tmp_path / "adept.epub", EPUB3_OPF, {**EPUB3_FILES, "META-INF/rights.xml": "<rights/>"})
    with pytest.raises(DrmProtected):
        load_document(adept)
    fonts = make_epub(tmp_path / "fonts.epub", EPUB3_OPF,
                      {**EPUB3_FILES, "META-INF/encryption.xml": encryption("http://www.idpf.org/2008/embedding", "OEBPS/font.otf")})
    assert len(load_document(fonts)) == 2
    # the import report files DRM under "password-protected"
    from engine.knowledge.knowledge_index import REPORT_PASSWORD, classify_import_error
    assert classify_import_error(DrmProtected("this EPUB"))[0] == REPORT_PASSWORD


def test_hostile_epub_xml_and_zip_bomb_are_refused(tmp_path):
    bomb_opf = ('<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">]>'
                '<package xmlns="http://www.idpf.org/2007/opf"><metadata/><manifest/><spine/></package>')
    with pytest.raises(UnsafeDocument):
        load_document(make_epub(tmp_path / "laughs.epub", bomb_opf, {}))
    utf16 = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
             '<package xmlns="http://www.idpf.org/2007/opf"/>').encode("utf-16")
    path = tmp_path / "xxe.epub"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OEBPS/content.opf", utf16)
    with pytest.raises(UnsafeDocument):
        load_document(path)
    bomb = tmp_path / "bomb.epub"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OEBPS/huge.xhtml", b"\0" * (24 * 1024 * 1024))
    with pytest.raises(UnsafeDocument):
        load_document(bomb)


FB2 = """<?xml version="1.0" encoding="windows-1251"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info><genre>prose</genre><author><first-name>Anton</first-name><last-name>Chekhov</last-name></author>
<book-title>Short stories</book-title><date value="1903-01-01">1903</date></title-info></description>
<body><title><p>Short stories</p></title>
<section><title><p>Part one</p></title>
<section><title><p>The lady</p></title><p>She walked <emphasis>along</emphasis> the pier.</p><empty-line/>
<poem><stanza><v>Line one</v><v>Line two</v></stanza></poem><p>Note<a l:href="#n1">1</a></p></section>
</section></body>
<body name="notes"><section id="n1"><title><p>1</p></title><p>Yalta, 1899.</p></section></body>
<binary id="cover.jpg" content-type="image/jpeg">/9j/4AAQSkZJRgABAQAAAQABAAD</binary>
</FictionBook>"""


def test_fb2_sections_notes_and_metadata(tmp_path):
    path = tmp_path / "stories.fb2"
    path.write_bytes(FB2.encode("cp1251"))
    document = load_document_full(path)
    assert document.extractor == "fb2-xml" and document.title == "Short stories" and document.author == "Anton Chekhov"
    assert document.date == "1903-01-01"
    locations = [s.location for s in document.sections]
    assert "section 2 · Part one > The lady" in locations and any(loc.startswith("notes") for loc in locations)
    lady = next(s for s in document.sections if s.location.endswith("The lady")).text
    assert "She walked along the pier." in lady and "Line one\nLine two" in lady and "/9j/" not in lady
    zipped = tmp_path / "stories.fb2.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("stories.fb2", FB2.encode("cp1251"))
    assert loaders.document_suffix(zipped) == ".fb2.zip" and loaders.extractor_for(zipped).name == "fb2-xml"
    assert load_document_full(zipped).title == "Short stories"
    hostile = tmp_path / "evil.fb2"
    hostile.write_text('<?xml version="1.0"?><!DOCTYPE f [<!ENTITY e SYSTEM "file:///etc/passwd">]><FictionBook>&e;</FictionBook>')
    with pytest.raises(UnsafeDocument):
        load_document(hostile)


# --------------------------------------------------------------------------- #
# MOBI / PalmDOC
# --------------------------------------------------------------------------- #

def palmdoc_literal(data: bytes) -> bytes:
    """A valid PalmDOC stream (literals only: bytes 0x09-0x7f as they are, the others after a 0x01 count)."""
    out = bytearray()
    for byte in data:
        out += bytes([byte]) if byte == 0 or 0x09 <= byte <= 0x7F else bytes([1, byte])
    return bytes(out)


def make_mobi(text: str, *, encryption: int = 0, compression: int = 2, title: str = "Fallback", author: str = "Ada",
              exth_title: str = "Sea Book", trailing: bool = True, kind: bytes = b"BOOKMOBI") -> bytes:
    raw = text.encode("utf-8")
    chunks = [raw[i:i + 4096] for i in range(0, len(raw), 4096)]
    records = []
    for chunk in chunks:
        body = palmdoc_literal(chunk) if compression == 2 else chunk
        records.append(body + (b"XY\x83" if trailing else b""))     # a trailing entry of 3 bytes (size includes itself)
    exth_records = b"".join(struct.pack(">II", key, 8 + len(value)) + value
                            for key, value in ((100, author.encode()), (503, exth_title.encode())))
    exth = b"EXTH" + struct.pack(">II", 12 + len(exth_records), 2) + exth_records
    mobi = bytearray(0xE8)
    mobi[0:4] = b"MOBI"
    struct.pack_into(">I", mobi, 4, 0xE8)
    struct.pack_into(">I", mobi, 12, 65001)
    name = title.encode()
    name_offset = 16 + 0xE8 + len(exth)
    struct.pack_into(">II", mobi, 0x54 - 16, name_offset, len(name))
    struct.pack_into(">I", mobi, 0x80 - 16, 0x40)
    struct.pack_into(">H", mobi, 0xF2 - 16, 0b10 if trailing else 0)
    record0 = struct.pack(">HHIHHHH", compression, 0, len(raw), len(records), 4096, encryption, 0) + bytes(mobi) + exth + name
    all_records = [record0, *records]
    header = bytearray(78)
    header[0:len(b"sea_book")] = b"sea_book"
    header[60:68] = kind
    struct.pack_into(">H", header, 76, len(all_records))
    offset = 78 + 8 * len(all_records) + 2
    table = b""
    for index, record in enumerate(all_records):
        table += struct.pack(">II", offset, index)
        offset += len(record)
    return bytes(header) + table + b"\0\0" + b"".join(all_records)


BOOK_HTML = ("<html><body><h1>Chapter One</h1><p>The sea was calm. Caffè on deck.</p><mbp:pagebreak/>"
             "<h1>Chapter Two</h1><p>" + "Waves rose. " * 600 + "</p></body></html>")


def test_palmdoc_back_references_and_bomb_limit():
    pair = 0x8000 | (3 << 3) | (3 - 3)                     # distance 3, length 3
    assert palmdoc_decompress(b"abc" + bytes([pair >> 8, pair & 0xFF]), 100) == b"abcabc"
    assert palmdoc_decompress(b"a\xe2", 100) == b"a b"            # 0xC0-0xFF: space + character
    with pytest.raises(ValueError):
        palmdoc_decompress(bytes([0x80, 0x50]), 100)              # a reference before the start
    with pytest.raises(UnsafeDocument):
        palmdoc_decompress(b"abc" + bytes([0x80 | 0x00, (3 << 3) | 7]) * 50, 100)


def test_pure_mobi_reader_text_metadata_and_parts(tmp_path):
    path = tmp_path / "sea.mobi"
    path.write_bytes(make_mobi(BOOK_HTML))
    document = load_document_full(path)
    assert document.extractor == "mobi" and document.title == "Sea Book" and document.author == "Ada"
    assert [s.location for s in document.sections] == ["part 1 · Chapter One", "part 2 · Chapter Two"]
    assert "Caffè on deck." in document.sections[0].text and "XY" not in "".join(s.text for s in document.sections)
    assert document.sections[1].text.count("Waves rose.") == 600          # text across several records
    uncompressed = tmp_path / "plain.azw3"
    uncompressed.write_bytes(make_mobi(BOOK_HTML, compression=1, trailing=False))
    assert load_document_full(uncompressed).sections[0].text.startswith("Chapter One")


def test_mobi_drm_kfx_and_non_ebook_pdb(tmp_path):
    with pytest.raises(DrmProtected):
        mobi_document(make_mobi(BOOK_HTML, encryption=2))
    kfx = tmp_path / "book.azw"
    kfx.write_bytes(b"\xeaDRMION\xee" + b"\0" * 200)
    with pytest.raises(DrmProtected):
        load_document(kfx)
    protein = tmp_path / "1abc.pdb"
    protein.write_text("HEADER    HYDROLASE\nATOM      1  N   MET A   1      11.104  13.207   2.100\n")
    document = load_document_full(protein)
    assert document.extractor == "text" and "HYDROLASE" in document.sections[0].text
    debug = tmp_path / "app.pdb"
    debug.write_bytes(b"Microsoft C/C++ MSF 7.00\r\n\x1aDS\0\0\0" + b"\0" * 200)
    with pytest.raises(ValueError, match="not a Palm database e-book"):
        load_document(debug)


def test_mobi_needing_a_converter_says_what_to_install(tmp_path, monkeypatch):
    path = tmp_path / "huff.mobi"
    path.write_bytes(make_mobi(BOOK_HTML, compression=17480))
    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    with pytest.raises(FormatUnavailable) as error:
        load_document(path)
    assert "HUFF/CDIC" in str(error.value) and "Calibre" in str(error.value)


calibre = pytest.mark.skipif(format_programs.find_program("calibre") is None, reason="Calibre (ebook-convert) not installed")


@calibre
def test_calibre_made_mobi_and_azw3_are_read(tmp_path):
    epub = make_epub(tmp_path / "source.epub", EPUB3_OPF, EPUB3_FILES)
    for target in (".mobi", ".azw3"):
        converted = format_programs.ebook_convert(epub, tmp_path / f"work-{target[1:]}", target)
        document = load_document_full(converted)
        text = "\n".join(s.text for s in document.sections)
        assert document.extractor == "mobi" and "We left at dawn." in text and "We arrived at night." in text
    # a format only Calibre reads (LRF) goes through the EPUB conversion
    lrf = format_programs.ebook_convert(epub, tmp_path / "work-lrf", ".lrf")
    document = load_document_full(lrf)
    assert document.extractor == "calibre" and "We arrived at night." in "\n".join(s.text for s in document.sections)


@calibre
def test_mobi_fallback_to_calibre_when_the_pure_reader_cannot(tmp_path, monkeypatch):
    epub = make_epub(tmp_path / "source.epub", EPUB3_OPF, EPUB3_FILES)
    converted = format_programs.ebook_convert(epub, tmp_path / "work", ".mobi")

    def refuse(data):
        raise ebook_loaders.MobiNeedsConverter("HUFF/CDIC compression")

    monkeypatch.setattr(ebook_loaders, "mobi_document", refuse)
    document = load_document_full(converted)
    assert document.extractor == "calibre" and "We left at dawn." in "\n".join(s.text for s in document.sections)


# An EPUB with every kind of active content. Each script would replace the page text with a marker built at run time
# (["SCRIPT", "RAN"].join("_")), so the marker can only appear in a text if something executed the script.
ACTIVE_JS = "document.body.textContent = ['SCRIPT', 'RAN'].join('_'); fetch('http://example.invalid/beacon');"
ACTIVE_OPF = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
              '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Active content</dc:title>'
              '<dc:identifier id="id">active-1</dc:identifier><dc:language>en</dc:language></metadata>'
              '<manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>'
              '<item id="s" href="run.js" media-type="text/javascript"/></manifest><spine><itemref idref="a"/></spine></package>')
ACTIVE_FILES = {
    "OEBPS/a.xhtml": ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>a</title>'
                      f'<script type="text/javascript">{ACTIVE_JS}</script><script src="run.js" type="text/javascript"/></head>'
                      '<body onload="document.body.textContent = [\'ONLOAD\', \'RAN\'].join(\'_\')"><h1>Harbour</h1>'
                      '<p>The ferry leaves at seven.</p><p><a href="javascript:void(document.title = 1)">timetable</a></p>'
                      '<img src="http://example.invalid/pixel.gif" alt=""/></body></html>'),
    "OEBPS/run.js": ACTIVE_JS,
}
ACTIVE_TRACES = ("SCRIPT_RAN", "ONLOAD_RAN", "SCRIPT", "fetch(", "javascript:", "example.invalid", "onload")


def test_epub_active_content_is_read_as_text_never_run(tmp_path, monkeypatch):
    from tests.support.no_launch import forbid_launches

    epub = make_epub(tmp_path / "active.epub", ACTIVE_OPF, ACTIVE_FILES)
    attempts = forbid_launches(monkeypatch)
    text = "\n".join(s.text for s in load_document_full(epub).sections)
    assert "Harbour" in text and "The ferry leaves at seven." in text and "timetable" in text
    assert not [trace for trace in ACTIVE_TRACES if trace in text], text
    assert attempts == []                                   # no program, no browser started


@calibre
def test_real_calibre_converts_active_epub_inside_the_work_folder(tmp_path, monkeypatch):
    """The writers' converter (ebook-convert) to MOBI and TXT: the text arrives, no script ran, every temporary
    folder lies inside tmp_path and is removed, and the outputs are the only new files."""
    import tempfile

    from engine.domains.arts.writing.convert import convert

    epub = make_epub(tmp_path / "active.epub", ACTIVE_OPF, ACTIVE_FILES)
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    runs = []
    real_run = format_programs.run_program

    def recording(command, work, **kwargs):
        try:
            return real_run(command, work, **kwargs)
        finally:
            runs.append((list(command), Path(work), sorted(p for p in Path(work).rglob("*") if p.is_file())))

    monkeypatch.setattr(format_programs, "run_program", recording)
    mobi = convert(epub, tmp_path / "out" / "active.mobi", "calibre")
    txt = convert(epub, tmp_path / "out" / "active.txt", "calibre")
    for command, work, written in runs:
        assert work.parent == temporary and Path(command[-1]).is_relative_to(work / "out")
        assert all(path.is_relative_to(work) for path in written)
    texts = {"mobi": "\n".join(s.text for s in load_document_full(mobi).sections), "txt": txt.read_text(encoding="utf-8")}
    for name, text in texts.items():
        assert "Harbour" in text and "The ferry leaves at seven." in text, (name, text)
        assert not [trace for trace in ACTIVE_TRACES if trace in text], (name, text)
    assert load_document_full(mobi).extractor == "mobi"
    assert list(temporary.iterdir()) == []                  # the work folders are gone
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()) == \
        ["active.epub", "out/active.mobi", "out/active.txt"]


# --------------------------------------------------------------------------- #
# Comics
# --------------------------------------------------------------------------- #

def png_bytes(color: int = 255) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("L", (40, 20), color).save(buffer, "PNG")
    return buffer.getvalue()


def make_cbz(path: Path, pages: int = 3, info: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for number in range(pages, 0, -1):                       # written out of order: sorted naturally
            archive.writestr(f"pages/p{number}.png", png_bytes())
        archive.writestr("__MACOSX/._p1.png", b"junk")
        if info:
            archive.writestr("ComicInfo.xml", info)
    return path


COMIC_INFO = ('<?xml version="1.0"?><ComicInfo><Series>Sea Tales</Series><Number>3</Number><Title>Storm</Title>'
              '<Writer>Someone</Writer><Year>2021</Year><Month>4</Month><Summary>A storm hits the harbour.</Summary></ComicInfo>')


def test_comic_pages_are_ocr_candidates_with_comicinfo(tmp_path):
    path = make_cbz(tmp_path / "storm.cbz", pages=12, info=COMIC_INFO)
    document = load_document_full(path)
    assert document.extractor == "comic" and document.pages_without_text == list(range(1, 13))
    assert document.title == "Sea Tales #3 - Storm" and document.author == "Someone" and document.date == "2021-04-01"
    assert "A storm hits the harbour." in document.sections[0].text and document.sections[0].location == "comic information"
    images = ebook_loaders.comic_page_images(path, tmp_path / "pages")
    assert [image.name for image in images] == [f"p{n}.png" for n in range(1, 13)]


class FakeVision:
    def __init__(self):
        self.seen = []

    async def _fast_vision_model_name(self):
        return "fake-vision"

    async def describe_path(self, image, prompt):
        self.seen.append(Path(image).name)
        return f"Speech balloon on page {Path(image).stem[1:]}: the storm is coming"


def test_comic_ocr_through_the_index_ocr_engine(tmp_path):
    from engine.knowledge.ocr import OCR_DONE, DocumentOcr

    path = make_cbz(tmp_path / "storm.cbz", pages=3)
    vision = FakeVision()
    ocr = DocumentOcr(mode="vision", vision=vision, vision_page_budget=10)
    texts, status = asyncio.run(ocr.read(path, [1, 2, 3]))
    assert status == OCR_DONE and vision.seen == ["p1.png", "p2.png", "p3.png"]
    assert texts[2] == "Speech balloon on page 2: the storm is coming"


@pytest.mark.skipif(format_programs.find_program("tesseract") is None, reason="Tesseract not installed")
def test_comic_ocr_with_tesseract(tmp_path):
    from PIL import Image, ImageDraw

    from engine.knowledge.ocr import DocumentOcr

    image = Image.new("L", (900, 200), 255)
    ImageDraw.Draw(image).text((20, 80), "HARBOUR STORM WARNING", fill=0)
    buffer = io.BytesIO()
    image.resize((1800, 400)).save(buffer, "PNG")
    path = tmp_path / "text.cbz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("001.png", buffer.getvalue())
    texts, _status = asyncio.run(DocumentOcr(mode="tesseract").read(path, [1]))
    assert "STORM" in texts.get(1, "").upper()


def test_hostile_comic_is_refused(tmp_path):
    path = tmp_path / "bomb.cbz"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("p1.png", b"\0" * (24 * 1024 * 1024))
    with pytest.raises(UnsafeDocument):
        load_document(path)


# --------------------------------------------------------------------------- #
# CHM, DjVu, HTMLZ
# --------------------------------------------------------------------------- #

def test_chm_pages_in_table_of_contents_order(tmp_path, monkeypatch):
    import engine.tools.files.inspect as archive_tools

    def fake_extract(path, destination, *args, **kwargs):
        files = {"toc.hhc": '<ul><li><object type="text/sitemap"><param name="Name" value="Start here">'
                            '<param name="Local" value="html\\start.htm"></object></li><li><object type="text/sitemap">'
                            '<param name="Name" value="Usage"><param name="Local" value="html/usage.htm#top"></object></li></ul>',
                 "html/usage.htm": "<html><head><title>Use</title></head><body><p>Press the button.</p></body></html>",
                 "html/start.htm": "<html><body><p>Welcome to the help.</p></body></html>",
                 "html/extra.htm": "<html><head><title>Extra page</title></head><body><p>More.</p></body></html>",
                 "#SYSTEM": "binary"}
        report = archive_tools.ExtractionReport()
        for name, content in files.items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            report.files.append(target)
        return report

    monkeypatch.setattr(archive_tools, "safe_extract", fake_extract)
    path = tmp_path / "help.chm"
    path.write_bytes(b"ITSF")
    document = ebook_loaders.load_chm_document(path)
    assert [s.location for s in document.sections] == ["page 1 · Start here", "page 2 · Usage", "page 3 · Extra page"]
    assert archive_tools.archive_format(Path("x.chm")).label == "chm"


def fake_program(tmp_path: Path, name: str, script: str) -> Path:
    program = tmp_path / "bin" / name
    program.parent.mkdir(exist_ok=True)
    program.write_text("#!/bin/sh\n" + script)
    program.chmod(0o755)
    return program


def test_djvu_through_djvutxt_and_the_missing_program_message(tmp_path, monkeypatch):
    # djvutxt -detail=page: one S-expression per page, () for a page without a text layer (the real program:
    # tests/integration/test_realfile_midi_djvu.py)
    output = '(page 0 0 600 400 \n  "Page one has enough text to count." )\n()\n(page 0 0 600 400 "Page three has \\"enough\\" text.\\n")\n'
    program = fake_program(tmp_path, "djvutxt", f'[ "$1" = "-detail=page" ] || exit 3\ncat > "$3" <<\'EOF\'\n{output}EOF\n')
    monkeypatch.setattr(format_programs, "find_program", lambda key: str(program) if key == "djvulibre" else None)
    path = tmp_path / "scan.djvu"
    path.write_bytes(b"AT&TFORM")
    document = load_document_full(path)
    assert document.extractor == "djvutxt" and [s.location for s in document.sections] == ["page 1", "page 3"]
    assert document.sections[1].text == 'Page three has "enough" text.' and document.pages_without_text == [2]
    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    assert ".djvu" not in loaders.supported_extensions()
    assert loaders.unavailable_formats()[".djvu"] == "DjVuLibre (djvutxt) or Calibre (ebook-convert)"
    with pytest.raises(FormatUnavailable, match="djvu"):
        load_document(path)


def test_djvu_page_texts_parses_the_page_expressions():
    parse = format_programs.djvu_page_texts
    assert parse(b'()\n()\n') == ["", ""]
    # escapes: quote, backslash, new line, an octal byte sequence (djvutxt -escape) and raw UTF-8
    assert parse(b'(page 0 0 1 1 "a \\"b\\" c\\\\d\\ne")') == ['a "b" c\\d\ne']
    assert parse(b'(page 0 0 1 1 "caf\\303\\251 caf\xc3\xa9")') == ["caf\u00e9 caf\u00e9"]
    # a parenthesis inside a string is text; deeper detail levels join their strings by lines
    assert parse(b'(page 0 0 1 1 (line 0 0 1 1 "x (y)") (line 0 0 1 1 "z"))') == ["x (y)\nz"]
    # not that form: None (the caller splits the plain text at the form feeds)
    for data in (b"Plain text\fmore\f", b'(page "unterminated', b"(page 0 0 1 1 \"a\")) junk", b""):
        assert parse(data) is None, data


def test_djvu_pages_without_text_are_never_sent_whole_to_the_ocr_engine(tmp_path):
    # A scanned DjVu now lists every page without text; the OCR engine cannot open a .djvu (it is not an image and
    # its pages are not rendered), so nothing is read instead of sending the whole file to Tesseract or the vision model
    from engine.knowledge import ocr as ocr_module

    calls = []

    class Recording(ocr_module.DocumentOcr):
        async def engine(self):
            return ocr_module.OcrEngine(ocr_module.TESSERACT)

        async def _read_image(self, name, image):
            calls.append(image)
            return "text that is long enough to be kept"

    path = tmp_path / "scan.djvu"
    path.write_bytes(b"AT&TFORM")
    assert not ocr_module.renders_pages(path) and ocr_module.renders_pages(tmp_path / "a.PDF")
    texts, status = asyncio.run(Recording().read(path, [1, 2, 3]))
    assert texts == {} and status == ocr_module.OCR_DONE and calls == []
    image = tmp_path / "photo.png"
    image.write_bytes(b"png")
    assert asyncio.run(Recording().read(image, None))[0] == {1: "text that is long enough to be kept"}


@pytest.mark.skipif(format_programs.find_program("mupdf") is None, reason="MuPDF (mutool) not installed")
def test_mutool_pages_fallback(tmp_path):
    epub = make_epub(tmp_path / "source.epub", EPUB3_OPF, EPUB3_FILES)
    document = ebook_loaders._mutool_document(epub, "mutool")
    assert document.extractor == "mutool" and document.sections[0].location == "page 1"
    assert "We left at dawn." in "\n".join(s.text for s in document.sections)


def test_htmlz_reads_index_and_metadata(tmp_path):
    path = tmp_path / "book.htmlz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("index.html", "<html><body><h1>Only chapter</h1><p>Text of the book.</p></body></html>")
        archive.writestr("metadata.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf"><metadata '
                                         'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Zipped</dc:title></metadata></package>')
    document = load_document_full(path)
    assert document.title == "Zipped" and "Text of the book." in document.sections[0].text
