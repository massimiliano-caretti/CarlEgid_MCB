"""
Documents translated through their own XML, so the layout stays: DOCX, PPTX, XLSX (Office Open XML) and ODT / ODP /
ODS (OpenDocument); subtitles SRT / VTT with their timing kept.

One unit per paragraph ("<part>#<n>": word/document.xml#12, ppt/slides/slide3.xml#2, content.xml#40) or per shared
string of a workbook (xl/sharedStrings.xml#5). DOCX reads the body, headers, footers, footnotes, endnotes and
comments; PPTX the slides and their notes; XLSX the shared strings and the cells typed as inline strings
(numbers, formulas and their cached results are never touched); ODF the content.xml paragraphs and headings. A
paragraph inside a text box or a table is its own unit (its runs are never counted twice).

Writing keeps everything around the text: page layout, styles, tables, images, fields, numbering, the zip members
and their order (ODF's "mimetype" stays first and stored). The translated text of a paragraph goes into its longest
run (its formatting is kept; the other runs are emptied, not removed), so inline formatting INSIDE a paragraph
(one bold word) is not carried over: the tool says so. ODF: the text goes into the paragraph itself, inline spans
and space / tab elements are emptied.

The namespace declarations of each XML part are written back even when ElementTree would drop the unused ones
(Word refuses a document whose mc:Ignorable names an undeclared prefix).

Subtitles: one unit per cue (its number), the text (tags kept) translated, start / end times unchanged.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from engine.domains.humanities.translation.units import MAX_UNITS, Catalogue, TranslationFormatError, Unit
from engine.domains.humanities.translation.xmlfmt import _local, parse, to_text

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ODF_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
OOXML_PARAGRAPH = {"docx": (W, "p", "t"), "pptx": (A, "p", "t")}
ODF_INLINE = {"span", "a", "ruby-base", "meta"}
ODF_SPACES = {"s": " ", "tab": "\t", "line-break": "\n"}
DOCUMENT_FORMATS = ("docx", "pptx", "xlsx", "odt", "odp", "ods")
SUBTITLE_FORMATS = ("srt", "vtt")


def _parts(archive, fmt: str) -> list[str]:
    names = archive.namelist()
    if fmt == "docx":
        wanted = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$")
    elif fmt == "pptx":
        wanted = re.compile(r"^ppt/(slides/slide\d+|notesSlides/notesSlide\d+)\.xml$")
    elif fmt == "xlsx":
        wanted = re.compile(r"^xl/(sharedStrings|worksheets/sheet\d+)\.xml$")
    else:
        wanted = re.compile(r"^content\.xml$")

    def order(name: str):
        return [int(n) if n.isdigit() else n for n in re.split(r"(\d+)", name)]

    return sorted((n for n in names if wanted.match(n)), key=order)


def _parents(root: ET.Element) -> dict:
    return {child: parent for parent in root.iter() for child in parent}


def _owner(node, parents: dict, paragraph_tags: set):
    """The nearest paragraph above node."""
    parent = parents.get(node)
    while parent is not None and parent.tag not in paragraph_tags:
        parent = parents.get(parent)
    return parent


def _paragraphs(root: ET.Element, fmt: str):
    """(paragraph, its own text nodes) in document order."""
    parents = _parents(root)
    if fmt in OOXML_PARAGRAPH:
        ns, p_name, t_name = OOXML_PARAGRAPH[fmt]
        p_tag, t_tag = f"{{{ns}}}{p_name}", f"{{{ns}}}{t_name}"
        runs: dict = {}
        for node in root.iter(t_tag):
            owner = _owner(node, parents, {p_tag})
            if owner is not None:
                runs.setdefault(owner, []).append(node)
        return [(p, runs[p]) for p in root.iter(p_tag) if p in runs]
    if fmt == "xlsx":
        t_tag = f"{{{S}}}t"
        holders = [e for e in root.iter() if e.tag in (f"{{{S}}}si", f"{{{S}}}is")]
        return [(holder, [t for t in holder.iter(t_tag) if _local(parents.get(t).tag) in ("si", "is", "r")])
                for holder in holders]
    tags = {f"{{{ODF_TEXT}}}p", f"{{{ODF_TEXT}}}h"}
    out = []
    for p in root.iter():
        if p.tag in tags:
            out.append((p, [n for n in p.iter() if n is not p and _owner(n, parents, tags) is p]))
    return out


def _odf_text(p: ET.Element, own: list) -> str:
    own_set = set(own)
    parts = [p.text or ""]

    def walk(element):
        for child in element:
            if child not in own_set:
                continue
            name = _local(child.tag)
            if child.tag.startswith(f"{{{ODF_TEXT}}}") and name in ODF_SPACES:
                parts.append(ODF_SPACES[name] * (int(child.get(f"{{{ODF_TEXT}}}c", "1") or 1) if name == "s" else 1))
            elif child.tag.startswith(f"{{{ODF_TEXT}}}") and name in ODF_INLINE:
                parts.append(child.text or "")
                walk(child)
            parts.append(child.tail or "")

    walk(p)
    return "".join(parts)


def _text(paragraph, nodes, fmt: str) -> str:
    if fmt in ("odt", "odp", "ods"):
        return _odf_text(paragraph, nodes)
    return "".join(node.text or "" for node in nodes)


def read_document(path: Path, fmt: str) -> Catalogue:
    from engine.formats.common.safety import SafeZip

    units = []
    try:
        with SafeZip(path) as archive:
            for part in _parts(archive, fmt):
                root, _prefixes = parse(archive.read(part))
                for index, (paragraph, nodes) in enumerate(_paragraphs(root, fmt), 1):
                    text = _text(paragraph, nodes, fmt)
                    if text.strip():
                        units.append(Unit(f"{part}#{index}", text))
                    if len(units) > MAX_UNITS:
                        raise TranslationFormatError("too many paragraphs")
    except zipfile.BadZipFile as exc:
        raise TranslationFormatError(f"not a {fmt.upper()} file (bad zip): {exc}") from exc
    return Catalogue(fmt, units, bilingual=False, has_states=False, extra={"path": str(path)})


def _declarations(raw: bytes) -> dict[str, str]:
    head = raw[:20000].decode("utf-8", errors="replace")
    start = re.search(r"<(?!\?|!)[^>]*>", head)
    return dict(re.findall(r'xmlns(?::([\w.-]+))?="([^"]*)"', start.group(0))) if start else {}


def _serialise_part(root: ET.Element, raw: bytes) -> bytes:
    declared = _declarations(raw)
    text = to_text(root, declared)
    start = re.match(r"<[^>]*>", text)
    missing = "".join(f' xmlns:{prefix}="{uri}"' for prefix, uri in declared.items()
                      if prefix and f"xmlns:{prefix}=" not in start.group(0))
    if missing:
        end = start.end() - (2 if start.group(0).endswith("/>") else 1)
        text = text[:end] + missing + text[end:]
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + text).encode("utf-8")


def _put(paragraph, nodes, text: str, fmt: str) -> None:
    if fmt in ("odt", "odp", "ods"):
        parents = {child: parent for parent in paragraph.iter() for child in parent}
        for node in nodes:
            name = _local(node.tag)
            if node.tag.startswith(f"{{{ODF_TEXT}}}") and name in ODF_SPACES:
                parents[node].remove(node)
                continue
            if node.tag.startswith(f"{{{ODF_TEXT}}}") and name in ODF_INLINE:
                node.text = None
            node.tail = None
        paragraph.text = text
        return
    keep = max(nodes, key=lambda node: len(node.text or ""))
    for node in nodes:
        node.text = ""
    keep.text = text
    if fmt in ("docx", "xlsx") or text != text.strip():
        keep.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def write_document(catalogue: Catalogue, output: Path) -> int:
    """The document with the translated paragraphs written to output (a new file); the number of paragraphs changed."""
    from engine.formats.common.safety import SafeZip

    fmt = catalogue.format
    by_key = {unit.key: unit for unit in catalogue.units if unit.translated}
    changed = 0
    with SafeZip(Path(catalogue.extra["path"])) as archive, zipfile.ZipFile(output, "w") as out:
        parts = set(_parts(archive, fmt))
        for info in archive.infolist():
            data = archive.read(info.filename)
            if info.filename in parts:
                root, _prefixes = parse(data)
                touched = False
                for index, (paragraph, nodes) in enumerate(_paragraphs(root, fmt), 1):
                    unit = by_key.get(f"{info.filename}#{index}")
                    if unit is not None and (nodes or fmt in ("odt", "odp", "ods")):
                        _put(paragraph, nodes, unit.target or "", fmt)
                        changed += 1
                        touched = True
                if touched:
                    data = _serialise_part(root, data)
            out.writestr(info, data)
    return changed


# --------------------------------------------------------------------------- #
# Subtitles
# --------------------------------------------------------------------------- #

def read_subtitles(data: bytes, fmt: str) -> Catalogue:
    from engine.formats.subtitles.cues import SubtitleError, parse_subtitles

    try:
        parsed = parse_subtitles(data.decode("utf-8-sig", errors="replace"), fmt)
    except SubtitleError as exc:
        raise TranslationFormatError(str(exc)) from exc
    units = [Unit(str(index), cue.text, max_length=0) for index, cue in enumerate(parsed.cues, 1)]
    return Catalogue(parsed.format, units, bilingual=False, has_states=False, extra={"parsed": parsed})


def write_subtitles(catalogue: Catalogue) -> bytes:
    from dataclasses import replace

    from engine.formats.subtitles.cues import write_subtitles as write

    parsed = catalogue.extra["parsed"]
    by_key = {unit.key: unit for unit in catalogue.units}
    cues = []
    for index, cue in enumerate(parsed.cues, 1):
        unit = by_key.get(str(index))
        cues.append(replace(cue, text=unit.target) if unit is not None and unit.translated else cue)
    return write(cues, parsed.format, parsed.header).encode("utf-8")
