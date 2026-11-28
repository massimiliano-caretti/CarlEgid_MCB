"""Which extractor reads which file (the table), availability, and loading a document."""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from engine.formats.common.programs import has_program, missing_message, requirement_text
from engine.formats.common.safety import (FormatUnavailable)

from engine.knowledge.loaders.documents.model import (
    LoadedDocument,
    TEXT_EXTENSIONS,
    _file_date,
    _title_from_name,
    text_quality,
)
from engine.knowledge.loaders.documents.odf import load_odt_document
from engine.knowledge.loaders.documents.text import (
    HTML_TITLE,
    load_csv,
    load_html,
    load_ipynb,
    load_markdown,
    load_text,
)
from engine.knowledge.loaders.documents.ebook import load_epub_document
from engine.knowledge.loaders.documents.mail import load_eml_document, load_msg_document
from engine.knowledge.loaders.documents.office import (
    load_docx,
    load_docx_document,
    load_pptx,
    load_pptx_document,
    load_xlsx,
    load_xlsx_document,
)
from engine.knowledge.loaders.documents.pdf import load_pdf, load_pdf_document
from engine.knowledge.loaders.documents.rtf import load_rtf_document

from engine.knowledge.loaders.documents.model import Section


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

PACKAGE_NAMES = {"docx": "python-docx", "pptx": "python-pptx"}      # module -> the package that provides it


@dataclass(frozen=True)
class Extractor:
    """One way of reading some formats: its loader, the extensions it covers and what it needs to run."""
    name: str
    extensions: tuple[str, ...]
    load: Callable[[Path], LoadedDocument]
    requires: str = ""                   # importable module the loader needs ("" = the standard library)
    programs: tuple[str, ...] = ()       # format_programs keys: at least one must be installed (() = none needed)

    @property
    def available(self) -> bool:
        if self.requires and importlib.util.find_spec(self.requires) is None:
            return False
        return not self.programs or any(has_program(key) for key in self.programs)

    @property
    def requirement(self) -> str:
        """What to install for this extractor ("extract_msg", "LibreOffice"...)."""
        return self.requires if self.requires else requirement_text(self.programs)

    def missing_message(self, extension: str) -> str:
        if self.requires and importlib.util.find_spec(self.requires) is None:
            return (f"reading {extension} files needs the Python package {PACKAGE_NAMES.get(self.requires, self.requires)}, "
                    "not installed in CarlEgid's environment")
        return missing_message(self.programs, extension)


# the loader modules of engine/knowledge/loaders/ by the short names the extractor table uses
LOADER_MODULES = {"audio_loaders": "audio", "diagram_loaders": "diagrams", "ebook_loaders": "ebooks",
                  "graphics_loaders": "graphics", "health_loaders": "health", "legislation_loaders": "legislation",
                  "markup_loaders": "markup", "musicfile_loaders": "musician_files", "office_loaders": "office"}


def _lazy(module: str, name: str) -> Callable[[Path], LoadedDocument]:
    """A loader of another module of this package, imported at the first use (those modules import this one)."""
    def load(path: Path) -> LoadedDocument:
        return getattr(importlib.import_module(f"engine.knowledge.loaders.{LOADER_MODULES[module]}"), name)(path)
    load.__name__ = name
    return load


def _pim(name: str) -> Callable[[Path], LoadedDocument]:
    """A loader of engine/formats/pim (mail archives, calendars, contacts), imported at the first use."""
    def load(path: Path) -> LoadedDocument:
        return getattr(importlib.import_module("engine.formats.pim"), name)(path)
    load.__name__ = name
    return load


def _signed(path: Path) -> LoadedDocument:
    """A signed / time-stamped container (engine/formats/signatures), imported at the first use."""
    return importlib.import_module("engine.formats.signatures").load_signed_document(path)


def _simple(loader: Callable[[Path], list[Section]], name: str) -> Callable[[Path], LoadedDocument]:
    def load(path: Path) -> LoadedDocument:
        return LoadedDocument(loader(path), extractor=name)
    return load


def _load_markdown_document(path: Path) -> LoadedDocument:
    document = LoadedDocument(load_markdown(path), extractor="markdown")
    if document.sections:
        first = next((line for line in document.sections[0].text.splitlines() if line.startswith("# ")), "")
        document.title = first[2:].strip()
    return document


def _load_html_document(path: Path) -> LoadedDocument:
    document = LoadedDocument(load_html(path), extractor="html")
    match = HTML_TITLE.search(path.read_text(encoding="utf-8", errors="replace")[:20000])
    document.title = re.sub(r"\s+", " ", match.group(1)).strip() if match else ""
    return document


MAN_EXTENSIONS = tuple(f".{section}" for section in range(1, 10)) + (".man", ".mdoc")
# Formats read through LibreOffice (office_loaders.LIBREOFFICE_TARGETS has the OpenDocument type of each)
LIBREOFFICE_EXTENSIONS = (".doc", ".dot", ".wpd", ".wps", ".wri", ".lwp", ".hwp", ".abw", ".zabw", ".sxw", ".stw", ".sdw",
                          ".602", ".mcw", ".cwk", ".uot", ".wpt", ".xls", ".xlt", ".xlsb", ".wk1", ".wks", ".123", ".wb2",
                          ".qpw", ".dif", ".slk", ".sylk", ".dbf", ".sxc", ".stc", ".sdc", ".uos", ".ppt", ".pot", ".pps",
                          ".sxi", ".sti", ".sdd", ".uop", ".vsd", ".vsdx", ".vsdm", ".vdx", ".pub", ".cdr", ".sxd", ".std",
                          ".sda")
# Extensions of two parts (path.suffix sees only the last one)
COMPOUND_EXTENSIONS = (".fb2.zip",)

# Accounting / bank files with their own extension; .xml / .txt ones are recognised by content (extractor_for)
FINANCE_EXTENSIONS = (".xbrl", ".ofx", ".qfx", ".qif", ".sta", ".mt940", ".940", ".cbi")


def _finance_loader(path: Path) -> LoadedDocument:
    from engine.formats.finance import load_finance_document

    return load_finance_document(path)


def _sh3d_loader(path: Path) -> LoadedDocument:
    """A Sweet Home 3D home as text: its levels, rooms with areas, walls, doors / windows and furniture."""
    from engine.formats.cad.sh3d import OldSh3dFile, describe_home, read_home

    try:
        home = read_home(path)
    except OldSh3dFile as exc:                       # saved before 5.3: the text says to re-save it
        return LoadedDocument([Section(str(exc), "home")], extractor="sh3d")
    return LoadedDocument([Section(describe_home(home), "home")], title=home.name, extractor="sh3d")


EXTRACTORS: tuple[Extractor, ...] = (
    Extractor("pypdf", (".pdf",), load_pdf_document, "pypdf"),
    Extractor("python-docx", (".docx",), load_docx_document, "docx"),
    Extractor("ooxml-xml", (".docx", ".docm", ".dotx", ".dotm"), _lazy("office_loaders", "load_ooxml_word_document")),
    Extractor("odf-xml", (".odt", ".ott", ".fodt"), load_odt_document),
    Extractor("odf-xml", (".ods", ".ots", ".fods"), _lazy("office_loaders", "load_ods_document")),
    Extractor("odf-xml", (".odp", ".otp", ".fodp"), _lazy("office_loaders", "load_odp_document")),
    Extractor("odf-xml", (".odg", ".otg", ".fodg"), _lazy("office_loaders", "load_odg_document")),
    Extractor("python-pptx", (".pptx",), load_pptx_document, "pptx"),
    Extractor("ooxml-xml", (".pptx", ".pptm", ".ppsx", ".ppsm", ".potx", ".potm"),
              _lazy("office_loaders", "load_ooxml_slides_document")),
    Extractor("openpyxl", (".xlsx", ".xlsm", ".xltx", ".xltm"), load_xlsx_document, "openpyxl"),
    Extractor("libreoffice", LIBREOFFICE_EXTENSIONS + (".xlsx", ".xlsm", ".xltx", ".xltm"),
              _lazy("office_loaders", "load_libreoffice_document"), programs=("libreoffice",)),
    Extractor("iwork", (".pages", ".numbers", ".key"), _lazy("office_loaders", "load_iwork_document")),
    Extractor("xps-xml", (".xps", ".oxps"), _lazy("office_loaders", "load_xps_document")),
    Extractor("epub-zip", (".epub",), load_epub_document),
    Extractor("fb2-xml", (".fb2", ".fbz", ".fb2.zip"), _lazy("ebook_loaders", "load_fb2_document")),
    Extractor("mobi", (".mobi", ".azw", ".azw3", ".prc", ".pdb"), _lazy("ebook_loaders", "load_mobi_document")),
    Extractor("comic", (".cbz", ".cbr", ".cb7", ".cbt"), _lazy("ebook_loaders", "load_comic_document")),
    Extractor("djvu", (".djvu", ".djv"), _lazy("ebook_loaders", "load_djvu_document"), programs=("djvulibre", "calibre")),
    Extractor("chm", (".chm",), _lazy("ebook_loaders", "load_chm_document"), programs=("7z", "calibre")),
    Extractor("htmlz", (".htmlz", ".txtz"), _lazy("ebook_loaders", "load_htmlz_document")),
    Extractor("calibre", (".lit", ".lrf", ".rb", ".snb", ".tcr", ".pml", ".pmlz", ".azw4"),
              _lazy("ebook_loaders", "load_calibre_document"), programs=("calibre",)),
    Extractor("email", (".eml",), load_eml_document),
    Extractor("mhtml", (".mht", ".mhtml"), _lazy("markup_loaders", "load_mhtml_document")),
    Extractor("extract_msg", (".msg",), load_msg_document, "extract_msg"),
    # Mail archives (a section per message), calendars (per event) and contacts (per contact): engine/formats/pim
    Extractor("mbox", (".mbox", ".mbx", ".mbs"), _pim("load_mail_archive_document")),
    Extractor("readpst", (".pst", ".ost"), _pim("load_mail_archive_document"), programs=("readpst",)),
    Extractor("icalendar", (".ics", ".ical", ".icalendar", ".ifb"), _pim("load_calendar_document"), "icalendar"),
    Extractor("vcard", (".vcf", ".vcard"), _pim("load_vcard_document")),
    # Signed files: the content inside (a .pdf.p7m is read as its PDF) with the signers first
    Extractor("signatures", (".p7m", ".tsd", ".m7m"), _signed),
    Extractor("rtf", (".rtf",), load_rtf_document),
    Extractor("notebook", (".ipynb",), _simple(load_ipynb, "notebook")),
    Extractor("html", (".html", ".htm", ".xhtml", ".xht"), _load_html_document),
    Extractor("markdown", (".md", ".markdown", ".mdown", ".mkd"), _load_markdown_document),
    Extractor("rst", (".rst", ".rest"), _lazy("markup_loaders", "load_rst_document")),
    Extractor("asciidoc", (".adoc", ".asciidoc"), _lazy("markup_loaders", "load_asciidoc_document")),
    Extractor("org", (".org",), _lazy("markup_loaders", "load_org_document")),
    Extractor("latex", (".tex", ".latex", ".ltx"), _lazy("markup_loaders", "load_latex_document")),
    Extractor("subtitles", (".srt", ".vtt", ".ass", ".ssa", ".sbv", ".lrc"), _lazy("markup_loaders", "load_subtitles_document")),
    Extractor("man", MAN_EXTENSIONS, _lazy("markup_loaders", "load_man_document")),
    Extractor("diagram", (".drawio", ".dio", ".mmd", ".mermaid", ".puml", ".plantuml", ".pu", ".iuml", ".wsd", ".gv"),
              _lazy("diagram_loaders", "load_diagram_document")),
    Extractor("hl7", (".hl7", ".hl7v2", ".er7"), _lazy("health_loaders", "load_hl7_document")),
    Extractor("finance", FINANCE_EXTENSIONS, _finance_loader),
    Extractor("sh3d", (".sh3d",), _sh3d_loader),
    Extractor("svg", (".svg", ".svgz"), _lazy("graphics_loaders", "load_svg_document")),
    Extractor("legislation", (".akn",), _lazy("legislation_loaders", "load_legislation_document")),
    Extractor("chordpro", (".cho", ".chopro", ".chordpro", ".crd"), _lazy("musicfile_loaders", "load_chordpro_document")),
    Extractor("daw", (".rpp", ".ardour", ".mmp", ".h2song"), _lazy("musicfile_loaders", "load_daw_document")),
    Extractor("playlist", (".m3u", ".m3u8", ".pls", ".cue"), _lazy("audio_loaders", "load_playlist_document")),
    Extractor("csv", (".csv", ".tsv"), _simple(load_csv, "csv")),
    Extractor("text", tuple(sorted(TEXT_EXTENSIONS - {".md", ".csv", ".tsv"})), _simple(load_text, "text")),
)


# Laws in Akoma Ntoso / Normattiva XML: chosen by content for a .xml (extractor_for), by name for a .akn
LEGISLATION_EXTRACTOR = next(extractor for extractor in EXTRACTORS if extractor.name == "legislation")


def document_suffix(path: Path) -> str:
    """The format extension of a file: the compound ones first (book.fb2.zip), else the last suffix, lower case."""
    name = path.name.lower()
    return next((suffix for suffix in COMPOUND_EXTENSIONS if name.endswith(suffix) and len(name) > len(suffix)),
                path.suffix.lower())


NUMBERED_MAN_SUFFIX = re.compile(r"\.[1-9]$")
ROFF_START = re.compile(rb'^(?:\s*(?:\.\\"|\x27\\"|\.(?:TH|Dd|Dt|so|de|ig)\b))', re.MULTILINE)


def looks_like_roff(path: Path) -> bool:
    """A file named like a man page (.1-.9) that really is one: roff requests at the top (a rotated log app.log.1 is not)."""
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return True                                   # not readable here: the name decides (as before)
    return bool(ROFF_START.search(head))


def extractor_for(path: Path) -> Extractor | None:
    """The first available extractor of the file's format (None: unsupported here)."""
    suffix = document_suffix(path)
    if NUMBERED_MAN_SUFFIX.match(suffix) and path.is_file() and not looks_like_roff(path):
        return None                                   # app.log.1, data.2...: not a man page, not a document
    if suffix in (".xml", ".akn") and path.is_file():
        from engine.formats.legislation import is_legislation_file

        if is_legislation_file(path):
            return LEGISLATION_EXTRACTOR              # a law (Akoma Ntoso / NIR): one section per article
    if suffix == ".vcf" and path.is_file():
        from engine.formats.pim.vcard import is_vcard

        if not is_vcard(path):
            return None                               # a genomic Variant Call Format file, not contacts
    if suffix in (".json", ".xml", ".ndjson") and path.is_file():
        from engine.knowledge.loaders.health import FHIR_EXTRACTOR, is_fhir_document

        if is_fhir_document(path):
            return FHIR_EXTRACTOR                     # FHIR resources: read in words, identifiers masked
    if suffix in (".xml", ".txt") and path.is_file():
        from engine.formats.finance import is_finance_file

        if is_finance_file(path):                     # XBRL / camt / pain / SAF-T .xml, MT940 / CBI .txt
            return next(extractor for extractor in EXTRACTORS if extractor.name == "finance")
    return next((extractor for extractor in EXTRACTORS if suffix in extractor.extensions and extractor.available), None)


def is_supported_document(path: Path) -> bool:
    """A file some extractor of this computer reads (the compound extensions included)."""
    return extractor_for(path) is not None


def supported_extensions() -> set[str]:
    return {extension for extractor in EXTRACTORS if extractor.available for extension in extractor.extensions}


def _missing_extractor(extension: str) -> Extractor | None:
    """The first extractor of a known format none of whose extractors can run here (None: supported or unknown)."""
    known = [extractor for extractor in EXTRACTORS if extension in extractor.extensions]
    return known[0] if known and not any(extractor.available for extractor in known) else None


def unavailable_formats() -> dict[str, str]:
    """Extension -> package or program to install, for the formats no extractor of this machine reads."""
    extensions = sorted({extension for extractor in EXTRACTORS for extension in extractor.extensions})
    return {extension: missing.requirement for extension in extensions if (missing := _missing_extractor(extension))}


def unavailable_details() -> dict[str, dict[str, str]]:
    """Extension -> {kind: package | program, needs, message}: what the Documents panel and the doctor show."""
    details = {}
    for extension, needs in unavailable_formats().items():
        missing = _missing_extractor(extension)
        details[extension] = {"kind": "package" if missing.requires else "program", "needs": needs,
                              "message": missing.missing_message(extension)}
    return details


def check_available(path: Path) -> None:
    """FormatUnavailable when the file's format is known but nothing here reads it (the message says what to install)."""
    missing = _missing_extractor(document_suffix(path))
    if missing is not None:
        raise FormatUnavailable(missing.missing_message(document_suffix(path)))


RICH_EXTENSIONS = {extension for extractor in EXTRACTORS if extractor.name != "text" for extension in extractor.extensions} - TEXT_EXTENSIONS
SUPPORTED_EXTENSIONS = supported_extensions()
# Loader by extension returning plain sections (compatibility with the callers of the first version)
LOADERS = {".pdf": load_pdf, ".docx": load_docx, ".pptx": load_pptx, ".xlsx": load_xlsx,
           ".ipynb": load_ipynb, ".html": load_html, ".htm": load_html, ".md": load_markdown}


def load_document_full(path: Path) -> LoadedDocument:
    """Sections with title, date, author, extractor and quality (best effort on the metadata, never raises there)."""
    extractor = extractor_for(path)
    if extractor is None:
        check_available(path)
    document = extractor.load(path) if extractor is not None else LoadedDocument([])
    document.extractor = document.extractor or (extractor.name if extractor else "")
    document.title = (document.title or _title_from_name(path))[:120]
    document.date = document.date or _file_date(path)
    document.author = (document.author or "")[:120]
    document.quality = document.quality or text_quality(document)
    return document


def load_document(path: Path) -> list[Section]:
    """
    Text sections of the document: an empty list for an unknown format, FormatUnavailable for a known format that
    nothing on this computer reads (the message says what to install).
    """
    extractor = extractor_for(path)
    if extractor is None:
        check_available(path)
        return []
    return extractor.load(path).sections
