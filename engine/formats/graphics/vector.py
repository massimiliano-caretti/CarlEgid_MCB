"""
Adobe Illustrator .ai and Encapsulated PostScript (.eps / .epsf / .epsi).

  .ai since Illustrator 9 is a PDF ("PDF compatible" files, the default) with Illustrator's private data inside:
      read through the existing PDF path — pypdf for the pages (artboards), size, metadata and text, poppler's
      pdftoppm (sandboxed) for the picture; a copy can be saved as .pdf. Without the PDF part (the option
      unticked when saving) only Illustrator itself can draw it: said so.
  .ai of the PostScript era and EPS: the DSC comments (%%BoundingBox, %%Title, %%Creator, %%CreationDate,
      %%LanguageLevel, %%DocumentFonts...) are read; the picture is drawn by Ghostscript when installed (sandboxed,
      -dSAFER: no file access outside the input, no network); a DOS EPS binary header (C5 D0 D3 C6) may carry a
      TIFF preview, used when Ghostscript is missing.
PostScript is a programming language: it only ever runs inside Ghostscript's SAFER mode in the sandbox.
"""

from __future__ import annotations

import re
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded

DSC_KEYS = ("BoundingBox", "HiResBoundingBox", "Title", "Creator", "CreationDate", "For", "LanguageLevel",
            "DocumentFonts", "DocumentNeededResources", "Pages", "AI8_CreatorVersion")
RENDER_DPI = 150
MAX_RENDER_PX = 6000
GS_TIMEOUT_S = 180


@dataclass
class VectorInfo:
    kind: str                           # "PDF-based Illustrator" | "PostScript Illustrator" | "EPS"
    pages: int = 0
    page_sizes: list[tuple[float, float]] = field(default_factory=list)       # points
    metadata: dict = field(default_factory=dict)
    dsc: dict = field(default_factory=dict)
    text: str = ""
    preview: str = ""                   # "TIFF" / "WMF" in a DOS EPS header
    illustrator_data: bool = False
    notes: list[str] = field(default_factory=list)


def _postscript(data: bytes) -> tuple[bytes, dict]:
    """(PostScript part, DOS EPS header info) of an EPS that may have the binary header."""
    if data[:4] == b"\xc5\xd0\xd3\xc6":
        ps_start, ps_length, _wmf_start, wmf_length, tiff_start, tiff_length = struct.unpack_from("<IIIIII", data, 4)
        header = {"tiff": (tiff_start, tiff_length) if tiff_length else None, "wmf": bool(wmf_length)}
        return data[ps_start:ps_start + ps_length], header
    return data, {}


def _dsc(postscript: bytes) -> dict:
    head = postscript[:256 * 1024].decode("latin-1", errors="replace")
    found = {}
    for key in DSC_KEYS:
        match = re.search(rf"^%%{key}:\s*(.+)$", head, re.MULTILINE)
        if match and "(atend)" not in match.group(1):
            found[key] = match.group(1).strip()[:300]
    return found


@guarded
def read_vector(path: Path) -> VectorInfo:
    check_size(path)
    data = Path(path).read_bytes()
    if data[:5] == b"%PDF-" or (b"%PDF-" in data[:1024] and Path(path).suffix.lower() == ".ai"):
        return _read_pdf_ai(path, data)
    postscript, header = _postscript(data)
    if not postscript.startswith(b"%!"):
        raise GraphicsError("neither PDF nor PostScript: an Illustrator file saved without PDF compatibility, or "
                            "not a vector file")
    info = VectorInfo("PostScript Illustrator" if Path(path).suffix.lower() == ".ai" else "EPS")
    info.dsc = _dsc(postscript)
    if header.get("tiff"):
        info.preview = "TIFF"
    elif header.get("wmf"):
        info.preview = "WMF"
    info.illustrator_data = b"%%AI" in postscript[:65536] or b"Adobe Illustrator" in postscript[:4096]
    box = info.dsc.get("HiResBoundingBox") or info.dsc.get("BoundingBox") or ""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", box)]
    if len(numbers) == 4:
        info.page_sizes = [(numbers[2] - numbers[0], numbers[3] - numbers[1])]
    strings = re.findall(rb"\(([^()\\]{3,200})\)\s*(?:show|Tj|TJ|ashow|widthshow)", postscript[:8 * 1024 * 1024])
    info.text = " ".join(s.decode("latin-1", errors="replace") for s in strings[:400])
    return info


def _read_pdf_ai(path: Path, data: bytes) -> VectorInfo:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    info = VectorInfo("PDF-based Illustrator" if Path(path).suffix.lower() == ".ai" else "PDF")
    try:
        reader = PdfReader(str(path))
        info.pages = len(reader.pages)
        for page in reader.pages[:200]:
            box = page.mediabox
            info.page_sizes.append((float(box.width), float(box.height)))
        meta = reader.metadata or {}
        for key in ("/Title", "/Creator", "/Producer", "/CreationDate", "/ModDate", "/Author"):
            if meta.get(key):
                info.metadata[key[1:]] = str(meta.get(key))[:200]
        texts = []
        for page in reader.pages[:50]:
            try:
                texts.append(page.extract_text() or "")
            except Exception:                   # a damaged content stream: the text of that page is skipped
                continue
        info.text = " ".join(" ".join(texts).split())[:20000]
    except (PdfReadError, OSError, ValueError, KeyError) as exc:
        raise GraphicsError(f"the PDF part is not readable: {exc}") from exc
    info.illustrator_data = b"AIPrivateData" in data or b"Illustrator" in data[:200_000]
    return info


def describe(path: Path, info: VectorInfo) -> str:
    sizes = ", ".join(f"{w:g}x{h:g} pt ({w / 72 * 25.4:.0f}x{h / 72 * 25.4:.0f} mm)" for w, h in info.page_sizes[:6])
    head = f"{info.kind} file {Path(path).name}"
    if info.pages:
        head += f": {info.pages} page{'s' if info.pages != 1 else ''} (artboards)"
    lines = [head + (f", size {sizes}" if sizes else "") + "."]
    for key, value in {**info.metadata, **info.dsc}.items():
        if key not in ("BoundingBox", "HiResBoundingBox"):
            lines.append(f"  {key}: {value}")
    if info.illustrator_data:
        lines.append("  Illustrator editing data is embedded (only Illustrator uses it).")
    if info.preview:
        lines.append(f"  DOS EPS header with a {info.preview} preview.")
    if info.text:
        lines.append(f"Text: {info.text[:3000]}")
    lines += info.notes
    return "\n".join(lines)


def short_description(path: Path) -> str:
    info = read_vector(path)
    size = f", {info.page_sizes[0][0]:g}x{info.page_sizes[0][1]:g} pt" if info.page_sizes else ""
    return f"{info.kind}{size}" + (f", {info.pages} pages" if info.pages > 1 else "") + (
        f", title {info.metadata.get('Title') or info.dsc.get('Title')}" if (info.metadata.get("Title")
                                                                           or info.dsc.get("Title")) else "")


# --------------------------------------------------------------------------- #
# Pictures
# --------------------------------------------------------------------------- #

def find_ghostscript(settings=None) -> str | None:
    from engine.core.platform.program_paths import find_configured, which_any

    choice = str(getattr(settings, "ghostscript", "auto") or "auto").strip()
    if choice.lower() == "off":
        return None
    if choice.lower() != "auto":
        return find_configured(choice)
    return which_any("gs", "gswin64c", "gswin32c")


def _dpi_for(size_pt: tuple[float, float] | None, max_px: int) -> int:
    if not size_pt or max(size_pt) <= 0:
        return RENDER_DPI
    return max(1, min(600, int(max_px * 72 / max(size_pt))))     # a huge page gets a low resolution, not huge pixels


def render(path: Path, page: int = 1, max_px: int = 2000, settings=None):
    """(PIL image, note) of a page of an .ai / EPS (pdftoppm for PDF-based files, Ghostscript for PostScript)."""
    from PIL import Image

    from engine.core.platform.program_paths import which
    from engine.formats.common.programs import ConversionFailed, run_program

    info = read_vector(path)
    source = Path(path).resolve()
    size = info.page_sizes[page - 1] if 0 < page <= len(info.page_sizes) else None
    dpi = _dpi_for(size, min(max_px, MAX_RENDER_PX))
    with tempfile.TemporaryDirectory(prefix="carlegid-vector-") as folder:
        work = Path(folder)
        target = work / "page.png"
        if info.kind in ("PDF-based Illustrator", "PDF"):
            program = which("pdftoppm")
            if program is None:
                raise GraphicsError("drawing the PDF part needs poppler's pdftoppm (poppler-utils), not installed")
            try:
                run_program([program, "-r", str(dpi), "-png", "-f", str(page), "-l", str(page), "-singlefile",
                             str(source), str(work / "page")], work, timeout_s=GS_TIMEOUT_S, readable=[source])
            except ConversionFailed as exc:
                raise GraphicsError(f"the PDF part was not drawn: {exc}") from exc
            note = f"page {page} drawn from the embedded PDF by pdftoppm"
        else:
            program = find_ghostscript(settings)
            if program is None:
                return _tiff_preview(path), "the TIFF preview stored in the EPS (Ghostscript is not installed)"
            try:
                run_program([program, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET", "-dEPSCrop", "-sDEVICE=png16m",
                             "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4", f"-r{dpi}", f"-sOutputFile={target}",
                             str(source)], work, timeout_s=GS_TIMEOUT_S, readable=[source])
            except ConversionFailed as exc:
                raise GraphicsError(f"Ghostscript could not draw it: {exc}") from exc
            note = "drawn by Ghostscript (SAFER mode, sandboxed)"
        if not target.is_file():
            raise GraphicsError("no picture was produced")
        with Image.open(target) as image:
            check_pixels(*image.size, what="the drawn page")
            image.load()
            return image.copy(), note


def _tiff_preview(path: Path):
    import io

    from PIL import Image

    data = Path(path).read_bytes()
    _postscript_part, header = _postscript(data)
    if not header.get("tiff"):
        raise GraphicsError("drawing PostScript needs Ghostscript (not installed) and the EPS has no TIFF preview")
    start, length = header["tiff"]
    image = Image.open(io.BytesIO(data[start:start + length]))
    check_pixels(*image.size, what="the TIFF preview")
    image.load()
    return image


def pdf_bytes(path: Path) -> bytes:
    """The PDF of a PDF-based .ai (the file itself: an .ai saved with PDF compatibility IS a PDF)."""
    data = Path(path).read_bytes()
    if not data.startswith(b"%PDF-"):
        start = data.find(b"%PDF-", 0, 1024)
        if start < 0:
            raise GraphicsError("this file has no PDF part")
        data = data[start:]
    return data
