"""EPUB books (DRM refused)."""

from __future__ import annotations

import html
import posixpath
import re
from pathlib import Path

from engine.formats.common.safety import (DrmProtected, SafeZip)

from engine.knowledge.loaders.documents.model import LoadedDocument, Section, _iso_date
from engine.knowledge.loaders.documents.odf import DUBLIN_CORE
from engine.knowledge.loaders.documents.text import HTML_TITLE, html_text


# ---------------------------------------------------------------------------
# E-books, email, RTF
# ---------------------------------------------------------------------------

EPUB_CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
OPF = "http://www.idpf.org/2007/opf"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
XML_ENCRYPTION = "http://www.w3.org/2001/04/xmlenc#"
# Font obfuscation (IDPF, Adobe) is not DRM: the fonts are not read anyway
FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
DRM_MARKERS = ("META-INF/rights.xml", "META-INF/sinf.xml", "META-INF/license.lcpl")   # Adobe ADEPT, Apple, Readium LCP
NAV_LINK = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]*)(?:#[^\"']*)?[\"'][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)
NAV_TOC = re.compile(r"<nav\b[^>]*epub:type\s*=\s*[\"'][^\"']*\btoc\b[^\"']*[\"'][^>]*>(.*?)</nav>", re.IGNORECASE | re.DOTALL)


def _joined(base: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(base, href)) if base else posixpath.normpath(href)


def _epub_encrypted(archive: SafeZip, base: str, spine: list[str]) -> bool:
    """True when a chapter of the spine is encrypted (META-INF/encryption.xml) or a DRM licence file is present."""
    if any(marker in archive for marker in DRM_MARKERS):
        return True
    if "META-INF/encryption.xml" not in archive:
        return False
    encrypted = set()
    for data in archive.xml("META-INF/encryption.xml").iter(f"{{{XML_ENCRYPTION}}}EncryptedData"):
        method = data.find(f"{{{XML_ENCRYPTION}}}EncryptionMethod")
        reference = data.find(f".//{{{XML_ENCRYPTION}}}CipherReference")
        if reference is not None and (method is None or method.get("Algorithm") not in FONT_OBFUSCATION):
            encrypted.add(posixpath.normpath(reference.get("URI") or ""))
    return any(_joined(base, href) in encrypted for href in spine)


def _epub_toc(archive: SafeZip, opf, base: str, manifest: dict[str, dict]) -> dict[str, str]:
    """Chapter file -> its title in the table of contents: the EPUB 3 nav document, else the EPUB 2 NCX."""
    titles: dict[str, str] = {}
    nav = next((item for item in manifest.values() if "nav" in item["properties"].split()), None)
    if nav is not None:
        nav_path = _joined(base, nav["href"])
        try:
            markup = archive.read(nav_path, 8 * 1024 * 1024).decode("utf-8", errors="replace")
        except KeyError:
            markup = ""
        toc = NAV_TOC.search(markup)
        for href, label in NAV_LINK.findall(toc.group(1) if toc else markup):
            text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", label)).split())
            target = _joined(posixpath.dirname(nav_path), href) if href else ""
            if target and text and target not in titles:
                titles[target] = text
    spine = opf.find(f"{{{OPF}}}spine")
    ncx_id = spine.get("toc") if spine is not None else None
    if not titles and ncx_id in manifest:
        ncx_path = _joined(base, manifest[ncx_id]["href"])
        try:
            ncx = archive.xml(ncx_path)
        except KeyError:
            return titles
        for point in ncx.iter(f"{{{NCX}}}navPoint"):
            label = point.find(f"{{{NCX}}}navLabel/{{{NCX}}}text")
            content = point.find(f"{{{NCX}}}content")
            src = (content.get("src") or "").split("#", 1)[0] if content is not None else ""
            text = " ".join((label.text or "").split()) if label is not None else ""
            target = _joined(posixpath.dirname(ncx_path), src) if src else ""
            if target and text and target not in titles:
                titles[target] = text
    return titles


def load_epub_document(path: Path) -> LoadedDocument:
    """
    EPUB 2 / 3 with the standard library: one section per document of the spine (reading order), titled from the
    table of contents (nav / NCX), else its <title> or first heading; footnotes stay in the text, marked as notes.
    DRM-encrypted books are reported (DrmProtected), never decrypted.
    """
    with SafeZip(path) as archive:
        container = archive.xml("META-INF/container.xml")
        rootfile = container.find(f".//{{{EPUB_CONTAINER}}}rootfile")
        if rootfile is None:
            raise ValueError("EPUB without a rootfile")
        opf_path = rootfile.get("full-path") or ""
        opf = archive.xml(opf_path)
        base = posixpath.dirname(opf_path)
        manifest = {item.get("id"): {"href": item.get("href") or "", "properties": item.get("properties") or ""}
                    for item in opf.iter(f"{{{OPF}}}item")}
        spine = [manifest[ref.get("idref")]["href"] for ref in opf.iter(f"{{{OPF}}}itemref") if ref.get("idref") in manifest]
        if _epub_encrypted(archive, base, spine):
            raise DrmProtected("this EPUB")
        toc = _epub_toc(archive, opf, base, manifest)
        sections = []
        for number, href in enumerate(spine, 1):
            name = _joined(base, href)
            try:
                markup = archive.read(name).decode("utf-8", errors="replace")
            except KeyError:
                continue
            text = html_text(markup)
            if not text:
                continue
            chapter = toc.get(name, "")
            if not chapter:
                match = HTML_TITLE.search(markup) or re.search(r"<h[12][^>]*>(.*?)</h[12]>", markup, re.IGNORECASE | re.DOTALL)
                chapter = html.unescape(re.sub(r"<[^>]+>|\s+", " ", match.group(1))).strip() if match else ""
            sections.append(Section(text, f"chapter {number}" + (f" · {chapter[:60]}" if chapter else "")))

    def metadata(name: str) -> str:
        found = opf.find(f".//{{{DUBLIN_CORE}}}{name}")
        return (found.text or "").strip() if found is not None else ""

    return LoadedDocument(sections, metadata("title"), _iso_date(metadata("date")), [], metadata("creator"), "epub-zip")
