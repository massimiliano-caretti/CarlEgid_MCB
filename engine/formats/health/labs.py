"""
Laboratory results: from a report to a table (analyte, value, unit, reference range, flag), computed by code.

Sources:
  text / PDF   a lab report's text (engine/formats/health/documents.py extracts it: pdftotext -layout, pypdf, OCR when
               installed); every line "name  value  unit  range" is read, the analyte recognised from ANALYTES (Italian
               and English names, abbreviations) or kept with the name written on the report
  CSV          a table with columns for analyte / value / unit / range (or low / high) / date, any order
  FHIR         Observation resources (valueQuantity, referenceRange, effective[x]) in a resource, a Bundle or NDJSON
  HL7 v2       OBX segments of ORU messages (value, units, reference range, abnormal flag, observation time)

The flag is COMPUTED from the report's own reference range ("H" above, "L" below, "" inside, "?" when the report
gives no range); the flag printed on the report is kept next to it (report_flag) so a disagreement is visible.
Reference ranges are never invented: a row without a range on the report has none. Analytes not in ANALYTES are kept
as written (they still get their flag), so nothing on the report is silently dropped; the lines that look like
results but could not be read are counted.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Analyte:
    key: str                                     # glucose
    name: str                                    # Glucose (English display name)
    aliases: tuple[str, ...]                     # lower-case names on Italian / English reports
    molar_mass: float | None = None              # g/mol, for mass <-> substance conversions
    charge: int | None = None                    # ion charge, for mEq <-> mmol
    loinc: tuple[str, ...] = ()                  # LOINC codes (FHIR / HL7 results)


# Common analytes of Italian and English blood and urine reports. Molar masses: the standard molecular weights used
# for the SI conversion factors (triglycerides as triolein, the conventional 885.7; haemoglobin as the monomer).
ANALYTES: tuple[Analyte, ...] = (
    Analyte("glucose", "Glucose", ("glucosio", "glicemia", "glucose", "glicemia a digiuno", "glucosio a digiuno",
                                   "fasting glucose", "blood glucose", "glu"), 180.156, None, ("2345-7", "2339-0")),
    Analyte("hba1c", "Haemoglobin A1c", ("emoglobina glicata", "emoglobina glicosilata", "hba1c", "hb a1c",
                                         "glycated haemoglobin", "glycated hemoglobin", "hemoglobin a1c",
                                         "haemoglobin a1c", "a1c"), None, None, ("4548-4", "59261-8")),
    Analyte("cholesterol_total", "Total cholesterol", ("colesterolo totale", "colesterolo", "total cholesterol",
                                                       "cholesterol", "chol"), 386.65, None, ("2093-3",)),
    Analyte("cholesterol_hdl", "HDL cholesterol", ("colesterolo hdl", "hdl colesterolo", "hdl cholesterol",
                                                   "hdl-cholesterol", "colesterolo-hdl", "hdl"), 386.65, None,
            ("2085-9",)),
    Analyte("cholesterol_ldl", "LDL cholesterol", ("colesterolo ldl", "ldl colesterolo", "ldl cholesterol",
                                                   "ldl-cholesterol", "colesterolo-ldl", "colesterolo ldl calcolato",
                                                   "ldl calcolato", "ldl"), 386.65, None, ("13457-7", "2089-1")),
    Analyte("triglycerides", "Triglycerides", ("trigliceridi", "triglycerides", "triglyceride", "tg"), 885.7, None,
            ("2571-8",)),
    Analyte("creatinine", "Creatinine", ("creatinina", "creatinina sierica", "creatinine", "crea"), 113.12, None,
            ("2160-0",)),
    Analyte("urea", "Urea", ("urea", "azotemia"), 60.06, None, ("3091-6",)),
    Analyte("bun", "Urea nitrogen (BUN)", ("bun", "urea nitrogen", "blood urea nitrogen"), 28.014, None,
            ("3094-0",)),
    Analyte("uric_acid", "Uric acid", ("acido urico", "uricemia", "uric acid"), 168.11, None, ("3084-1",)),
    Analyte("bilirubin_total", "Total bilirubin", ("bilirubina totale", "bilirubina", "total bilirubin",
                                                   "bilirubin"), 584.66, None, ("1975-2",)),
    Analyte("alt", "ALT", ("alt", "gpt", "alt/gpt", "gpt/alt", "alanina aminotransferasi",
                           "alanine aminotransferase", "transaminasi alt"), None, None, ("1742-6",)),
    Analyte("ast", "AST", ("ast", "got", "ast/got", "got/ast", "aspartato aminotransferasi",
                           "aspartate aminotransferase", "transaminasi ast"), None, None, ("1920-8",)),
    Analyte("ggt", "Gamma-GT", ("gamma gt", "gamma-gt", "ggt", "gamma glutamil transferasi",
                                "gamma-glutamyl transferase"), None, None, ("2324-2",)),
    Analyte("alp", "Alkaline phosphatase", ("fosfatasi alcalina", "alkaline phosphatase", "alp"), None, None,
            ("6768-6",)),
    Analyte("albumin", "Albumin", ("albumina", "albumin"), None, None, ("1751-7",)),
    Analyte("total_protein", "Total protein", ("proteine totali", "protidemia", "total protein"), None, None,
            ("2885-2",)),
    Analyte("sodium", "Sodium", ("sodio", "sodium", "na", "natremia"), 22.990, 1, ("2951-2",)),
    Analyte("potassium", "Potassium", ("potassio", "potassium", "k", "kaliemia"), 39.098, 1, ("2823-3",)),
    Analyte("chloride", "Chloride", ("cloro", "cloruri", "chloride", "cl"), 35.45, 1, ("2075-0",)),
    Analyte("calcium", "Calcium", ("calcio", "calcemia", "calcium", "ca"), 40.078, 2, ("17861-6",)),
    Analyte("magnesium", "Magnesium", ("magnesio", "magnesemia", "magnesium", "mg"), 24.305, 2, ("19123-9",)),
    Analyte("phosphate", "Phosphate (as P)", ("fosforo", "fosfato", "fosfatemia", "phosphate", "phosphorus"), 30.974,
            None, ("2777-1",)),
    Analyte("iron", "Iron", ("ferro", "sideremia", "ferro sierico", "iron", "serum iron"), 55.845, None, ("2498-4",)),
    Analyte("ferritin", "Ferritin", ("ferritina", "ferritin"), None, None, ("2276-4",)),
    Analyte("transferrin", "Transferrin", ("transferrina", "transferrin"), None, None, ("3034-6",)),
    Analyte("haemoglobin", "Haemoglobin", ("emoglobina", "hemoglobin", "haemoglobin", "hb", "hgb"), 16114.5, None,
            ("718-7",)),
    Analyte("haematocrit", "Haematocrit", ("ematocrito", "hematocrit", "haematocrit", "hct", "ht"), None, None,
            ("4544-3",)),
    Analyte("rbc", "Red blood cells", ("globuli rossi", "eritrociti", "emazie", "red blood cells", "rbc"), None,
            None, ("789-8",)),
    Analyte("wbc", "White blood cells", ("globuli bianchi", "leucociti", "white blood cells", "wbc"), None, None,
            ("6690-2",)),
    Analyte("platelets", "Platelets", ("piastrine", "platelets", "platelet count", "plt"), None, None, ("777-3",)),
    Analyte("mcv", "MCV", ("mcv", "volume corpuscolare medio", "mean corpuscular volume"), None, None, ("787-2",)),
    Analyte("neutrophils", "Neutrophils", ("neutrofili", "neutrophils", "neu"), None, None, ("751-8",)),
    Analyte("lymphocytes", "Lymphocytes", ("linfociti", "lymphocytes", "lym"), None, None, ("731-0",)),
    Analyte("tsh", "TSH", ("tsh", "tireotropina", "thyroid stimulating hormone"), None, None, ("3016-3",)),
    Analyte("ft4", "Free T4", ("ft4", "free t4", "tiroxina libera", "free thyroxine"), 776.87, None, ("3024-7",)),
    Analyte("ft3", "Free T3", ("ft3", "free t3", "triiodotironina libera"), 650.98, None, ("3051-0",)),
    Analyte("vitamin_d", "25-OH vitamin D", ("vitamina d", "25-oh vitamina d", "25 oh vitamina d",
                                            "25-idrossivitamina d", "vitamin d", "25-oh vitamin d",
                                            "25-hydroxyvitamin d"), 400.64, None, ("1989-3",)),
    Analyte("vitamin_b12", "Vitamin B12", ("vitamina b12", "cobalamina", "vitamin b12", "cobalamin"), 1355.37, None,
            ("2132-9",)),
    Analyte("folate", "Folate", ("folati", "acido folico", "folato", "folate", "folic acid"), 441.4, None,
            ("2284-8",)),
    Analyte("crp", "C-reactive protein", ("proteina c reattiva", "pcr", "crp", "c-reactive protein",
                                          "c reactive protein"), None, None, ("1988-5",)),
    Analyte("esr", "ESR", ("ves", "velocità di eritrosedimentazione", "esr", "erythrocyte sedimentation rate"),
            None, None, ("4537-7",)),
    Analyte("psa", "PSA", ("psa", "psa totale", "antigene prostatico specifico", "prostate specific antigen"), None,
            None, ("2857-1",)),
    Analyte("inr", "INR", ("inr", "pt inr"), None, None, ("6301-6",)),
    Analyte("egfr", "eGFR", ("egfr", "filtrato glomerulare stimato", "velocità di filtrazione glomerulare",
                             "estimated gfr"), None, None, ("33914-3", "62238-1")),
    Analyte("cortisol", "Cortisol", ("cortisolo", "cortisol"), 362.46, None, ("2143-6",)),
    Analyte("testosterone", "Testosterone", ("testosterone", "testosterone totale", "total testosterone"), 288.42,
            None, ("2986-8",)),
    Analyte("insulin", "Insulin", ("insulina", "insulin"), None, None, ("20448-7",)),
)
BY_KEY = {a.key: a for a in ANALYTES}
_ALIASES = sorted(((alias, a) for a in ANALYTES for alias in a.aliases), key=lambda item: -len(item[0]))
_LOINC = {code: a for a in ANALYTES for code in a.loinc}

NUMBER = r"[<>≤≥]?=?\s?\d+(?:[.,]\d+)?"
UNIT_TOKEN = (r"(?:x?\s?10\s?[\^*]\s?\d{1,2}\s?/\s?[uµμm]?[lL]|/\s?(?:mm3|mm³|[uµμ][lL])|"
              r"(?:[kdcmuµμnpf]|mc)?(?:g|mol|Eq|eq|UI|IU|U|ui|iu)/(?:[dcmuµμ]?[lL]|mm3)|mg%|%|mmol/mol|fL|fl|pg|"
              r"mm/h|mm/1h|mL/min(?:/1[.,]73\s?m2|/1[.,]73m²)?|ml/min(?:/1[.,]73\s?m2)?|sec|s|ratio)")
RANGE = re.compile(
    r"(?P<low>\d+(?:[.,]\d+)?)\s*(?:-|–|÷|to|a)\s*(?P<high>\d+(?:[.,]\d+)?)"
    r"|(?P<lt>(?:<|≤|<=|fino a|up to|inferiore a|less than)\s*)(?P<upper>\d+(?:[.,]\d+)?)"
    r"|(?P<gt>(?:>|≥|>=|superiore a|maggiore di|greater than)\s*)(?P<lower>\d+(?:[.,]\d+)?)", re.IGNORECASE)
LINE = re.compile(
    r"^\s*(?P<name>(?:25[- ]?(?:OH|oh|idrossi)[- ]?)?[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9 ()./,'+\-]{0,60}?)\s*[:.]*\s{1,}"
    r"(?P<flag1>[*!↑↓]\s?)?(?P<value>[<>≤≥]?\s?\d+(?:[.,]\d+)?)\s*(?P<flag2>[HLhl*+!↑↓]{1,2}(?=\s|$))?\s*"
    r"(?P<rest>.*)$")
DATE_LABELS = re.compile(r"(?:data\s+(?:del\s+)?(?:prelievo|accettazione|referto|esame|emissione)|"
                         r"collection\s+date|collected|date\s+of\s+(?:collection|report)|sample\s+date|data)\W{0,5}"
                         r"(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2})", re.IGNORECASE)
ANY_DATE = re.compile(r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}-\d{2}-\d{2})\b")
SKIP_NAMES = re.compile(r"^(?:pag(?:ina)?|page|tel|fax|cap|via|codice|cod|n\.?|nr|data|date|ora|time|età|age|"
                        r"anni|years|sesso|sex|referto|report|campione|sample|richiesta|request)\b", re.IGNORECASE)


@dataclass
class LabResult:
    analyte: str                                 # the key in ANALYTES, or "" when not recognised
    name: str                                    # as written on the report
    value: float
    unit: str = ""
    low: float | None = None
    high: float | None = None
    range_text: str = ""
    flag: str = "?"                              # computed: H / L / "" (inside) / ? (no range on the report)
    report_flag: str = ""                        # as printed on the report
    comparator: str = ""                         # "<" / ">" when the value itself is a bound ("< 0.5")
    date: str = ""                               # ISO date of the sample, when found
    source: str = ""                             # file name / "FHIR" / "HL7"

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "")}


@dataclass
class LabReport:
    results: list[LabResult] = field(default_factory=list)
    date: str = ""
    unread_lines: int = 0                        # lines that looked like results but were not read
    notes: list[str] = field(default_factory=list)


def number(text) -> float | None:
    try:
        return float(str(text).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def analyte_info(name: str) -> Analyte | None:
    """The catalogue entry of a key, a name or an alias (case and spacing ignored)."""
    value = re.sub(r"\s+", " ", str(name or "").strip().lower())
    if value in BY_KEY:
        return BY_KEY[value]
    for alias, analyte in _ALIASES:
        if value == alias:
            return analyte
    return None


def recognise(name: str) -> Analyte | None:
    """The analyte of a name written on a report: an exact alias, else the longest alias at its start."""
    value = re.sub(r"\s+", " ", re.sub(r"[()\[\]:]", " ", str(name or "").lower())).strip()
    exact = analyte_info(value)
    if exact:
        return exact
    for alias, analyte in _ALIASES:
        if len(alias) >= 4 and re.match(rf"{re.escape(alias)}\b", value):
            return analyte
    return None


def by_loinc(code: str) -> Analyte | None:
    return _LOINC.get(str(code or "").strip())


def parse_range(text: str) -> tuple[float | None, float | None, str]:
    """(low, high, the range as written) of a reference range text ("70 - 110", "< 200", "> 40", "fino a 5")."""
    match = RANGE.search(str(text or ""))
    if not match:
        return None, None, ""
    if match.group("low") is not None:
        low, high = number(match.group("low")), number(match.group("high"))
        if low is not None and high is not None and low > high:
            return None, None, ""
        return low, high, match.group(0).strip()
    if match.group("upper") is not None:
        return None, number(match.group("upper")), match.group(0).strip()
    return number(match.group("lower")), None, match.group(0).strip()


def compute_flag(value: float, low: float | None, high: float | None, comparator: str = "") -> str:
    """H above the range, L below it, "" inside, "?" without a range (or a bound value that cannot be placed)."""
    if low is None and high is None:
        return "?"
    if comparator == "<":
        return "L" if low is not None and value <= low else ("" if high is None or value <= high else "?")
    if comparator == ">":
        return "H" if high is not None and value >= high else ("" if low is None or value >= low else "?")
    if high is not None and value > high:
        return "H"
    if low is not None and value < low:
        return "L"
    return ""


def iso_date(text: str) -> str:
    """dd/mm/yyyy, dd.mm.yy, yyyy-mm-dd -> yyyy-mm-dd ("" when not a valid date). Day first, as on Italian reports."""
    text = str(text or "").strip()
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?", text)
    try:
        if match:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        match = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", text)
        if match:
            year = int(match.group(3))
            year += 2000 if year < 100 and year < 70 else (1900 if year < 100 else 0)
            return date(year, int(match.group(2)), int(match.group(1))).isoformat()
    except ValueError:
        return ""
    return ""


def report_date(text: str) -> str:
    """The sample / report date: after a date label, else the first full date of the text."""
    match = DATE_LABELS.search(text or "")
    if match and iso_date(match.group(1)):
        return iso_date(match.group(1))
    for candidate in ANY_DATE.findall(text or ""):
        if iso_date(candidate):
            return iso_date(candidate)
    return ""


def _result_from_line(line: str) -> tuple[LabResult | None, bool]:
    """(result, looked like a result) of one line of a report."""
    match = LINE.match(line)
    if not match:
        return None, False
    name = re.sub(r"\s+", " ", match.group("name")).strip(" .:-")
    if len(name) < 2 or SKIP_NAMES.match(name):
        return None, False
    rest = match.group("rest") or ""
    unit_match = re.match(rf"\s*({UNIT_TOKEN})(?=\s|$|\[|\()", rest)
    analyte = recognise(name)
    if not unit_match and analyte is None:
        return None, False
    raw_value = match.group("value").replace(" ", "")
    comparator = raw_value[0] if raw_value[0] in "<>≤≥" else ""
    comparator = {"≤": "<", "≥": ">"}.get(comparator, comparator)
    value = number(raw_value.lstrip("<>≤≥"))
    if value is None:
        return None, True
    unit = re.sub(r"\s+", "", unit_match.group(1)) if unit_match else ""
    after = rest[unit_match.end():] if unit_match else rest
    low, high, range_text = parse_range(after)
    if not unit_match and not range_text:
        return None, True                                  # a known name with a bare number: a code, a page...
    report_flag = "".join(f for f in (match.group("flag1"), match.group("flag2")) if f).strip().upper()
    trailing = re.search(r"(?:^|\s)([HL]{1,2}|[*!↑↓]|alto|basso|high|low)\s*$", after, re.IGNORECASE)
    if not report_flag and trailing:
        report_flag = trailing.group(1).upper()
    return LabResult(analyte.key if analyte else "", name, value, unit, low, high, range_text,
                     compute_flag(value, low, high, comparator), report_flag, comparator), True


def parse_text(text: str, source: str = "") -> LabReport:
    """The results of a lab report's text (one result per line, as pdftotext -layout writes the tables)."""
    report = LabReport(date=report_date(text))
    for line in (text or "").splitlines():
        if not re.search(r"\d", line) or len(line) > 300:
            continue
        result, looked = _result_from_line(line)
        if result is not None:
            result.date = report.date
            result.source = source
            report.results.append(result)
        elif looked:
            report.unread_lines += 1
    if not report.date and report.results:
        report.notes.append("no sample date found on the report: give it when saving")
    return report


# --------------------------------------------------------------------------- #
# CSV tables
# --------------------------------------------------------------------------- #

CSV_COLUMNS = {
    "name": ("analyte", "analita", "esame", "test", "parametro", "parameter", "name", "nome", "descrizione"),
    "value": ("value", "valore", "risultato", "result", "esito"),
    "unit": ("unit", "units", "unità", "unita", "unità di misura", "um", "u.m."),
    "range": ("range", "reference range", "intervallo di riferimento", "valori di riferimento", "riferimento",
              "reference", "ref"),
    "low": ("low", "min", "minimo", "ref low", "lower"),
    "high": ("high", "max", "massimo", "ref high", "upper"),
    "date": ("date", "data", "data prelievo", "collection date", "giorno"),
    "flag": ("flag", "segnalazione", "anomalia", "abnormal"),
}


def _columns(header: list[str]) -> dict[str, int]:
    found = {}
    lowered = [h.strip().lower() for h in header]
    for key, names in CSV_COLUMNS.items():
        for index, column in enumerate(lowered):
            if column in names and key not in found:
                found[key] = index
    return found


def parse_csv(text: str, source: str = "") -> LabReport:
    """A results table with a header row (columns in any order, comma / semicolon / tab separated)."""
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = list(csv.reader(io.StringIO(text), dialect))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise ValueError(f"unreadable table: {exc}") from None
    if not rows:
        return LabReport()
    columns = _columns(rows[0])
    if "name" not in columns or "value" not in columns:
        raise ValueError("the table needs an analyte column and a value column (analyte / esame, value / valore)")
    report = LabReport()

    def cell(row, key):
        index = columns.get(key)
        return row[index].strip() if index is not None and index < len(row) else ""

    for row in rows[1:]:
        raw = cell(row, "value").replace(" ", "")
        comparator = raw[:1] if raw[:1] in "<>" else ""
        value = number(raw.lstrip("<>"))
        if value is None:
            if any(c.strip() for c in row):
                report.unread_lines += 1
            continue
        if "range" in columns:
            low, high, range_text = parse_range(cell(row, "range"))
        else:
            low, high = number(cell(row, "low")), number(cell(row, "high"))
            range_text = f"{cell(row, 'low')} - {cell(row, 'high')}".strip(" -")
        name = cell(row, "name")
        analyte = recognise(name)
        report.results.append(LabResult(analyte.key if analyte else "", name, value, cell(row, "unit"), low, high,
                                        range_text, compute_flag(value, low, high, comparator),
                                        cell(row, "flag").upper(), comparator, iso_date(cell(row, "date")), source))
    dates = sorted({r.date for r in report.results if r.date})
    report.date = dates[-1] if dates else ""
    return report


# --------------------------------------------------------------------------- #
# FHIR and HL7 v2
# --------------------------------------------------------------------------- #

def _observations(resources: list[dict]):
    for resource in resources:
        if not isinstance(resource, dict):
            continue
        if resource.get("resourceType") == "Bundle":
            for entry in resource.get("entry") or []:
                item = entry.get("resource") if isinstance(entry, dict) else None
                if isinstance(item, dict):
                    yield from _observations([item])
        elif resource.get("resourceType") == "Observation":
            yield resource
            for component in resource.get("component") or []:      # blood pressure: systolic / diastolic
                if isinstance(component, dict):
                    yield {**component, "resourceType": "Observation",
                           "effectiveDateTime": resource.get("effectiveDateTime", "")}


def from_fhir(resources: list[dict], source: str = "FHIR", skip_codes: frozenset[str] = frozenset()) -> LabReport:
    """Observations with a numeric valueQuantity (components included) as lab results; `skip_codes`: LOINC codes left
    out (the vital signs, read as home measurements by engine/formats/health/devices.py)."""
    report = LabReport()
    for observation in _observations(resources):
        quantity = observation.get("valueQuantity")
        if not isinstance(quantity, dict) or number(quantity.get("value")) is None:
            continue
        codings = (observation.get("code") or {}).get("coding") or []
        if skip_codes and any(isinstance(c, dict) and c.get("code") in skip_codes for c in codings):
            continue
        analyte = next((by_loinc(c.get("code")) for c in codings if isinstance(c, dict) and by_loinc(c.get("code"))),
                       None)
        name = (observation.get("code") or {}).get("text") or next(
            (c.get("display") for c in codings if isinstance(c, dict) and c.get("display")), "") or "?"
        analyte = analyte or recognise(name)
        low = high = None
        range_text = ""
        ranges = observation.get("referenceRange") or []
        if ranges and isinstance(ranges[0], dict):
            low = number((ranges[0].get("low") or {}).get("value"))
            high = number((ranges[0].get("high") or {}).get("value"))
            range_text = ranges[0].get("text") or f"{'' if low is None else low:} - {'' if high is None else high}"
        value = number(quantity.get("value"))
        comparator = {"<": "<", "<=": "<", ">": ">", ">=": ">"}.get(quantity.get("comparator") or "", "")
        interpretation = ",".join(c.get("code", "") for i in observation.get("interpretation") or []
                                  if isinstance(i, dict) for c in i.get("coding") or [] if isinstance(c, dict))
        when = observation.get("effectiveDateTime") or (observation.get("effectivePeriod") or {}).get("start", "")
        report.results.append(LabResult(analyte.key if analyte else "", name, value,
                                        quantity.get("unit") or quantity.get("code") or "", low, high,
                                        range_text.strip(" -"), compute_flag(value, low, high, comparator),
                                        interpretation, comparator, iso_date(str(when)[:10]), source))
    dates = sorted({r.date for r in report.results if r.date})
    report.date = dates[-1] if dates else ""
    return report


def from_hl7(messages, source: str = "HL7") -> LabReport:
    """OBX segments with a numeric value (NM / SN) of HL7 v2 messages."""
    report = LabReport()
    for message in messages:
        component = message.separators[1] if len(message.separators) > 1 else "^"
        for segment in message.all("OBX"):
            def field_of(n, seg=segment):
                return seg.fields[n] if n < len(seg.fields) else ""

            raw = field_of(5).replace(component, "")
            comparator = raw[:1] if raw[:1] in "<>" else ""
            value = number(raw.lstrip("<>="))
            if value is None:
                continue
            identifier = field_of(3).split(component)
            code, name = identifier[0], identifier[1] if len(identifier) > 1 else identifier[0]
            analyte = by_loinc(code) or recognise(name)
            low, high, range_text = parse_range(field_of(7))
            when = re.sub(r"\D", "", field_of(14))[:8]
            report.results.append(LabResult(
                analyte.key if analyte else "", name or code, value, field_of(6).split(component)[0], low, high,
                range_text, compute_flag(value, low, high, comparator), field_of(8), comparator,
                f"{when[:4]}-{when[4:6]}-{when[6:8]}" if len(when) == 8 else "", source))
    dates = sorted({r.date for r in report.results if r.date})
    report.date = dates[-1] if dates else ""
    return report


def read_report(path: Path, text: str | None = None) -> LabReport:
    """The results of a file: FHIR / HL7 / CSV by their content, any other file through its text."""
    from engine.formats.health.fhir import is_fhir_file, read_fhir
    from engine.formats.health.hl7v2 import is_hl7v2_file, read_hl7_file

    path = Path(path)
    if text is None:
        if is_fhir_file(path):
            return from_fhir(read_fhir(path), path.name)
        if is_hl7v2_file(path):
            return from_hl7(read_hl7_file(path), path.name)
        if path.suffix.lower() in (".csv", ".tsv"):
            return parse_csv(path.read_text(encoding="utf-8-sig", errors="replace"), path.name)
        text = path.read_text(encoding="utf-8", errors="replace")
    return parse_text(text, path.name)


def table(results: list[LabResult]) -> str:
    """A Markdown table of results (the flag column is the computed one)."""
    lines = ["| Analyte | Value | Unit | Reference range | Flag | Report flag | Date |", "|---|---|---|---|---|---|---|"]
    for r in results:
        shown = f"{r.comparator}{r.value:g}"
        label = r.name if not r.analyte else f"{r.name} ({BY_KEY[r.analyte].name})" \
            if BY_KEY[r.analyte].name.lower() != r.name.lower() else r.name
        lines.append(f"| {label} | {shown} | {r.unit} | {r.range_text or '(none on the report)'} | {r.flag or 'ok'} | "
                     f"{r.report_flag} | {r.date} |")
    return "\n".join(lines)
