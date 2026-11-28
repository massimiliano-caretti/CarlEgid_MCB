"""The .docx package: XML names, reading and writing the parts, revision ids."""

from __future__ import annotations

import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from engine.formats.common.safety import MAX_XML_BYTES, SafeZip, check_xml


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
XML_NS = "http://www.w3.org/XML/1998/namespace"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
COMMENTS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
COMMENTS_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
OFFICE_DOCUMENT_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"


def w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


W_P, W_R, W_T, W_DELTEXT, W_PPR, W_RPR, W_TR, W_TRPR = (w(t) for t in ("p", "r", "t", "delText", "pPr", "rPr", "tr", "trPr"))
W_INS, W_DEL, W_MOVEFROM, W_MOVETO = w("ins"), w("del"), w("moveFrom"), w("moveTo")
INSERTED_TAGS = (W_INS, W_MOVETO)
DELETED_TAGS = (W_DEL, W_MOVEFROM)
REVISION_TAGS = INSERTED_TAGS + DELETED_TAGS
CHANGE_KINDS = {
    w("rPrChange"): "formatting changed", w("pPrChange"): "paragraph formatting changed",
    w("sectPrChange"): "section properties changed", w("tblPrChange"): "table properties changed",
    w("trPrChange"): "table row properties changed", w("tcPrChange"): "table cell properties changed",
    w("tblGridChange"): "table grid changed", w("numberingChange"): "numbering changed",
    w("cellIns"): "table cell inserted", w("cellDel"): "table cell deleted", w("cellMerge"): "table cells merged",
}
RUN_KINDS = {W_INS: "insertion", W_DEL: "deletion", W_MOVEFROM: "moved from", W_MOVETO: "moved to"}
# characters of a run (w:tab / w:br are also tab stops and section breaks elsewhere: only their w:r parents count)
RUN_TEXT = {W_T: None, W_DELTEXT: None, w("tab"): "\t", w("br"): "\n", w("cr"): "\n", w("noBreakHyphen"): "-",
            w("softHyphen"): ""}
FORMAT_NAMES = {
    "b": "bold", "bCs": "bold (complex script)", "i": "italic", "iCs": "italic (complex script)", "u": "underline",
    "strike": "strikethrough", "dstrike": "double strikethrough", "caps": "all caps", "smallCaps": "small caps",
    "vanish": "hidden", "color": "colour", "sz": "size", "szCs": "size (complex script)", "rFonts": "font",
    "highlight": "highlight", "vertAlign": "superscript / subscript", "shd": "shading", "jc": "alignment",
    "ind": "indentation", "spacing": "spacing", "numPr": "numbering", "pStyle": "paragraph style",
    "rStyle": "character style", "keepNext": "keep with next", "keepLines": "keep lines together",
    "pageBreakBefore": "page break before", "lang": "language", "outlineLvl": "outline level",
}
MAX_LISTED = 200            # revisions / comments listed in a description
SNIPPET = 160               # characters of a revision's text in the list
OFF_VALUES = {"0", "false", "off", "none"}


class DocxError(ValueError):
    """The document cannot be read or written (readable message for the model)."""


# --------------------------------------------------------------------------- #
# Package access
# --------------------------------------------------------------------------- #

def parse_xml(data: bytes):
    """lxml root of an untrusted XML part (entity declarations refused before parsing)."""
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, remove_blank_text=False)
    try:
        return etree.fromstring(check_xml(data), parser)
    except etree.XMLSyntaxError as exc:            # not a ValueError: the callers' error paths expect one
        raise DocxError(f"malformed XML part ({exc})") from exc


def serialize(root) -> bytes:
    from lxml import etree

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


class DocxPackage:
    """The parts of a .docx read in memory (within the archive limits); lxml roots parsed on demand."""

    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            with SafeZip(self.path) as archive:
                self.infos = [info for info in archive.infolist() if not info.is_dir()]
                self.data = {info.filename: archive.read(info.filename) for info in self.infos}
        except zipfile.BadZipFile as exc:
            raise DocxError(f"{self.path.name} is not a Word .docx file (not a zip package)") from exc
        self._roots: dict[str, object] = {}
        self.main = self._main_part()
        if self.main not in self.data:
            raise DocxError(f"{self.path.name} has no main document part (not a Word document)")

    def _main_part(self) -> str:
        if "_rels/.rels" in self.data:
            try:
                for rel in parse_xml(self.data["_rels/.rels"]).iter(f"{{{REL_NS}}}Relationship"):
                    if rel.get("Type") == OFFICE_DOCUMENT_REL:
                        return rel.get("Target", "").lstrip("/")
            except ValueError:                         # DocxError / UnsafeDocument: the usual name
                pass
        return "word/document.xml"

    def root(self, name: str):
        if name not in self._roots:
            if name not in self.data:
                return None
            if len(self.data[name]) > MAX_XML_BYTES:
                raise DocxError(f"part too large: {name}")
            self._roots[name] = parse_xml(self.data[name])
        return self._roots[name]

    @property
    def folder(self) -> str:
        return self.main.rsplit("/", 1)[0] if "/" in self.main else ""

    def part(self, short: str) -> str:
        """Name of a part next to the main document (word/comments.xml...)."""
        return f"{self.folder}/{short}" if self.folder else short

    def story_parts(self) -> list[str]:
        """The parts that hold text: main document, footnotes, endnotes, headers, footers, comments."""
        names = [self.main]
        pattern = re.compile(re.escape(self.folder + "/") + r"(footnotes|endnotes|header\d*|footer\d*|comments)\.xml$")
        names += sorted(name for name in self.data if pattern.match(name))
        return names


# --------------------------------------------------------------------------- #
# Writing helpers
# --------------------------------------------------------------------------- #

def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class IdSource:
    """Fresh w:id values (above every numeric id already in the parts)."""

    def __init__(self, *roots):
        top = 0
        for root in roots:
            if root is None:
                continue
            for element in root.iter():
                value = element.get(w("id")) if isinstance(element.tag, str) else None
                if value and value.lstrip("-").isdigit():
                    top = max(top, int(value))
        self.next = top + 1

    def take(self) -> str:
        value = str(self.next)
        self.next += 1
        return value


def write_package(package: DocxPackage, output: Path, replaced: dict[str, bytes]) -> None:
    """A copy of the package with some parts replaced / added (the original file is never written)."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    try:
        with zipfile.ZipFile(temporary, "w") as target:
            written = set()
            for info in package.infos:
                data = replaced.get(info.filename, package.data[info.filename])
                clone = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                clone.compress_type = info.compress_type
                clone.external_attr = info.external_attr
                target.writestr(clone, data)
                written.add(info.filename)
            for name, data in replaced.items():
                if name not in written:
                    target.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)          # our own half-written temporary file, never a user file
        raise


def _ensure_comments_part(package: DocxPackage, replaced: dict[str, bytes]):
    """The comments.xml root (created with its relationship and content type when the document had none)."""
    from lxml import etree

    name = package.part("comments.xml")
    root = package.root(name)
    if root is not None:
        return root, name
    root = etree.Element(w("comments"), nsmap={"w": W_NS})
    package._roots[name] = root
    rels_name = package.part("_rels/" + package.main.rsplit("/", 1)[-1] + ".rels")
    rels = package.root(rels_name)
    if rels is None:
        rels = etree.Element(f"{{{REL_NS}}}Relationships", nsmap={None: REL_NS})
        package._roots[rels_name] = rels
    used = {rel.get("Id") for rel in rels}
    number = 1
    while f"rId{number}" in used:
        number += 1
    relation = etree.SubElement(rels, f"{{{REL_NS}}}Relationship")
    relation.set("Id", f"rId{number}")
    relation.set("Type", COMMENTS_REL)
    relation.set("Target", "comments.xml")
    replaced[rels_name] = serialize(rels)
    types = package.root("[Content_Types].xml")
    if types is not None and not any(o.get("PartName") == "/" + name for o in types.iter(f"{{{CT_NS}}}Override")):
        override = etree.SubElement(types, f"{{{CT_NS}}}Override")
        override.set("PartName", "/" + name)
        override.set("ContentType", COMMENTS_CT)
        replaced["[Content_Types].xml"] = serialize(types)
    return root, name
