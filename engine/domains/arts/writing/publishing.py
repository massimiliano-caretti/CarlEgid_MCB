"""
Publishing formats written by CarlEgid itself (pure Python, standard library): EPUB 3, NITF, NewsML-G2, ONIX 3.0.

EPUB (build_epub): an EPUB 3.3 book from chapters (title + text in light Markdown: paragraphs at blank lines,
  "#"/"##"/"###" headings, *italic*, **bold**, "* * *" / "***" scene breaks, "> " quotes): "mimetype" stored first and
  uncompressed (the OCF rule), META-INF/container.xml, the package document (dc:identifier = urn:isbn:<ISBN> when
  one is given, else urn:uuid; dc:title, dc:creator, dc:language, dcterms:modified, dc:publisher / dc:date /
  dc:description / dc:rights when given), the navigation document (nav.xhtml) and an NCX for older readers, one XHTML
  file per chapter, a small stylesheet, an optional JPEG / PNG cover (cover-image property). check_epub_structure()
  verifies what any reader needs (mimetype first and stored, container, package, every manifest file present, spine
  not empty); epubcheck (the reference validator, optional) is run by the tool when installed.
NITF (nitf_document): an IPTC NITF 3.6 news story: head (title, docdata: doc-id, date.issue, keywords), body.head
  (hedline hl1 / hl2, byline, dateline with city and story.date, abstract), body.content (paragraphs).
NewsML-G2 (newsml_item): an IPTC NewsML-G2 newsItem (itemClass ninat:text, pubStatus usable, contentMeta with
  headline, slugline, creator, located, language, subjects, summary) whose content is inline XHTML.
ONIX (onix_message): an ONIX for Books 3.0 reference-tag message with ONE product: identifiers (ISBN-13, checked),
  product form (BC paperback, BB hardback, ED digital download + E101 EPUB, or AJ audio download), title / subtitle,
  contributors (A01 author, B01 editor, B06 translator, A12 illustrator...), language (ISO 639-2/B), page count,
  Thema subject codes, the blurb (TextType 03), publisher, publishing status and date, and — when a price is given — a
  supply detail with the price including tax (PriceType 02) and the market countries. Code lists: EDItEUR ONIX 3.0.

ISBN: is_valid_isbn() checks the check digit (ISBN-13: weights 1,3 modulo 10; ISBN-10: weights 10..1 modulo 11,
"X" = 10) and isbn13() converts an ISBN-10 (978 prefix, new check digit). In Italy ISBNs are assigned by the Agenzia
ISBN (EDISER); CarlEgid never makes one up.
"""

from __future__ import annotations

import html
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from engine.domains.arts.writing.manuscripts import Chapter

LANGUAGES_639_2 = {"it": "ita", "en": "eng", "fr": "fre", "de": "ger", "es": "spa", "pt": "por", "nl": "dut",
                   "ru": "rus", "zh": "chi", "ja": "jpn", "ar": "ara", "la": "lat", "el": "gre", "pl": "pol",
                   "sv": "swe", "da": "dan", "fi": "fin", "no": "nor", "ro": "rum", "cs": "cze", "hu": "hun",
                   "tr": "tur"}
ONIX_FORMS = {"paperback": ("BC", ""), "hardback": ("BB", ""), "ebook": ("ED", "E101"), "epub": ("ED", "E101"),
              "pdf": ("ED", "E107"), "audiobook": ("AJ", "")}
ONIX_ROLES = {"author": "A01", "editor": "B01", "translator": "B06", "illustrator": "A12", "foreword": "A23",
              "photographer": "A13", "curator": "B01", "autore": "A01", "curatore": "B01", "traduttore": "B06",
              "illustratore": "A12"}


class PublishingError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# ISBN
# --------------------------------------------------------------------------- #

def _isbn_digits(value: str) -> str:
    return re.sub(r"[\s\-]", "", str(value or "")).upper()


def is_valid_isbn(value: str) -> bool:
    digits = _isbn_digits(value)
    if re.fullmatch(r"\d{13}", digits):
        return sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits)) % 10 == 0
    if re.fullmatch(r"\d{9}[\dX]", digits):
        return sum((10 - i) * (10 if d == "X" else int(d)) for i, d in enumerate(digits)) % 11 == 0
    return False


def isbn13(value: str) -> str:
    """The ISBN-13 of a valid ISBN-10 / ISBN-13 (PublishingError when the check digit is wrong)."""
    digits = _isbn_digits(value)
    if not is_valid_isbn(digits):
        raise PublishingError(f"{value!r} is not a valid ISBN (wrong length or check digit)")
    if len(digits) == 13:
        return digits
    body = "978" + digits[:9]
    check = (10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body)) % 10) % 10
    return body + str(check)


# --------------------------------------------------------------------------- #
# EPUB
# --------------------------------------------------------------------------- #

@dataclass
class BookMeta:
    title: str
    author: str = ""
    language: str = "it"
    isbn: str = ""
    publisher: str = ""
    date: str = ""                   # YYYY or YYYY-MM-DD
    description: str = ""
    rights: str = ""
    identifier: str = field(default="")


def _inline(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", escaped)


def markdown_to_xhtml_body(text: str) -> str:
    """The light Markdown of the module docstring as XHTML block elements."""
    parts = []
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if not block:
            continue
        if re.fullmatch(r"(?:\*\s*){3,}|(?:-\s*){3,}|#", block):
            parts.append('<hr class="scene-break"/>')
            continue
        heading = re.match(r"^(#{1,3})\s+(.+)$", block)
        if heading and "\n" not in block:
            level = len(heading.group(1)) + 1
            parts.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue
        if all(line.startswith(">") for line in block.splitlines()):
            inner = " ".join(line.lstrip("> ").strip() for line in block.splitlines())
            parts.append(f"<blockquote><p>{_inline(inner)}</p></blockquote>")
            continue
        lines = [_inline(line.strip()) for line in block.splitlines()]
        parts.append("<p>" + "<br/>".join(lines) + "</p>")
    return "\n".join(parts)


XHTML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">
<head><meta charset="UTF-8"/><title>{title}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
{body}
</body>
</html>
"""
STYLE = """body { font-family: serif; line-height: 1.4; margin: 0 5%; }
h1, h2, h3, h4 { text-align: center; font-weight: normal; }
p { text-indent: 1.2em; margin: 0; text-align: justify; }
h1 + p, h2 + p, hr + p { text-indent: 0; }
hr.scene-break { border: none; margin: 1em 0; text-align: center; }
hr.scene-break::after { content: "* * *"; }
blockquote { margin: 1em 2em; font-style: italic; }
"""


def build_epub(chapters: list[Chapter], meta: BookMeta, target: Path, cover: Path | None = None) -> Path:
    """Writes the EPUB at target (never over an existing file: the caller picks a free name)."""
    if not chapters:
        raise PublishingError("no chapters to put in the book")
    if Path(target).exists():
        raise PublishingError(f"{target} already exists")
    language = (meta.language or "it").strip()
    if meta.isbn:
        identifier = "urn:isbn:" + isbn13(meta.isbn)
    else:
        identifier = meta.identifier or f"urn:uuid:{uuid.uuid4()}"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    esc = lambda value: html.escape(str(value), quote=True)  # noqa: E731
    files: list[tuple[str, str, str, str]] = []            # (id, href, media type, properties)
    documents: dict[str, str] = {}
    for number, chapter in enumerate(chapters, 1):
        href = f"chapter-{number:03d}.xhtml"
        body = f"<section epub:type=\"chapter\"><h1>{_inline(chapter.title)}</h1>\n" \
               f"{markdown_to_xhtml_body(chapter.text)}</section>"
        documents[href] = XHTML.format(lang=esc(language), title=esc(chapter.title), body=body)
        files.append((f"c{number:03d}", href, "application/xhtml+xml", ""))
    nav_items = "\n".join(f'<li><a href="chapter-{n:03d}.xhtml">{esc(c.title)}</a></li>'
                          for n, c in enumerate(chapters, 1))
    documents["nav.xhtml"] = XHTML.format(
        lang=esc(language), title=esc(meta.title),
        body=f'<nav epub:type="toc" id="toc"><h1>{esc(meta.title)}</h1><ol>\n{nav_items}\n</ol></nav>')
    cover_entry = None
    if cover is not None:
        suffix = cover.suffix.lower()
        media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(suffix)
        if media is None:
            raise PublishingError("the cover must be a JPEG or PNG image")
        cover_entry = (f"cover{suffix}", media)
    ncx_points = "\n".join(
        f'<navPoint id="n{n}" playOrder="{n}"><navLabel><text>{esc(c.title)}</text></navLabel>'
        f'<content src="chapter-{n:03d}.xhtml"/></navPoint>' for n, c in enumerate(chapters, 1))
    ncx = (f'<?xml version="1.0" encoding="UTF-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
           f'<head><meta name="dtb:uid" content="{esc(identifier)}"/></head><docTitle><text>{esc(meta.title)}</text>'
           f"</docTitle><navMap>{ncx_points}</navMap></ncx>")
    manifest = ['<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    manifest += [f'<item id="{i}" href="{h}" media-type="{m}"/>' for i, h, m, _p in files]
    if cover_entry:
        manifest.append(f'<item id="cover" href="{cover_entry[0]}" media-type="{cover_entry[1]}" '
                        'properties="cover-image"/>')
    optional = ""
    for tag, value in (("dc:creator", meta.author), ("dc:publisher", meta.publisher), ("dc:date", meta.date),
                       ("dc:description", meta.description), ("dc:rights", meta.rights)):
        if value:
            optional += f"<{tag}>{esc(value)}</{tag}>\n"
    if cover_entry:
        optional += '<meta name="cover" content="cover"/>\n'
    spine = "\n".join(f'<itemref idref="{i}"/>' for i, _h, _m, _p in files)
    package = (f'<?xml version="1.0" encoding="UTF-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
               f'unique-identifier="bookid" xml:lang="{esc(language)}">\n<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
               f'<dc:identifier id="bookid">{esc(identifier)}</dc:identifier>\n<dc:title>{esc(meta.title)}</dc:title>\n'
               f"<dc:language>{esc(language)}</dc:language>\n{optional}"
               f'<meta property="dcterms:modified">{modified}</meta>\n</metadata>\n'
               f"<manifest>\n{chr(10).join(manifest)}\n</manifest>\n<spine toc=\"ncx\">\n{spine}\n</spine>\n</package>\n")
    container = ('<?xml version="1.0" encoding="UTF-8"?>\n<container version="1.0" '
                 'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                 '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 "</rootfiles></container>\n")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "x") as book:
        book.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        book.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        book.writestr("OEBPS/content.opf", package, compress_type=zipfile.ZIP_DEFLATED)
        book.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        book.writestr("OEBPS/style.css", STYLE, compress_type=zipfile.ZIP_DEFLATED)
        for href, content in documents.items():
            book.writestr(f"OEBPS/{href}", content, compress_type=zipfile.ZIP_DEFLATED)
        if cover_entry:
            book.write(cover, f"OEBPS/{cover_entry[0]}", compress_type=zipfile.ZIP_DEFLATED)
    return target


def check_epub_structure(path: Path) -> list[str]:
    """Problems a reader would hit ([] = the container is sound). Not a replacement for epubcheck."""
    from engine.formats.common.safety import SafeZip, safe_xml

    problems = []
    with SafeZip(path) as book:
        infos = book.infolist()
        if not infos or infos[0].filename != "mimetype":
            problems.append("'mimetype' is not the first file")
        elif infos[0].compress_type != zipfile.ZIP_STORED or book.read("mimetype") != b"application/epub+zip":
            problems.append("'mimetype' must be stored uncompressed and contain application/epub+zip")
        if "META-INF/container.xml" not in book:
            return problems + ["META-INF/container.xml is missing"]
        container = book.xml("META-INF/container.xml")
        rootfile = next((e for e in container.iter() if e.tag.endswith("rootfile")), None)
        opf_path = rootfile.get("full-path") if rootfile is not None else ""
        if not opf_path or opf_path not in book:
            return problems + ["the package document named by container.xml is missing"]
        opf = safe_xml(book.read(opf_path))
        base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
        items = [e for e in opf.iter() if e.tag.endswith("}item")]
        for item in items:
            href = base + item.get("href", "")
            if href not in book:
                problems.append(f"manifest file missing: {href}")
        if not [e for e in opf.iter() if e.tag.endswith("}itemref")]:
            problems.append("the spine is empty")
        if not any("nav" in (item.get("properties") or "").split() for item in items):
            problems.append("no navigation document (EPUB 3 needs one)")
    return problems


def parse_epubcheck_json(text: str) -> dict:
    """The counts and the first messages of epubcheck's JSON report."""
    import json

    data = json.loads(text)
    messages = data.get("messages") or []
    counts: dict[str, int] = {}
    listed = []
    for message in messages:
        severity = str(message.get("severity", "")).upper()
        counts[severity] = counts.get(severity, 0) + 1
        if len(listed) < 30 and severity in ("FATAL", "ERROR", "WARNING"):
            where = (message.get("locations") or [{}])[0]
            listed.append(f"{severity} {message.get('ID', '')}: {message.get('message', '')} "
                          f"({where.get('path', '')}:{where.get('line', '')})")
    return {"counts": counts, "messages": listed,
            "valid": counts.get("FATAL", 0) == 0 and counts.get("ERROR", 0) == 0}


# --------------------------------------------------------------------------- #
# News: NITF and NewsML-G2
# --------------------------------------------------------------------------- #

@dataclass
class NewsStory:
    headline: str
    body: str                                    # paragraphs separated by blank lines
    subheadline: str = ""
    byline: str = ""
    city: str = ""
    date: str = ""                               # ISO date / datetime; default now
    abstract: str = ""
    keywords: list[str] = field(default_factory=list)
    language: str = "it"
    slugline: str = ""
    provider: str = ""
    story_id: str = ""


def _iso(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc).replace(microsecond=0)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise PublishingError(f"date {value!r} is not an ISO date (YYYY-MM-DD[THH:MM])") from exc
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _paragraphs(text: str) -> list[str]:
    return [" ".join(block.split()) for block in re.split(r"\n\s*\n", text or "") if block.strip()]


def _pretty(root: ET.Element) -> str:
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def nitf_document(story: NewsStory) -> str:
    moment = _iso(story.date)
    norm = moment.strftime("%Y%m%dT%H%M%S%z")
    root = ET.Element("nitf", {"version": "-//IPTC//DTD NITF 3.6//EN", "change.date": moment.strftime("%B %d, %Y"),
                               "change.time": moment.strftime("%H:%M")})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = story.headline
    docdata = ET.SubElement(head, "docdata")
    ET.SubElement(docdata, "doc-id", {"id-string": story.story_id or f"carlegid-{uuid.uuid4().hex[:12]}"})
    ET.SubElement(docdata, "date.issue", {"norm": norm})
    if story.keywords:
        keys = ET.SubElement(docdata, "key-list")
        for keyword in story.keywords:
            ET.SubElement(keys, "keyword", {"key": keyword})
    body = ET.SubElement(root, "body")
    body_head = ET.SubElement(body, "body.head")
    hedline = ET.SubElement(body_head, "hedline")
    ET.SubElement(hedline, "hl1").text = story.headline
    if story.subheadline:
        ET.SubElement(hedline, "hl2").text = story.subheadline
    if story.byline:
        ET.SubElement(body_head, "byline").text = story.byline
    dateline = ET.SubElement(body_head, "dateline")
    if story.city:
        location = ET.SubElement(dateline, "location")
        ET.SubElement(location, "city").text = story.city
    ET.SubElement(dateline, "story.date", {"norm": norm}).text = moment.date().isoformat()
    if story.abstract:
        abstract = ET.SubElement(body_head, "abstract")
        ET.SubElement(abstract, "p").text = story.abstract
    content = ET.SubElement(body, "body.content")
    for paragraph in _paragraphs(story.body):
        ET.SubElement(content, "p").text = paragraph
    ET.SubElement(body, "body.end")
    return _pretty(root)


NEWSML = "http://iptc.org/std/nar/2006-10-01/"
XHTML_NS = "http://www.w3.org/1999/xhtml"


def newsml_item(story: NewsStory) -> str:
    ET.register_namespace("", NEWSML)
    moment = _iso(story.date)
    stamp = moment.isoformat()
    guid = story.story_id or f"urn:newsml:carlegid.local:{moment.strftime('%Y%m%d')}:{uuid.uuid4().hex[:12]}"
    q = lambda tag: f"{{{NEWSML}}}{tag}"  # noqa: E731
    root = ET.Element(q("newsItem"), {"guid": guid, "version": "1", "standard": "NewsML-G2",
                                      "standardversion": "2.33", "{http://www.w3.org/XML/1998/namespace}lang":
                                          story.language})
    ET.SubElement(root, q("catalogRef"), {"href": "http://www.iptc.org/std/catalog/catalog.IPTC-G2-Standards_38.xml"})
    item_meta = ET.SubElement(root, q("itemMeta"))
    ET.SubElement(item_meta, q("itemClass"), {"qcode": "ninat:text"})
    ET.SubElement(item_meta, q("provider"), {"literal": story.provider or "CarlEgid"})
    ET.SubElement(item_meta, q("versionCreated")).text = stamp
    ET.SubElement(item_meta, q("pubStatus"), {"qcode": "stat:usable"})
    meta = ET.SubElement(root, q("contentMeta"))
    ET.SubElement(meta, q("contentCreated")).text = stamp
    if story.city:
        located = ET.SubElement(meta, q("located"))
        ET.SubElement(located, q("name")).text = story.city
    if story.byline:
        creator = ET.SubElement(meta, q("creator"))
        ET.SubElement(creator, q("name")).text = story.byline
    ET.SubElement(meta, q("language"), {"tag": story.language})
    for keyword in story.keywords:
        subject = ET.SubElement(meta, q("subject"), {"type": "cpnat:abstract"})
        ET.SubElement(subject, q("name")).text = keyword
    if story.slugline:
        ET.SubElement(meta, q("slugline")).text = story.slugline
    ET.SubElement(meta, q("headline")).text = story.headline
    if story.subheadline:
        ET.SubElement(meta, q("headline"), {"role": "hlrole:sub"}).text = story.subheadline
    if story.abstract:
        ET.SubElement(meta, q("description"), {"role": "drol:summary"}).text = story.abstract
    content_set = ET.SubElement(root, q("contentSet"))
    inline = ET.SubElement(content_set, q("inlineXML"), {"contenttype": "application/xhtml+xml"})
    page = ET.SubElement(inline, f"{{{XHTML_NS}}}html")
    head = ET.SubElement(page, f"{{{XHTML_NS}}}head")
    ET.SubElement(head, f"{{{XHTML_NS}}}title").text = story.headline
    body = ET.SubElement(page, f"{{{XHTML_NS}}}body")
    for paragraph in _paragraphs(story.body):
        ET.SubElement(body, f"{{{XHTML_NS}}}p").text = paragraph
    return _pretty(root)


# --------------------------------------------------------------------------- #
# ONIX for Books 3.0
# --------------------------------------------------------------------------- #

ONIX = "http://ns.editeur.org/onix/3.0/reference"


@dataclass
class OnixProduct:
    title: str
    isbn: str
    contributors: list[tuple[str, str]] = field(default_factory=list)     # (name, role word or ONIX code)
    subtitle: str = ""
    form: str = "paperback"
    language: str = "it"
    pages: int = 0
    subjects: list[str] = field(default_factory=list)                     # Thema codes (e.g. "FBA")
    description: str = ""
    publisher: str = ""
    publication_date: str = ""                                            # YYYY-MM-DD
    price: float | None = None
    currency: str = "EUR"
    countries: list[str] = field(default_factory=lambda: ["IT"])
    sender: str = ""
    record_reference: str = ""


def onix_message(product: OnixProduct) -> str:
    isbn = isbn13(product.isbn)
    form, detail = ONIX_FORMS.get(product.form.lower(), (product.form.upper(), ""))
    if not re.fullmatch(r"[A-Z][A-Z0-9]", form):
        raise PublishingError(f"unknown product form {product.form!r}: paperback, hardback, ebook, pdf, audiobook "
                              "or a two-letter ONIX code")
    language = LANGUAGES_639_2.get(product.language.lower(), product.language.lower())
    if not re.fullmatch(r"[a-z]{3}", language):
        raise PublishingError(f"language {product.language!r}: give an ISO 639 code (it, en, ita, eng...)")
    ET.register_namespace("", ONIX)
    q = lambda tag: f"{{{ONIX}}}{tag}"  # noqa: E731

    def add(parent, tag, text=None):
        element = ET.SubElement(parent, q(tag))
        if text is not None:
            element.text = str(text)
        return element

    root = ET.Element(q("ONIXMessage"), {"release": "3.0"})
    header = add(root, "Header")
    sender = add(header, "Sender")
    add(sender, "SenderName", product.sender or product.publisher or "CarlEgid")
    add(header, "SentDateTime", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%z"))
    item = add(root, "Product")
    add(item, "RecordReference", product.record_reference or f"carlegid.local.{isbn}")
    add(item, "NotificationType", "03")
    identifier = add(item, "ProductIdentifier")
    add(identifier, "ProductIDType", "15")
    add(identifier, "IDValue", isbn)
    descriptive = add(item, "DescriptiveDetail")
    add(descriptive, "ProductComposition", "00")
    add(descriptive, "ProductForm", form)
    if detail:
        add(descriptive, "ProductFormDetail", detail)
    title_detail = add(descriptive, "TitleDetail")
    add(title_detail, "TitleType", "01")
    element = add(title_detail, "TitleElement")
    add(element, "TitleElementLevel", "01")
    add(element, "TitleText", product.title)
    if product.subtitle:
        add(element, "Subtitle", product.subtitle)
    for number, (name, role) in enumerate(product.contributors, 1):
        code = ONIX_ROLES.get(role.lower(), role.upper() if re.fullmatch(r"[A-Za-z]\d\d", role) else "")
        if not code:
            raise PublishingError(f"contributor role {role!r}: author, editor, translator, illustrator... or an ONIX "
                                  "code such as A01")
        contributor = add(descriptive, "Contributor")
        add(contributor, "SequenceNumber", number)
        add(contributor, "ContributorRole", code)
        add(contributor, "PersonName", name)
    if not product.contributors:
        add(descriptive, "NoContributor")
    language_element = add(descriptive, "Language")
    add(language_element, "LanguageRole", "01")
    add(language_element, "LanguageCode", language)
    if product.pages:
        extent = add(descriptive, "Extent")
        add(extent, "ExtentType", "00")
        add(extent, "ExtentValue", int(product.pages))
        add(extent, "ExtentUnit", "03")
    for index, code in enumerate(product.subjects):
        subject = add(descriptive, "Subject")
        if index == 0:
            add(subject, "MainSubject")
        add(subject, "SubjectSchemeIdentifier", "93")
        add(subject, "SubjectCode", code)
    if product.description:
        collateral = add(item, "CollateralDetail")
        text = add(collateral, "TextContent")
        add(text, "TextType", "03")
        add(text, "ContentAudience", "00")
        add(text, "Text", product.description)
    publishing = add(item, "PublishingDetail")
    if product.publisher:
        publisher = add(publishing, "Publisher")
        add(publisher, "PublishingRole", "01")
        add(publisher, "PublisherName", product.publisher)
    add(publishing, "PublishingStatus", "04" if product.publication_date else "02")
    if product.publication_date:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", product.publication_date):
            raise PublishingError("publication_date must be YYYY-MM-DD")
        dates = add(publishing, "PublishingDate")
        add(dates, "PublishingDateRole", "01")
        add(dates, "Date", product.publication_date.replace("-", ""))
    if product.price is not None:
        supply = add(item, "ProductSupply")
        market = add(supply, "Market")
        territory = add(market, "Territory")
        add(territory, "CountriesIncluded", " ".join(c.upper() for c in product.countries))
        supply_detail = add(supply, "SupplyDetail")
        supplier = add(supply_detail, "Supplier")
        add(supplier, "SupplierRole", "01")
        add(supplier, "SupplierName", product.publisher or product.sender or "Publisher")
        add(supply_detail, "ProductAvailability", "20")
        price = add(supply_detail, "Price")
        add(price, "PriceType", "02")
        add(price, "PriceAmount", f"{float(product.price):.2f}")
        add(price, "CurrencyCode", product.currency.upper())
    return _pretty(root)
