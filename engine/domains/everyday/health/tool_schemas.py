"""
The model-facing definitions of the health tools (engine/domains/everyday/health/tools.py): descriptions, input
schemas, operation catalogues (engine/tools/framework/operations.py; FLAT tools: each action's arguments are
first-level properties, its spec names the ones that action needs) and annotations. Every statement here is checked
against tools.py and engine/formats/health (labs, documents, devices, records, trends, units, medicines, schedules,
triage, visit). The descriptions state what the code computes; none of it is medical advice.
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

DATE = {"type": "string", "format": "date"}
NUMBER_OR_TEXT = {"anyOf": [{"type": "number"}, {"type": "string"}]}
OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
LOCAL_ONLY = ("Refused when the chat model runs off this computer (an online model or a remote model server): "
              "health data stay here.")


def _object(properties: dict, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties)}
    if required:
        schema["required"] = list(required)
    return schema


def _pick(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = ()) -> dict:
    """An operation's argument schema: the named first-level properties."""
    return _object({name: properties[name] for name in names}, required)


# --------------------------------------------------------------------------- health_labs
LAB_ROW = _object({
    "name": {"type": "string", "description": "The analyte as written on the report, e.g. 'Glicemia'"},
    "value": {**NUMBER_OR_TEXT, "description": "The numeric result (decimal comma accepted)"},
    "unit": {"type": "string", "description": "Its unit, e.g. 'mg/dL'"},
    "low": {**NUMBER_OR_TEXT, "description": "Lower bound of the report's reference range"},
    "high": {**NUMBER_OR_TEXT, "description": "Upper bound of the report's reference range"},
    "range_text": {"type": "string", "description": "The range as written, when low / high do not express it"},
    "date": {"type": "string", "description": "Sample date YYYY-MM-DD or DD/MM/YYYY (else the call's date)"},
})
LAB_ROW["description"] = "One result checked by the user"
LABS_PROPERTIES = {
    "action": {"type": "string", "enum": ["read", "save", "list"],
               "description": "What to do (each action's arguments: find_tools 'health_labs <action>')"},
    "path": {"type": "string", "description": "read / save: the report: PDF, scanned PDF or image, .txt, CSV / TSV, "
                                              "FHIR JSON / XML or HL7 v2 file"},
    "date": {"type": "string", "description": "save: sample date (YYYY-MM-DD or DD/MM/YYYY) for results that have "
                                              "none on the report"},
    "results": {"type": "array", "items": LAB_ROW,
                "description": "save: the rows as corrected by the user, instead of a file"},
    "target": {"type": "string", "description": "list: only this analyte (key, alias or the name on the report)"},
    "ocr": {"type": "boolean", "default": True,
            "description": "read / save: OCR a PDF without a text layer or an image (false = do not)"},
}
LABS_OPERATIONS = {
    "read": OperationSpec("A report's results as a table (analyte, value, unit, range, flag); nothing stored",
                          _pick(LABS_PROPERTIES, ("path", "ocr"), ("path",))),
    "save": OperationSpec("Store a report's results (path) or the user's corrected rows (results) in the encrypted "
                          "record; results already stored are skipped",
                          _pick(LABS_PROPERTIES, ("path", "results", "date", "ocr"))),
    "list": OperationSpec("The stored results, oldest first", _pick(LABS_PROPERTIES, ("target",))),
}
LABS_DESCRIPTION = (
    "Lab results of the user: read a report into a table (analyte, value, unit, reference range, flag), save results "
    "into the user's encrypted health record on this computer (results already stored are skipped), list what is "
    "stored. The flag is computed by code from the report's own range (H above, L below, ? when the report gives no "
    "range): no range is ever invented and values are not interpreted. PDF text comes from pdftotext (poppler) or "
    "pypdf; scans and images are read with tesseract OCR; poppler and tesseract are used when installed "
    "(availability: see doctor / capability discovery); OCR values must be checked against the paper. CSV, FHIR and "
    "HL7 v2 files are read structurally. Use health_trends for a series over time, health_import for home devices. "
    + LOCAL_ONLY)
LABS_SCHEMA = _object(LABS_PROPERTIES, ("action",))
LABS_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                   open_world_hint=False)

# --------------------------------------------------------------------------- health_import
IMPORT_DESCRIPTION = (
    "Imports home measurements and results into the user's encrypted health record on this computer: home-device CSV "
    "exports (blood pressure, glucose meter / sensor, scale, SpO2, thermometer; columns recognised by name), Apple "
    "Health export.xml or its .zip (daily values), FHIR files (vital signs and lab results) and HL7 v2 results. "
    "Entries already stored are skipped; dry_run=true only reads and summarises. Lab reports in PDF go through "
    "health_labs. " + LOCAL_ONLY)
IMPORT_SCHEMA = _object({
    "action": {"type": "string", "description": "Optional and not read: the only action is import"},
    "path": {"type": "string", "description": "The file: .csv / .tsv / .txt device export, export.xml or the Apple "
                                              "Health .zip, a FHIR or HL7 v2 file"},
    "start": {**DATE, "description": "Apple Health only: first day to import, YYYY-MM-DD"},
    "end": {**DATE, "description": "Apple Health only: last day to import, YYYY-MM-DD"},
    "dry_run": {"type": "boolean", "default": False, "description": "true = read and summarise, store nothing"},
}, ("path",))
IMPORT_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                     open_world_hint=False)

# --------------------------------------------------------------------------- health_trends
TRENDS_DESCRIPTION = (
    "One lab analyte or home measurement over time from the user's encrypted record, computed by code: count, first, "
    "last, min, max, mean, change (and %), slope per year (3+ values over 30+ days), out-of-range count, the latest "
    "reference range, and a PNG chart with that range as a band, written to the chat's outputs folder. Lab results "
    "in other units are converted (the rules are listed; results that cannot be converted are left out and listed). "
    "Without target it lists what the record holds. Values are not interpreted. " + LOCAL_ONLY)
TRENDS_SCHEMA = _object({
    "target": {"type": "string",
               "description": "A lab analyte (key or the name on the report, e.g. glucose, hba1c, cholesterol_ldl) or "
                              "a home measurement: systolic, diastolic, blood_pressure (both), glucose_home, weight, "
                              "pulse, spo2, temperature"},
    "unit": {"type": "string", "description": "Lab analytes: convert every result to this unit (the latest result's "
                                              "unit when not given)"},
    "since": {**DATE, "description": "Only values from this date, YYYY-MM-DD"},
    "chart": {"type": "boolean", "default": True, "description": "false = no PNG chart"},
})
TRENDS_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=False)

# --------------------------------------------------------------------------- health_units
UNITS_DESCRIPTION = (
    "Converts a lab value between units, computed by CarlEgid's code: same-kind units (mg/dL <-> g/L, 10^3/uL = "
    "10^9/L, IU = U), mass <-> substance (mg/dL <-> mmol/L or umol/L) through the analyte's molar mass from "
    "CarlEgid's analyte list (glucose, cholesterol, triglycerides, creatinine, urea, uric acid, bilirubin, vitamin "
    "D...) or the one given, mEq/L <-> mmol/L through the ion's charge, and HbA1c % <-> mmol/mol (NGSP / IFCC "
    "equation). A conversion that needs a molar mass or charge it does not have is refused. Returns the value and "
    "the rule used. Stores nothing; offline.")
UNITS_SCHEMA = _object({
    "value": {"type": "number", "description": "The value to convert"},
    "from_unit": {"type": "string", "description": "Its unit, e.g. 'mg/dL', 'mmol/L', 'mEq/L', '%', '10^3/uL'"},
    "to_unit": {"type": "string", "description": "The unit wanted"},
    "analyte": {"type": "string", "description": "The analyte (e.g. glucose): needed between mass and substance or "
                                                 "equivalent units"},
    "molar_mass": {"type": "number", "minimum": 0,
                   "description": "Molar mass in g/mol, for an analyte not in CarlEgid's list (0 or omitted: the "
                                  "analyte's)"},
}, ("value", "from_unit", "to_unit"))

# --------------------------------------------------------------------------- health_medicines
MEDICINES_PROPERTIES = {
    "action": {"type": "string", "enum": ["add", "list", "stop", "leaflet", "lookup", "interactions"],
               "description": "What to do (each action's arguments: find_tools 'health_medicines <action>')"},
    "name": {"type": "string", "description": "add: the brand name; stop: the medicine's name or id"},
    "active_ingredient": {"type": "string", "description": "add: the active ingredient"},
    "dose": {"type": "string", "description": "add: the dose as the user says it, e.g. '5 mg'"},
    "schedule": {"type": "string", "description": "add: when it is taken, e.g. 'once a day, morning'"},
    "start": {"type": "string", "description": "add: start date as the user gives it (stored as written)"},
    "stop": {"type": "string", "description": "stop: the stop date YYYY-MM-DD (today when not given)"},
    "notes": {"type": "string", "description": "add: free notes"},
    "path": {"type": "string", "description": "leaflet: the package leaflet (PDF, scan or text)"},
    "section": {"type": "string", "enum": ["what_it_is", "before_use", "how_to_use", "side_effects", "storage",
                                           "contents"],
                "description": "leaflet: the one section to return whole (without it: an outline of the sections)"},
    "query": {"type": "string", "description": "lookup: a brand name or an active ingredient"},
    "ingredients": {"type": "array", "items": {"type": "string"},
                    "description": "interactions: active ingredients to check (without it: those of the user's "
                                   "current list); at least two"},
}
MEDICINES_OPERATIONS = {
    "add": OperationSpec("Add a medicine to the user's list (name or active_ingredient needed)",
                         _pick(MEDICINES_PROPERTIES, ("name", "active_ingredient", "dose", "schedule", "start",
                                                      "notes"))),
    "list": OperationSpec("The current and the stopped medicines", _object({})),
    "stop": OperationSpec("Mark a current medicine as stopped (kept in the history)",
                          _pick(MEDICINES_PROPERTIES, ("name", "stop"), ("name",))),
    "leaflet": OperationSpec("A package leaflet split into its standard sections",
                             _pick(MEDICINES_PROPERTIES, ("path", "section"), ("path",))),
    "lookup": OperationSpec("Search the local medicines list (health.medicines_file), with ATC and strengths",
                            _pick(MEDICINES_PROPERTIES, ("query",))),
    "interactions": OperationSpec("Pairs in the local datasets (ONC, then DDInter), each with its source",
                                  _pick(MEDICINES_PROPERTIES, ("ingredients",))),
}
MEDICINES_DESCRIPTION = (
    "The user's medicines: add / list / stop on the list kept in the encrypted health record (a stopped medicine "
    "stays with its stop date; nothing is deleted), leaflet (a package leaflet's text split into its six standard "
    "sections, OCR for scans), lookup (search a medicines CSV the user downloaded, e.g. AIFA open data, set in "
    "health.medicines_file) and interactions (only the pairs in the local datasets the user chose, ONC then DDInter; "
    "brands become active ingredients, coverage gaps are listed; CarlEgid ships none, and a pair not found is not a "
    "sign of safety). Without the files it says so instead of answering from memory. " + LOCAL_ONLY)
MEDICINES_SCHEMA = _object(MEDICINES_PROPERTIES, ("action",))
MEDICINES_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                        open_world_hint=False)

# --------------------------------------------------------------------------- health_calendar
CALENDAR_DESCRIPTION = (
    "Vaccinations and organised cancer screenings offered to the general population at an age, now and within the "
    "next years, from the versioned tables built into CarlEgid (Italy: PNPV 2023-2025 and the national screening "
    "programmes), with the source of the table. Offers for risk groups are not covered: the result says the doctor "
    "decides those. A country without a table is refused, not guessed. Stores nothing; offline.")
CALENDAR_SCHEMA = _object({
    "birth_date": {**DATE, "description": "Birth date YYYY-MM-DD (or give age_years)"},
    "age_years": {"type": "number", "minimum": 0, "description": "Age in years, when birth_date is not given"},
    "sex": {"type": "string", "description": "F or M (female / male, donna / uomo read too) for the sex-specific "
                                             "offers; empty or anything else = both are listed"},
    "pregnant": {"type": "boolean", "default": False, "description": "Also list the offers in pregnancy"},
    "country": {"type": "string", "description": "ISO country code (only countries with a table: IT); without it "
                                                 "the setting health.schedule_country"},
    "horizon_years": {"type": "integer", "minimum": 0, "default": 5,
                      "description": "Years ahead for the upcoming offers (0 = 5)"},
})

# --------------------------------------------------------------------------- health_red_flags
READING = {"anyOf": [{"type": "number"}, {"type": "string"}]}
RED_FLAGS_DESCRIPTION = (
    "Red-flag check by fixed rules in CarlEgid's code: symptoms in the user's words (Italian / English patterns) and "
    "home readings (fixed adult thresholds) give one of three fixed advice texts: emergency (call 112 now), see a "
    "doctor today, or no red flag recognised (stated as not a reassurance). It never names a disease; put its advice "
    "first in the answer. Call it whenever symptoms are described. Pattern matching can miss a case. Stores nothing; "
    "offline.")
RED_FLAGS_SCHEMA = _object({
    "text": {"type": "string", "description": "The symptoms as the user wrote them"},
    "readings": _object({
        "systolic": {**READING, "description": "Systolic blood pressure, mmHg"},
        "diastolic": {**READING, "description": "Diastolic blood pressure, mmHg"},
        "glucose": {**READING, "description": "Blood glucose, mg/dL"},
        "glucose_mmol": {**READING, "description": "Blood glucose, mmol/L (when not in mg/dL)"},
        "spo2": {**READING, "description": "Oxygen saturation at rest, %"},
        "temperature": {**READING, "description": "Body temperature, °C"},
        "pulse": {**READING, "description": "Resting pulse, beats per minute"},
    }),
})
RED_FLAGS_SCHEMA["properties"]["readings"]["description"] = "Home readings (other keys are ignored)"

# --------------------------------------------------------------------------- health_visit
VISIT_DESCRIPTION = (
    "Prepares a doctor's visit from the user's encrypted record: current medicines, results outside the report's "
    "range in the period (latest per analyte), analytes with two or more results and their change, home "
    "measurements of the last 30 days (mean, min, max), the standard questions plus the user's own. Writes a new "
    "Markdown page in the chat's outputs folder and returns the summary. Lists values, no interpretation. "
    + LOCAL_ONLY)
VISIT_SCHEMA = _object({
    "reason": {"type": "string", "description": "Why the user goes to the doctor, in their words"},
    "questions": {"type": "array", "items": {"type": "string"}, "description": "The user's own questions"},
    "months": {"type": "integer", "minimum": 0, "default": 12, "description": "Results of the last N months (0 = 12)"},
    "title": {"type": "string", "default": "Visit", "description": "The page's title"},
})
VISIT_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                    open_world_hint=False)
