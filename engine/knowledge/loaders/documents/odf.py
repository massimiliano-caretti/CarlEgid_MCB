"""OpenDocument text."""

from __future__ import annotations

from pathlib import Path

from engine.formats.common.safety import (SafeZip, safe_xml)

from engine.knowledge.loaders.documents.model import LoadedDocument, Section, _iso_date, markdown_table


ODF_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
ODF_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
ODF_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
ODF_META = "urn:oasis:names:tc:opendocument:xmlns:meta:1.0"
DUBLIN_CORE = "http://purl.org/dc/elements/1.1/"


def _odf_text(element) -> str:
    """Text of an OpenDocument paragraph: spaces, tabs and line breaks are elements there."""
    parts = [element.text or ""]
    for child in element:
        tag = child.tag
        if tag == f"{{{ODF_TEXT}}}s":
            parts.append(" " * int(child.get(f"{{{ODF_TEXT}}}c") or 1))
        elif tag == f"{{{ODF_TEXT}}}tab":
            parts.append("\t")
        elif tag == f"{{{ODF_TEXT}}}line-break":
            parts.append("\n")
        else:
            parts.append(_odf_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def odf_roots(path: Path):
    """(content root, metadata root or None) of an OpenDocument file: a zip package, or a flat XML (fodt, fods...)."""
    with path.open("rb") as handle:
        packaged = handle.read(2) == b"PK"
    if not packaged:
        root = safe_xml(path.read_bytes())
        return root, root.find(f"{{{ODF_OFFICE}}}meta")
    with SafeZip(path) as archive:
        content = archive.xml("content.xml")
        meta = archive.xml("meta.xml") if "meta.xml" in archive else None
    return content, meta


def odf_metadata(meta) -> tuple[str, str, str]:
    """(title, date, author) of the OpenDocument metadata (the meta.xml root, or the office:meta element)."""
    if meta is None:
        return "", "", ""
    found = meta.find(f".//{{{DUBLIN_CORE}}}title")
    title = (found.text or "").strip() if found is not None else ""
    creator = meta.find(f".//{{{DUBLIN_CORE}}}creator")
    initial = meta.find(f".//{{{ODF_META}}}initial-creator")
    author = ((creator.text if creator is not None else "") or (initial.text if initial is not None else "") or "").strip()
    when = meta.find(f".//{{{DUBLIN_CORE}}}date")
    return title, _iso_date(when.text if when is not None else ""), author


def load_odt_document(path: Path) -> LoadedDocument:
    """OpenDocument text (odt, ott, fodt) with the standard library: headings, paragraphs, lists and tables in their order."""
    content, meta = odf_roots(path)
    body = content.find(f"{{{ODF_OFFICE}}}body/{{{ODF_OFFICE}}}text")
    sections, current, heading = [], [], "start"

    def close() -> None:
        if current:
            sections.append(Section("\n".join(current), f"section '{heading}'"))

    def visit(elements) -> None:
        nonlocal current, heading
        for element in elements:
            tag = element.tag
            if tag == f"{{{ODF_TEXT}}}h":
                text = _odf_text(element).strip()
                if text:
                    close()
                    current, heading = [text], text[:60]
            elif tag == f"{{{ODF_TEXT}}}p":
                text = _odf_text(element)
                if text.strip():
                    current.append(text)
            elif tag == f"{{{ODF_TEXT}}}list":
                for item in element.iter(f"{{{ODF_TEXT}}}p"):
                    text = _odf_text(item).strip()
                    if text:
                        current.append(f"- {text}")
            elif tag == f"{{{ODF_TABLE}}}table":
                rows = [[" ".join(_odf_text(p).strip() for p in cell.iter(f"{{{ODF_TEXT}}}p"))
                         for cell in row.iter(f"{{{ODF_TABLE}}}table-cell")] for row in element.iter(f"{{{ODF_TABLE}}}table-row")]
                table = markdown_table(rows)
                if table:
                    current.append(table)
            elif tag == f"{{{ODF_TEXT}}}section":
                visit(list(element))                   # sections of the document (text:section) hold paragraphs too

    visit(list(body) if body is not None else [])
    close()
    title, date, author = odf_metadata(meta)
    return LoadedDocument(sections, title, date, [], author, "odf-xml")
