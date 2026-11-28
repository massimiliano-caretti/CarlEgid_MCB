"""
Generated fixtures of the private-document QA benchmark (scripts/bench/run_rag_bench.py).

The static documents live next to this file (documents/: Markdown, text, CSV, HTML, in English and Italian); the
formats that need a library to be written (PDF, scanned PDF, Word, PowerPoint, Excel, email) are generated here,
into a copy of that folder, every time the benchmark runs: no binary file is committed and their content stays
versioned as code. generate() returns the manifest of what it wrote and what the indexer is expected to do with
each file:
  indexed      text extracted and chunked
  needs_ocr    a scanned PDF: no text layer, read only when an OCR engine is installed (ocr != "off")
  unsupported  a format without an extractor on this machine (none of the generated ones since item D2)
The PDFs are ASCII only (the standard PDF fonts have no accented glyphs); the other files carry Italian text too.

    python bench/rag_qa/fixtures.py <folder>      # writes the generated files into <folder>
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

STATUS_INDEXED, STATUS_NEEDS_OCR, STATUS_UNSUPPORTED = "indexed", "needs_ocr", "unsupported"
FIXED_DATE = datetime(2025, 9, 30, 9, 0, 0)          # document properties: the same bytes at every run


@dataclass(frozen=True)
class Fixture:
    path: str            # relative to the documents folder, with "/"
    format: str
    expected: str        # what the indexer should do with it (STATUS_*)


# --------------------------------------------------------------------------- #
# Text PDF: a minimal writer (Helvetica, one text line per row), readable by pypdf
# --------------------------------------------------------------------------- #

def _pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf_bytes(pages: list[list[str]], title: str) -> bytes:
    """A PDF with the given text lines on each page (ASCII only), without any library."""
    objects: list[bytes] = []

    def add(body: str) -> int:
        objects.append(body.encode("latin-1"))
        return len(objects)

    font = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_id = len(objects) + 2 * len(pages) + 1          # after the (content, page) pair of every page
    page_ids = []
    for lines in pages:
        stream = "BT /F1 11 Tf 14 TL 56 780 Td " + " ".join(f"({_pdf_text(line)}) Tj T*" for line in lines) + " ET"
        content = add(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        page_ids.append(add(f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 595 842] "
                            f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {content} 0 R >>"))
    kids = " ".join(f"{number} 0 R" for number in page_ids)
    assert add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>") == pages_id
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    info = add(f"<< /Title ({_pdf_text(title)}) /CreationDate (D:20250930090000) >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("latin-1") + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1")
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("latin-1")
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode("latin-1")
    return bytes(out)


NORDIC_2024 = [
    "SUPPLY CONTRACT - NORDIC PAPER AB - VERSION 2024",
    "Valid from 1 January 2024 to 31 December 2024.",
    "Product: office printing paper, A4, 80 g.",
    "Price per ream: 4.20 EUR (minimum order 200 reams).",
    "Delivery within 10 working days from the order.",
    "Penalty for late delivery: 2% of the order value per week of delay.",
    "Payment: 30 days from the invoice date.",
]
NORDIC_2025 = [
    "SUPPLY CONTRACT - NORDIC PAPER AB - VERSION 2025",
    "Valid from 1 January 2025 to 31 December 2025.",
    "Product: office printing paper, A4, 80 g.",
    "Price per ream: 4.55 EUR (minimum order 150 reams).",
    "Delivery within 7 working days from the order.",
    "Penalty for late delivery: 3% of the order value per week of delay.",
    "Payment: 30 days from the invoice date.",
]
BOILER_CERTIFICATE = [
    "CERTIFICATE OF CONFORMITY - HEATING SYSTEM",
    "Boiler ThermoPlus 24, flat in Via Garibaldi 14, Turin",
    "Installed on 12 March 2019, gas supply checked",
    "Technician: Elena Moretti, licence TO-4471",
    "Next inspection due in 2027",
]


def scanned_pdf_bytes(lines: list[str]) -> bytes:
    """A one-page PDF made of an image of the text (no text layer): what a scanner produces."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1000, 60 + 26 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    for index, line in enumerate(lines):
        draw.text((40, 30 + 26 * index), line, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PDF", resolution=100.0)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Office documents and the email
# --------------------------------------------------------------------------- #

REGIONS = (("Europe", "1,240", "+8%"), ("Americas", "860", "+3%"), ("Asia", "410", "-5%"))
ELECTRICITY = (("January", 210, 72.40), ("February", 198, 69.10), ("March", 171, 58.00), ("April", 150, 51.20),
               ("May", 139, 47.90), ("June", 160, 55.30), ("July", 251, 88.60), ("August", 262, 91.20),
               ("September", 182, 63.00))
GAS = (("January", 48, 61.80), ("February", 44, 57.10), ("March", 31, 42.30), ("April", 12, 19.90),
       ("May", 6, 12.40), ("June", 5, 11.10))


def write_quarterly_report(path: Path) -> None:
    """Word report with headings, paragraphs and a revenue table (the loader appends tables to the last section)."""
    import docx

    document = docx.Document()
    document.core_properties.title = "Quarterly report Q1 2025"
    document.core_properties.created = document.core_properties.modified = FIXED_DATE
    document.add_heading("Quarterly report Q1 2025", level=1)
    document.add_paragraph("Summary of the first quarter of 2025 for the Orion business unit, prepared by the finance office.")
    document.add_heading("Revenue by region", level=2)
    document.add_paragraph("Revenue is in thousands of euros (kEUR); the change is against the first quarter of 2024.")
    table = document.add_table(rows=1, cols=3)
    for cell, text in zip(table.rows[0].cells, ("Region", "Revenue (kEUR)", "Change")):
        cell.text = text
    for region, revenue, change in REGIONS:
        for cell, text in zip(table.add_row().cells, (region, revenue, change)):
            cell.text = text
    document.add_heading("Headcount", level=2)
    document.add_paragraph("At the end of March 2025 the unit had 212 employees, 9 more than in December 2024.")
    document.save(str(path))


def write_kickoff_deck(path: Path) -> None:
    """PowerPoint deck with bullet slides; the last slide carries speaker notes (extracted since item D3)."""
    from pptx import Presentation

    deck = Presentation()
    deck.core_properties.title = "Project Orion kickoff"
    deck.core_properties.created = deck.core_properties.modified = FIXED_DATE

    def slide(title: str, bullets: list[str], notes: str = "") -> None:
        page = deck.slides.add_slide(deck.slide_layouts[1])
        page.shapes.title.text = title
        body = page.placeholders[1].text_frame
        body.text = bullets[0]
        for bullet in bullets[1:]:
            body.add_paragraph().text = bullet
        if notes:
            page.notes_slide.notes_text_frame.text = notes

    slide("Project Orion kickoff", ["Customer portal programme, kickoff of 3 September 2025",
                                   "Sponsor: Giulia Martini (finance manager)"])
    slide("Goals", ["Launch the customer portal", "Migrate the old customer database: about 41,000 records",
                    "External testing budget: 18,000 euros"])
    slide("Team", ["Luca Esposito: backend", "Sara Greco: mobile app", "Payment provider: security audit before the launch"])
    slide("Timeline", ["Dry run of the migration: week of 20 October 2025", "Launch: 2 December 2025"],
          notes="Fallback launch date if the security audit slips: 16 December 2025. Tell the team only if needed.")
    deck.save(str(path))


def write_utility_bills(path: Path) -> None:
    """Excel workbook with two sheets of monthly bills (amounts as numbers: the loader prints 91.2, not 91.20)."""
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.properties.title = "Utility bills 2025"
    workbook.properties.created = workbook.properties.modified = FIXED_DATE
    electricity = workbook.active
    electricity.title = "Electricity"
    electricity.append(["Month", "kWh", "Amount EUR"])
    for row in ELECTRICITY:
        electricity.append(list(row))
    gas = workbook.create_sheet("Gas")
    gas.append(["Month", "Smc", "Amount EUR"])
    for row in GAS:
        gas.append(list(row))
    workbook.save(str(path))


def write_offer_email(path: Path) -> None:
    """RFC 822 message in Italian (read by the email extractor: item D2)."""
    message = EmailMessage()
    message["From"] = "Rossi Impianti <info@rossi-impianti.example>"
    message["To"] = "ufficio.acquisti@orion.example"
    message["Date"] = "Mon, 15 Sep 2025 10:12:00 +0200"
    message["Subject"] = "Offerta manutenzione caldaie uffici"
    message.set_content(
        "Buongiorno,\n"
        "confermiamo l'offerta per la manutenzione annuale delle 6 caldaie degli uffici di via Roma: 1.850 euro + IVA, "
        "intervento previsto entro il 30 novembre 2025.\n"
        "Referente: Carlo Rossi, tel. 011 456 7890.\n"
        "Cordiali saluti,\nRossi Impianti\n")
    path.write_bytes(bytes(message))


GENERATED = (
    Fixture("work/contract_nordic_2024.pdf", "pdf", STATUS_INDEXED),
    Fixture("work/contract_nordic_2025.pdf", "pdf", STATUS_INDEXED),
    Fixture("home/boiler_certificate_scan.pdf", "scanned pdf", STATUS_NEEDS_OCR),
    Fixture("work/quarterly_report_q1_2025.docx", "docx", STATUS_INDEXED),
    Fixture("work/kickoff_deck.pptx", "pptx", STATUS_INDEXED),
    Fixture("home/utility_bills_2025.xlsx", "xlsx", STATUS_INDEXED),
    Fixture("work/mail_offer_rossi.eml", "eml", STATUS_INDEXED),
)
WRITERS = {
    "work/contract_nordic_2024.pdf": lambda path: path.write_bytes(pdf_bytes([NORDIC_2024], "Supply contract Nordic Paper 2024")),
    "work/contract_nordic_2025.pdf": lambda path: path.write_bytes(pdf_bytes([NORDIC_2025], "Supply contract Nordic Paper 2025")),
    "home/boiler_certificate_scan.pdf": lambda path: path.write_bytes(scanned_pdf_bytes(BOILER_CERTIFICATE)),
    "work/quarterly_report_q1_2025.docx": write_quarterly_report,
    "work/kickoff_deck.pptx": write_kickoff_deck,
    "home/utility_bills_2025.xlsx": write_utility_bills,
    "work/mail_offer_rossi.eml": write_offer_email,
}


def generate(documents: Path) -> list[Fixture]:
    """Writes the generated fixtures into the documents folder (its subfolders are the collections); the manifest."""
    for fixture in GENERATED:
        path = documents / fixture.path
        path.parent.mkdir(parents=True, exist_ok=True)
        WRITERS[fixture.path](path)
    return list(GENERATED)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    for item in generate(target):
        print(f"{item.path}  ({item.format}: {item.expected})")
