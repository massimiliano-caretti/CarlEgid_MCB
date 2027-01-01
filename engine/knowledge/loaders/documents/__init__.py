"""
Text extraction from the documents to index.

Every loader returns a LoadedDocument: "sections" (text + readable position, e.g. "page 3", "slide 2",
"lines 1-80") so that citations point to the right place, plus the title, date and author of the document, the
pages without a text layer (scans: OCR candidates), the extractor that read it and a quality mark.

Extractors are a registry (EXTRACTORS): each one names the formats it covers and what it needs, a Python package
(`requires`) and/or one of some programs (`programs`, engine/formats/common/programs.py); a format is supported
when its first extractor that can run here exists (nothing is ever installed by CarlEgid). When a known format has
no usable extractor, load_document raises FormatUnavailable with what to install, and unavailable_formats() lists
it for the Documents panel. Formats:
  here                text and code (many extensions), Markdown, CSV, HTML / XHTML, PDF (pypdf; Docling as an
                      optional fallback for PDFs whose text layer is poor, only when it is installed), Word (docx),
                      OpenDocument text (odt, ott), PowerPoint (pptx, with the tables and the speaker notes), Excel
                      (xlsx), EPUB 2 / 3 (spine order, chapter titles from the nav / NCX table of contents,
                      footnotes, DRM detected), email (eml; Outlook msg when extract_msg is installed), RTF,
                      Jupyter notebook (ipynb)
  engine/formats/signatures   signed files (.p7m also nested, .tsd, .m7m): the signed content read by its own loader, after
                      a section with the signers and the verification
  engine/formats/pim          mail archives (mbox; Outlook pst / ost through readpst), calendars (ics, icalendar package),
                      contacts (vCard 2.1 / 3.0 / 4.0; a .vcf that is a genomic VCF is not a document)
  ebook_loaders.py    FB2 / FB2.ZIP, MOBI / AZW / AZW3 / PRC / PDB, comics (CBZ / CBR / CB7 / CBT), DjVu, CHM,
                      HTMLZ / TXTZ, LIT / LRF / RB / SNB / TCR / PML / AZW4 (Calibre)
  office_loaders.py   ODS / ODP / ODG and the flat ODF files, OOXML Word / PowerPoint from their XML (macro-enabled
                      and template variants), legacy and other office formats through LibreOffice (doc, xls, ppt,
                      WordPerfect, Works, Visio, Publisher...), Apple Pages / Numbers / Keynote, XPS / OXPS
  markup_loaders.py   reStructuredText, AsciiDoc, Org, LaTeX (commands stripped, headings kept), subtitles (SRT,
                      VTT, ASS / SSA, SBV, LRC), man pages, MHTML
  health_loaders.py   HL7 v2 messages (.hl7) and FHIR JSON / XML (by content): in words, patient identifiers masked
  graphics_loaders.py SVG drawings: title, description, the text of the drawing, layers (engine/formats/graphics)
  legislation_loaders.py  Akoma Ntoso / Normattiva (NIR) XML laws: one section per article (engine/formats/legislation)
  diagram_loaders.py  draw.io (.drawio / .dio), Mermaid (.mmd), PlantUML (.puml), Graphviz (.gv): the structure in
                      words (engine/formats/diagrams)
  engine/formats/finance      XBRL (.xbrl, or an .xml instance), bank files (.ofx, .qfx, .qif, .sta / .mt940, CBI; camt /
                      pain .xml) and SAF-T .xml: the readable view with balances and checks (load_finance_document)
  musicfile_loaders.py ChordPro chord sheets (description + chords over lyrics), Reaper / Ardour / LMMS / Hydrogen
                      projects (tracks, tempo, markers, plugins, media): engine/formats/musician_files
  audio_loaders.py    playlists (.m3u / .m3u8 / .pls) and cue sheets (.cue): entries and tracks in words (engine/formats/audio)
Untrusted input: zip-based documents open through format_safety.SafeZip (the archive limits of the safe
extractor), XML through format_safety.safe_xml (entity declarations refused), programs in the sandbox.

Tables (Word, OpenDocument, PowerPoint, Excel, CSV) become Markdown tables in their position, so a chunk that
starts inside a table repeats the header row (text_chunker.py).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, odf, text, ebook, mail, office, pdf, rtf, registry. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
import csv
import email
import email.policy
import email.utils
import html
import importlib.util
import json
import logging
import posixpath
import re
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from engine.formats.common.programs import has_program, missing_message, requirement_text
from engine.formats.common.safety import (DamagedDocument, DrmProtected, FormatUnavailable, SafeZip, check_zip_document,
                                           safe_xml)

from engine.knowledge.loaders.documents.model import (
    LINES_PER_TEXT_SECTION,
    LoadedDocument,
    MAX_SPREADSHEET_ROWS,
    MAX_TABLE_ROWS,
    QUALITY_EMPTY,
    QUALITY_OK,
    QUALITY_SPARSE,
    SPARSE_CHARS_PER_UNIT,
    Section,
    TEXT_EXTENSIONS,
    _clean_cell,
    _file_date,
    _iso_date,
    _title_from_name,
    logger,
    markdown_table,
    text_quality,
)
from engine.knowledge.loaders.documents.odf import (
    DUBLIN_CORE,
    ODF_META,
    ODF_OFFICE,
    ODF_TABLE,
    ODF_TEXT,
    _odf_text,
    load_odt_document,
    odf_metadata,
    odf_roots,
)
from engine.knowledge.loaders.documents.text import (
    FOOTNOTE_TYPES,
    HTML_TITLE,
    MARKDOWN_HEADING,
    _HtmlText,
    html_text,
    load_csv,
    load_html,
    load_ipynb,
    load_markdown,
    load_text,
    markdown_sections,
)
from engine.knowledge.loaders.documents.ebook import (
    DRM_MARKERS,
    EPUB_CONTAINER,
    FONT_OBFUSCATION,
    NAV_LINK,
    NAV_TOC,
    NCX,
    OPF,
    XML_ENCRYPTION,
    _epub_encrypted,
    _epub_toc,
    _joined,
    load_epub_document,
)
from engine.knowledge.loaders.documents.mail import (
    _decoded_payload,
    _mail_document,
    load_eml_document,
    load_msg_document,
)
from engine.knowledge.loaders.documents.office import (
    _office_properties,
    load_docx,
    load_docx_document,
    load_pptx,
    load_pptx_document,
    load_xlsx,
    load_xlsx_document,
)
from engine.knowledge.loaders.documents.pdf import (
    _load_pdf_docling,
    _load_pdf_pypdf,
    load_pdf,
    load_pdf_document,
)
from engine.knowledge.loaders.documents.rtf import (
    RTF_DESTINATIONS,
    RTF_SYMBOLS,
    RTF_TOKEN,
    load_rtf_document,
    rtf_text,
)
from engine.knowledge.loaders.documents.registry import (
    COMPOUND_EXTENSIONS,
    EXTRACTORS,
    Extractor,
    FINANCE_EXTENSIONS,
    LEGISLATION_EXTRACTOR,
    LIBREOFFICE_EXTENSIONS,
    LOADERS,
    LOADER_MODULES,
    MAN_EXTENSIONS,
    NUMBERED_MAN_SUFFIX,
    PACKAGE_NAMES,
    RICH_EXTENSIONS,
    ROFF_START,
    SUPPORTED_EXTENSIONS,
    _finance_loader,
    _lazy,
    _load_html_document,
    _load_markdown_document,
    _missing_extractor,
    _pim,
    _signed,
    _simple,
    check_available,
    document_suffix,
    extractor_for,
    is_supported_document,
    load_document,
    load_document_full,
    looks_like_roff,
    supported_extensions,
    unavailable_details,
    unavailable_formats,
)
