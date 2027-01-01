"""
Ticket barcodes decoded locally, and the IATA boarding-pass string parsed.

Decoders (the best free one installed is used, and named in the result):
  zxing-cpp   (Python package zxingcpp in CarlEgid's environment, Apache-2.0, Windows / Linux / macOS): QR, Aztec,
              PDF417, Data Matrix, Code 128... every format of tickets and boarding passes;
  zbarimg     (ZBar, LGPL-2.1, fallback): QR codes and 1-D codes only (no Aztec, no PDF417: said in the result).
PDF tickets: the pictures embedded in the pages (pypdf + Pillow) are decoded; when none holds a code and pdftoppm
(Poppler) is installed, the pages are rasterised at 200 dpi in a temporary folder and decoded (vector barcodes).
Programs run through engine/core/processes.run (cancellable).

parse_bcbp(text): the IATA Bar Coded Boarding Pass (Resolution 792) mandatory fields of every leg: passenger name,
booking reference (PNR), from / to airports, carrier, flight number, flight date (day of the year, resolved to the
date nearest to a reference day), cabin, seat, check-in sequence, passenger status.
"""

from __future__ import annotations

import importlib.util
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from engine.core.platform import processes
from engine.core.platform.program_paths import which

MAX_PDF_PAGES = 20
MAX_IMAGES = 60
RASTER_DPI = 200
ZBAR_FORMATS = "QR code and 1-D codes (EAN, Code 128...): zbarimg cannot read Aztec or PDF417"


@dataclass
class Code:
    text: str
    format: str
    source: str = ""                     # "page 2 image 1", "page 1 (rendered)", the picture's name


def has_zxing() -> bool:
    return importlib.util.find_spec("zxingcpp") is not None


def decoder() -> str:
    """zxing-cpp | zbarimg | "" (none installed)."""
    if has_zxing():
        return "zxing-cpp"
    return "zbarimg" if which("zbarimg") else ""


def _zxing(image) -> list[tuple[str, str]]:
    import zxingcpp

    found = []
    for result in zxingcpp.read_barcodes(image):
        name = getattr(result.format, "name", str(result.format)).replace("BarcodeFormat.", "")
        found.append((str(result.text), name))
    return found


def _zbar(path: Path) -> list[tuple[str, str]]:
    program = which("zbarimg")
    if not program:
        return []
    completed = processes.run([program, "-q", str(path)], capture_output=True, text=True, timeout=60)
    found = []
    for line in (completed.stdout or "").splitlines():
        kind, _, text = line.partition(":")
        if text:
            found.append((text, kind))
    return found


def decode_image(path: Path) -> tuple[list[Code], str]:
    """The codes in a picture and the decoder used ("" = none installed)."""
    tool = decoder()
    if tool == "zxing-cpp":
        from PIL import Image

        with Image.open(path) as image:
            return [Code(text, kind, path.name) for text, kind in _zxing(image.convert("RGB"))], tool
    if tool == "zbarimg":
        return [Code(text, kind, path.name) for text, kind in _zbar(path)], tool
    return [], ""


def decode_pdf(path: Path) -> tuple[list[Code], str, list[str]]:
    """The codes of a PDF ticket, the decoder, and notes (pages rasterised, limits)."""
    tool = decoder()
    notes: list[str] = []
    if not tool:
        return [], "", notes
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    codes: list[Code] = []
    seen = 0
    with tempfile.TemporaryDirectory(prefix="carlegid_ticket_") as folder:
        for number, page in enumerate(reader.pages[:MAX_PDF_PAGES], 1):
            try:
                images = list(page.images)
            except Exception:                                # a damaged or unsupported image stream
                images = []
            for index, picture in enumerate(images, 1):
                seen += 1
                if seen > MAX_IMAGES:
                    break
                source = f"page {number} image {index}"
                try:
                    if tool == "zxing-cpp":
                        found = _zxing(picture.image.convert("RGB"))
                    else:
                        target = Path(folder) / f"p{number}_{index}.png"
                        picture.image.save(target)
                        found = _zbar(target)
                except Exception:
                    continue
                codes += [Code(text, kind, source) for text, kind in found]
        if not codes:
            codes += _rendered(path, folder, tool, notes, len(reader.pages))
    if len(reader.pages) > MAX_PDF_PAGES:
        notes.append(f"only the first {MAX_PDF_PAGES} pages were read")
    return _unique(codes), tool, notes


def _rendered(path: Path, folder: str, tool: str, notes: list[str], pages: int) -> list[Code]:
    """Pages rasterised with pdftoppm (Poppler) when the codes are drawn as vectors."""
    program = which("pdftoppm")
    if not program:
        notes.append("no code in the pictures of the PDF; pdftoppm (Poppler) is not installed, so the pages could "
                     "not be rendered to look for codes drawn as vectors")
        return []
    last = min(pages, MAX_PDF_PAGES)
    processes.run([program, "-r", str(RASTER_DPI), "-png", "-f", "1", "-l", str(last), str(path),
                   str(Path(folder) / "page")], capture_output=True, timeout=180)
    codes = []
    for picture in sorted(Path(folder).glob("page*.png")):
        found, _ = decode_image(picture) if tool else ([], "")
        number = picture.stem.split("-")[-1].lstrip("0") or "1"
        codes += [Code(code.text, code.format, f"page {number} (rendered)") for code in found]
    notes.append("pages rendered with pdftoppm to find the codes")
    return codes


def _unique(codes: list[Code]) -> list[Code]:
    seen, result = set(), []
    for code in codes:
        if (code.text, code.format) not in seen:
            seen.add((code.text, code.format))
            result.append(code)
    return result


# --------------------------------------------------------------------------- #
# IATA BCBP (boarding passes)
# --------------------------------------------------------------------------- #

CABINS = {"F": "first", "A": "first", "J": "business", "C": "business", "D": "business", "I": "business",
          "W": "premium economy", "P": "premium economy", "Y": "economy", "M": "economy"}


def looks_like_bcbp(text: str) -> bool:
    return len(text) >= 60 and text[0] == "M" and text[1].isdigit() and text[22] in "E "


def _flight_date(day_of_year: int, reference: date) -> date:
    """The date with that day of the year nearest to the reference day (the year is not in the code)."""
    candidates = []
    for year in (reference.year - 1, reference.year, reference.year + 1):
        start = date(year, 1, 1)
        last = (date(year + 1, 1, 1) - start).days
        if 1 <= day_of_year <= last:
            candidates.append(start + timedelta(days=day_of_year - 1))
    return min(candidates, key=lambda d: abs((d - reference).days))


def parse_bcbp(text: str, reference: date | None = None) -> dict:
    """The mandatory fields of an IATA boarding-pass string (ValueError when it is not one)."""
    if not looks_like_bcbp(text):
        raise ValueError("not an IATA boarding-pass code (it starts with M and a number of legs, 60+ characters)")
    reference = reference or date.today()
    legs_count = int(text[1])
    name = text[2:22].strip()
    surname, _, given = name.partition("/")
    result = {"passenger": {"surname": surname.strip(), "given_name": given.strip(), "raw": name},
              "electronic_ticket": text[22] == "E", "legs": []}
    position = 23
    for _ in range(legs_count):
        leg = text[position:position + 37]
        if len(leg) < 37:
            break
        julian = leg[21:24].strip()
        cabin = leg[24].strip()
        flight_date = _flight_date(int(julian), reference) if julian.isdigit() and int(julian) > 0 else None
        try:
            conditional = int(leg[35:37], 16)
        except ValueError:
            conditional = 0
        result["legs"].append({
            "booking_reference": leg[0:7].strip(), "from": leg[7:10].strip(), "to": leg[10:13].strip(),
            "carrier": leg[13:16].strip(), "flight": leg[16:21].strip().lstrip("0") or leg[16:21].strip(),
            "day_of_year": int(julian) if julian.isdigit() else None,
            "date": flight_date.isoformat() if flight_date else "",
            "cabin_code": cabin, "cabin": CABINS.get(cabin, ""), "seat": leg[25:29].strip().lstrip("0"),
            "sequence": leg[29:34].strip().lstrip("0"), "status": leg[34].strip()})
        position += 37 + conditional
    if not result["legs"]:
        raise ValueError("the boarding-pass code has no complete leg")
    return result


def describe_bcbp(info: dict) -> str:
    person = info["passenger"]
    lines = [f"Boarding pass (IATA BCBP) of {person['given_name']} {person['surname']}".strip()
             + (" — electronic ticket" if info.get("electronic_ticket") else "")]
    for leg in info["legs"]:
        lines.append(f"{leg['carrier']}{leg['flight']} {leg['from']} → {leg['to']} on {leg['date'] or '?'} "
                     f"(day {leg['day_of_year']} of the year; the year is not in the code), booking "
                     f"{leg['booking_reference']}, seat {leg['seat'] or '-'}, cabin {leg['cabin'] or leg['cabin_code']}, "
                     f"check-in sequence {leg['sequence'] or '-'}")
    return "\n".join(lines)
