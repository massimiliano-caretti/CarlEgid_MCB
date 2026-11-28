"""Builders of the test files of I64 / I65: a .docx with tracked changes and comments, PDFs with bad redactions."""

from __future__ import annotations

import zipfile
from pathlib import Path

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = (f'xmlns:w="{W}" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
      'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"')

BODY = """
<w:p><w:r><w:t xml:space="preserve">The tenant pays </w:t></w:r>
  <w:del w:id="1" w:author="Anna Rossi" w:date="2026-03-01T10:00:00Z"><w:r><w:delText>800</w:delText></w:r></w:del>
  <w:ins w:id="2" w:author="Anna Rossi" w:date="2026-03-01T10:00:00Z"><w:r><w:t>900</w:t></w:r></w:ins>
  <w:r><w:t xml:space="preserve"> euro per month.</w:t></w:r></w:p>
<w:p><w:commentRangeStart w:id="0"/><w:r><w:rPr><w:b/><w:rPrChange w:id="3" w:author="Bruno Bianchi" w:date="2026-03-02T09:00:00Z"><w:rPr/></w:rPrChange></w:rPr><w:t>Deposit</w:t></w:r>
  <w:r><w:t xml:space="preserve"> of three months.</w:t></w:r><w:commentRangeEnd w:id="0"/>
  <w:r><w:commentReference w:id="0"/></w:r></w:p>
<w:p><w:pPr><w:rPr><w:del w:id="4" w:author="Anna Rossi" w:date="2026-03-03T11:00:00Z"/></w:rPr></w:pPr><w:r><w:t xml:space="preserve">First half </w:t></w:r></w:p>
<w:p><w:r><w:t>second half.</w:t></w:r></w:p>
<w:p><w:moveFrom w:id="5" w:author="Bruno Bianchi" w:date="2026-03-04T08:00:00Z"><w:r><w:t>Moved clause.</w:t></w:r></w:moveFrom></w:p>
<w:p><w:r><w:t xml:space="preserve">End. </w:t></w:r><w:moveTo w:id="6" w:author="Bruno Bianchi" w:date="2026-03-04T08:00:00Z"><w:r><w:t>Moved clause.</w:t></w:r></w:moveTo></w:p>
<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>Secret note</w:t></w:r><w:r><w:t>Visible.</w:t></w:r></w:p>
"""

COMMENTS = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:comments {NS}>
<w:comment w:id="0" w:author="Carla Verdi" w:date="2026-03-05T12:00:00Z" w:initials="CV">
  <w:p w14:paraId="0000AAAA"><w:r><w:t>Is three months legal here?</w:t></w:r></w:p></w:comment>
<w:comment w:id="1" w:author="Anna Rossi" w:date="2026-03-06T12:00:00Z" w:initials="AR">
  <w:p w14:paraId="0000BBBB"><w:r><w:t>Yes, checked.</w:t></w:r></w:p></w:comment>
</w:comments>"""

COMMENTS_EXT = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w15:commentsEx {NS}>
<w15:commentEx w15:paraId="0000AAAA" w15:done="1"/>
<w15:commentEx w15:paraId="0000BBBB" w15:paraIdParent="0000AAAA" w15:done="0"/>
</w15:commentsEx>"""

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
{extra}
</Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
{extra}
</Relationships>"""

CORE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<dc:creator>Studio Legale Test</dc:creator><cp:lastModifiedBy>Anna Rossi</cp:lastModifiedBy><cp:revision>7</cp:revision>
</cp:coreProperties>"""


def make_docx(path: Path, body: str = BODY, comments: bool = True, track: bool = True) -> Path:
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {NS}><w:body>{body}'
                '<w:sectPr/></w:body></w:document>')
    settings = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings {NS}>'
                + ("<w:trackRevisions/>" if track else "") + "</w:settings>")
    types_extra = ""
    rels_extra = ""
    if comments:
        types_extra = ('<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-'
                       'officedocument.wordprocessingml.comments+xml"/><Override PartName="/word/commentsExtended.xml" '
                       'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.commentsExtended+xml"/>')
        rels_extra = ('<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                      'comments" Target="comments.xml"/><Relationship Id="rId3" Type="http://schemas.microsoft.com/'
                      'office/2011/relationships/commentsExtended" Target="commentsExtended.xml"/>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES.format(extra=types_extra))
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("word/_rels/document.xml.rels", DOC_RELS.format(extra=rels_extra))
        archive.writestr("word/document.xml", document)
        archive.writestr("word/settings.xml", settings)
        archive.writestr("docProps/core.xml", CORE)
        if comments:
            archive.writestr("word/comments.xml", COMMENTS)
            archive.writestr("word/commentsExtended.xml", COMMENTS_EXT)
    return path


def make_plain_docx(path: Path, paragraphs: list[str]) -> Path:
    import docx

    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


# --------------------------------------------------------------------------- #
# PDFs (written with pypdf: Helvetica, no embedded fonts)
# --------------------------------------------------------------------------- #

PDF_CONTENT = b"""BT /F1 12 Tf 72 700 Td (Client: Mario Rossi, born 1970) Tj ET
0 0 0 rg 108 695 66 17 re f
BT /F1 12 Tf 72 650 Td (Public paragraph text.) Tj ET
1 1 1 rg BT /F1 12 Tf 72 600 Td (White secret) Tj ET
0 g BT /F1 12 Tf 700 600 Td (Offpage secret) Tj ET
/OC /L1 BDC BT /F1 12 Tf 72 550 Td (Layer secret) Tj ET EMC
BT /F1 12 Tf 72 500 Td [(IBAN IT60X0542811101000000123456) -250 (end)] TJ ET
0.2 g 300 400 100 20 re f
"""

XMP = b"""<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/"
 xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#"
 xmp:CreatorTool="Microsoft Word for Studio" pdf:Producer="Acrobat Distiller">
<xmpMM:History><rdf:Seq><rdf:li stEvt:action="saved" stEvt:when="2026-02-01T10:00:00Z" stEvt:softwareAgent="Acrobat"/>
</rdf:Seq></xmpMM:History></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""


def make_pdf(path: Path, content: bytes = PDF_CONTENT, *, risky: bool = True) -> Path:
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject,
                               TextStringObject)

    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    ocg = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/OCG"),
                                               NameObject("/Name"): TextStringObject("Private notes")}))
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
        NameObject("/Properties"): DictionaryObject({NameObject("/L1"): ocg})})
    stream = DecodedStreamObject()
    stream.set_data(content)
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer._root_object[NameObject("/OCProperties")] = DictionaryObject({
        NameObject("/OCGs"): ArrayObject([ocg]),
        NameObject("/D"): DictionaryObject({NameObject("/OFF"): ArrayObject([ocg]),
                                            NameObject("/Order"): ArrayObject([ocg])})})
    if risky:
        redact = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Redact"),
            NameObject("/Rect"): ArrayObject([FloatObject(v) for v in (100, 495, 300, 512)])})
        page[NameObject("/Annots")] = ArrayObject([writer._add_object(redact)])
        writer.add_metadata({"/Author": "Avv. Bianchi", "/Creator": "Word"})
        xmp = DecodedStreamObject()
        xmp.set_data(XMP)
        xmp[NameObject("/Type")] = NameObject("/Metadata")
        xmp[NameObject("/Subtype")] = NameObject("/XML")
        writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp)
        writer.add_attachment("notes.txt", b"secret notes")
        writer.add_js("app.alert('hello');")
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def add_incremental_update(path: Path, new_content: bytes) -> Path:
    """Appends an incremental update that replaces the page content (the old one stays in the file)."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject

    writer = PdfWriter(path, incremental=True)
    page = writer.pages[0]
    stream = DecodedStreamObject()
    stream.set_data(new_content)
    page[NameObject("/Contents")] = writer._add_object(stream)
    data = path.read_bytes()
    with path.open("wb") as handle:              # pypdf writes the original bytes + the increment
        writer.write(handle)
    assert path.read_bytes().startswith(data)
    return path
