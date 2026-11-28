"""
The "health" domain agent: reading one's OWN medical data (engine/formats/health, the tools in
engine/domains/everyday/health/tools.py). It is not a doctor: it reads, tabulates, converts, charts and prepares; it never
diagnoses.

Lab reports from PDF (text layer, OCR when installed), CSV, FHIR and HL7 to a table with the flag computed from the
report's own reference range; unit conversions by code (mg/dL <-> mmol/L per analyte, HbA1c % <-> mmol/mol); trends
over the years with charts; home measurements from devices and Apple Health; the user's medicine list, the package
leaflet's sections, a local medicines list and interactions from a local OPEN dataset the user chooses (none is
shipped); vaccinations and screenings by age from the versioned official table (Italy); a visit page; symptoms ONLY
as red-flag triage ("call 112 / 118", "see a doctor today"). Biosignals and medical images through the existing tools
(read_health_file, medical_image, anonymize_dicom), which stay keyword-only in the main loop too.

Health data never go to an online model: no web tool in its runs, and its tools refuse a chat model that runs on
another computer; the record is encrypted at rest. Owner only. The red-flag check and the unit conversion stay in the
main loop as keyword-only tools (an emergency answer never waits for a delegation). Training and nutrition belong to
fitness, mental health to psychology, watch data to garmin.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, Dependency
from engine.formats.health.triage import FLAGS
from engine.domains.everyday.health.tools import (DEFAULT_AIFA, DEFAULT_DDINTER, DEFAULT_INTERACTIONS,
                                                  DEFAULT_MEDICINES, HealthCalendarTool, HealthImportTool,
                                                  HealthLabsTool, HealthMedicinesTool, HealthRedFlagsTool,
                                                  HealthTrendsTool, HealthUnitsTool, HealthVisitTool)

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"

AGENT = load_agent(
    Path(__file__).with_name("health.md"),
    # computed: the red-flag patterns shared with the triage of engine/formats/health, then the lab units (recorded
    # in health.md for the manifest: agent_files.refresh_computed after a change)
    main_keywords="|".join(f"(?:{flag.pattern})" for flag in FLAGS) +
                  r"|\bmg/dl\b|\bmmol/l\b|\bmmol/mol\b|[uµ]mol/l\b|\bmeq/l\b",
    agent_tools=(HealthLabsTool, HealthImportTool, HealthTrendsTool, HealthUnitsTool, HealthMedicinesTool,
                 HealthCalendarTool, HealthRedFlagsTool, HealthVisitTool),
    dependencies=(
        Dependency("cryptography", "cryptography (AES-GCM)", ENGINE, "cryptography",
                   "encrypts the health record at rest", "Apache-2.0 / BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="cryptography")}, url="https://cryptography.io", optional=False),
        Dependency("pillow", "Pillow", ENGINE, "PIL", "trend charts (PNG)", "MIT-CMU (HPND)",
                   {"any": ENGINE_PIP.format(name="pillow")}, url="https://python-pillow.org"),
        Dependency("pypdf", "pypdf", ENGINE, "pypdf", "text of PDF reports when poppler is missing", "BSD-3-Clause",
                   {"any": ENGINE_PIP.format(name="pypdf")}, url="https://pypdf.readthedocs.io"),
        Dependency("poppler", "poppler (pdftotext, pdftoppm)", PROGRAM, "pdftotext",
                   "keeps the columns of lab tables; renders scanned pages for OCR", "GPL-2.0+",
                   {"linux": "sudo apt install poppler-utils", "windows": "winget install oschwartz10612.Poppler",
                    "macos": "brew install poppler"}, url="https://poppler.freedesktop.org"),
        Dependency("tesseract", "Tesseract OCR", PROGRAM, "tesseract", "reads scanned reports and photos (offline)",
                   "Apache-2.0",
                   {"linux": "sudo apt install tesseract-ocr tesseract-ocr-ita",
                    "windows": "winget install UB-Mannheim.TesseractOCR",
                    "macos": "brew install tesseract tesseract-lang"}, url="https://github.com/tesseract-ocr/tesseract"),
        Dependency("medicines_list", "list of authorised medicines (CSV)", PATH, DEFAULT_MEDICINES,
                   "brand / active ingredient / ATC lookup offline (e.g. the AIFA open-data list; the user chooses)",
                   "the dataset's own licence",
                   {"any": f"download the CSV the user chose and save it as {DEFAULT_MEDICINES} "
                           "(or set health.medicines_file)"}, url="https://www.aifa.gov.it"),
        Dependency("interactions_data", "drug-interaction dataset (CSV)", PATH, DEFAULT_INTERACTIONS,
                   "interactions between active ingredients, offline (an OPEN dataset the user chooses)",
                   "the dataset's own licence",
                   {"any": f"save the chosen open dataset as {DEFAULT_INTERACTIONS} with columns drug_a, drug_b, "
                           "severity, description, source (or set health.interactions_file)"}),
        Dependency("aifa_atc", "AIFA ATC names and ingredients per pack (CSV)", PATH, f"{DEFAULT_AIFA}/atc.csv",
                   "ATC description of a medicine, ingredient -> ATC code, the pack's strengths (with "
                   "PA_confezioni.csv)", "CC BY 4.0 (Fonte: AIFA)",
                   {"any": "download https://drive.aifa.gov.it/farmaci/atc.csv and .../PA_confezioni.csv into "
                           f"{DEFAULT_AIFA} (or set health.aifa_dir)"}, url="https://www.aifa.gov.it/open-data"),
        Dependency("ddinter", "DDInter 2.0 interaction pairs (CSV per ATC group)", PATH,
                   f"{DEFAULT_DDINTER}/ddinter_downloads_code_A.csv",
                   "breadth of the interaction check after the ONC core (severity Major / Moderate / Minor)",
                   "CC BY-NC-SA 4.0 (personal non-commercial use, never redistributed)",
                   {"any": "download https://ddinter2.scbdd.com/static/media/download/ddinter_downloads_code_<X>.csv "
                           f"for the ATC groups wanted into {DEFAULT_DDINTER} (or set health.ddinter_dir)"},
                   url="https://ddinter2.scbdd.com/download/"),
    ),
)
