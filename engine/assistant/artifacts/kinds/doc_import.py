"""
A Word document as the document kind's Markdown, through python-docx ONLY when it is already installed.

  missing_docx()          None, or the "not installed" message
  docx_to_markdown(data)  (Markdown, {path: image bytes}): headings (Title, Heading 1-6), paragraphs with bold /
                          italic / underline / strike / links, bulleted and numbered lists with their levels, quotes,
                          tables (pipe tables) and the pictures (images/imageN.<ext>), in the document's order;
                          a run's colour and its shading or highlight as <span style="color: #..; background-color:
                          #.."> and a paragraph's centre / right / justified alignment as <div align="..">, the
                          document kind's own subset (doc_markup.py; black text and white shading are no colour)
Other formats (odt, rtf, doc, pages...) are first converted to .docx by LibreOffice (importing.py).
"""

from __future__ import annotations

import importlib.util
import io
import re

NOT_INSTALLED = ("python-docx is not installed, so a Word document cannot be read. Install it into CarlEgid's Python "
                 "with `python -m pip install python-docx` (CarlEgid never installs it by itself).")
MAX_IMAGES = 200
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/svg+xml": "svg"}
_SPECIAL = re.compile(r"([\\`*_\[\]<>$|])")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_BLIP = ".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
# Word's highlight colours (w:highlight w:val)
HIGHLIGHTS = {"yellow": "#ffff00", "green": "#00ff00", "cyan": "#00ffff", "magenta": "#ff00ff", "blue": "#0000ff",
              "red": "#ff0000", "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000",
              "darkMagenta": "#800080", "darkRed": "#800000", "darkYellow": "#808000", "darkGray": "#808080",
              "lightGray": "#c0c0c0", "black": "#000000"}
ALIGNMENTS = {"center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}


def missing_docx() -> str | None:
    return None if importlib.util.find_spec("docx") else NOT_INSTALLED


def _escape(text: str) -> str:
    return _SPECIAL.sub(r"\\\1", text)


def _marked(text: str, run) -> str:
    if not text.strip():
        return text
    lead, core, tail = re.match(r"^(\s*)(.*?)(\s*)$", text, re.S).groups()
    style = run.style.font if run.style is not None else None          # a character style ("Strong", "Emphasis")
    for name, mark in (("bold", "**"), ("italic", "*"), ("underline", "++"), ("strike", "~~")):
        on = getattr(run.font, name)
        if on is None and style is not None:
            on = getattr(style, name)
        if on:
            core = f"{mark}{core}{mark}"
    colours = _colours(run)
    return lead + (f'<span style="{colours}">{core}</span>' if colours else core) + tail


def _colours(run) -> str:
    """The run's own text colour and shading / highlight, in doc_markup's canonical style ("" when none)."""
    from engine.assistant.artifacts.kinds.doc_markup import style
    properties = run._element.rPr
    if properties is None:
        return ""
    found = []
    colour = properties.find(f"{_W}color")
    value = (colour.get(f"{_W}val") or "") if colour is not None else ""
    if re.fullmatch(r"[0-9A-Fa-f]{6}", value) and value != "000000":
        found.append(f"color: #{value}")
    shading, marker = properties.find(f"{_W}shd"), properties.find(f"{_W}highlight")
    fill = (shading.get(f"{_W}fill") or "") if shading is not None else ""
    if re.fullmatch(r"[0-9A-Fa-f]{6}", fill) and fill.upper() != "FFFFFF":
        found.append(f"background-color: #{fill}")
    elif marker is not None and marker.get(f"{_W}val") in HIGHLIGHTS:
        found.append(f"background-color: {HIGHLIGHTS[marker.get(f'{_W}val')]}")
    return style("; ".join(found))


def _alignment(paragraph) -> str:
    properties = paragraph._p.pPr
    found = properties.find(f"{_W}jc") if properties is not None else None
    return ALIGNMENTS.get(found.get(f"{_W}val") or "", "") if found is not None else ""


class _Reader:
    def __init__(self, document):
        self.document = document
        self.images: dict[str, bytes] = {}

    def picture(self, run) -> str:
        found = []
        for blip in run._element.findall(_BLIP):
            key = blip.get(_EMBED)
            part = self.document.part.related_parts.get(key) if key else None
            extension = IMAGE_TYPES.get(getattr(part, "content_type", ""))
            if part is None or extension is None or len(self.images) >= MAX_IMAGES:
                continue
            path = f"images/image{len(self.images) + 1}.{extension}"
            self.images[path] = part.blob
            found.append(f"![]({path})")
        return "".join(found)

    def inline(self, paragraph) -> str:
        from docx.text.hyperlink import Hyperlink

        parts = []
        for item in paragraph.iter_inner_content():
            if isinstance(item, Hyperlink):
                label = "".join(_escape(run.text) for run in item.runs).strip()
                address = item.address or ""
                parts.append(f"[{label or address}]({address.replace(' ', '%20')})" if address else label)
                continue
            parts.append(self.picture(item) + _marked(_escape(item.text).replace("\n", "\\\n"), item))
        return re.sub(r"[ \t]+", " ", "".join(parts)).strip()

    @staticmethod
    def list_info(paragraph) -> tuple[str, int] | None:
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        properties = paragraph._p.pPr
        numbered = properties is not None and properties.numPr is not None
        if not numbered and not style.lower().startswith("list"):
            return None
        level = 0
        if numbered and properties.numPr.ilvl is not None:
            level = int(properties.numPr.ilvl.val or 0)
        match = re.search(r"(\d)$", style)
        if match and not numbered:
            level = int(match.group(1)) - 1
        return ("1." if "number" in style.lower() else "-"), min(max(level, 0), 6)

    def paragraph(self, paragraph) -> tuple[str, str]:
        """(kind, Markdown line): list lines ("list-" / "list1." at the top level, "list" nested) of one list join
        without a blank line; an aligned paragraph or heading is "block:<alignment>"."""
        text = self.inline(paragraph)
        if not text:
            return "empty", ""
        style = ((paragraph.style.name if paragraph.style is not None else "") or "").lower()
        aligned = "block:" + _alignment(paragraph) if _alignment(paragraph) else "block"
        if style == "title":
            return aligned, f"# {text}"
        heading = re.match(r"heading (\d)", style)
        if heading:
            return aligned, "#" * min(int(heading.group(1)), 6) + f" {text}"
        found = self.list_info(paragraph)
        if found:
            marker, level = found
            return f"list{marker if level == 0 else ''}", ("   " if marker == "1." else "  ") * level + f"{marker} {text}"
        if "quote" in style:
            return "block", f"> {text}"
        return aligned, re.sub(r"^([#>+-]|\d+[.)])(?=\s)", r"\\\1", text)

    def table(self, table) -> str:
        rows = []
        for row in table.rows:
            cells = [" ".join(self.inline(p) for p in cell.paragraphs).strip() or " "
                     for cell in row.cells]
            rows.append(cells)
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [" "] * (width - len(row)) for row in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
        lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
        return "\n".join(lines)


def docx_to_markdown(data: bytes) -> tuple[str, dict[str, bytes]]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(data))
    reader = _Reader(document)
    blocks: list[str] = []
    previous = ""
    for element in document.element.body.iterchildren():
        if element.tag == f"{_W}p":
            kind, line = reader.paragraph(Paragraph(element, document))
            if kind == "empty":
                previous = ""
                continue
            if kind.startswith("block:"):              # a run of paragraphs aligned alike: one <div align>
                how = kind[6:]
                if previous == kind:
                    blocks[-1] = blocks[-1][:-len("\n\n</div>")] + f"\n\n{line}\n\n</div>"
                else:
                    blocks.append(f'<div align="{how}">\n\n{line}\n\n</div>')
                previous = kind
                continue
            nested = kind == "list" and previous.startswith("list")
            if kind.startswith("list") and previous.startswith("list") and (nested or kind == previous):
                blocks[-1] += "\n" + line
            else:
                blocks.append(line)
            previous = previous if nested else kind
        elif element.tag == f"{_W}tbl":
            made = reader.table(Table(element, document))
            if made:
                blocks.append(made)
            previous = ""
    return "\n\n".join(blocks).strip() + "\n", reader.images
