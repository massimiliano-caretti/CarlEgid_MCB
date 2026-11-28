"""
Antimicrobial susceptibility: MICs and inhibition-zone diameters read against clinical breakpoints, and the MIC of a
broth-dilution series.

Categories (EUCAST definitions since 2019): S = susceptible, standard dosing regimen; I = susceptible, increased
exposure; R = resistant.
  MIC (mg/L)       S when MIC <= S breakpoint, R when MIC > R breakpoint, else I
  zone (mm)        S when zone >= S breakpoint, R when zone < R breakpoint, else I
Censored values are kept honest: "<=0.25" is S only when 0.25 <= the S breakpoint, ">32" is R only when 32 >= the R
breakpoint; otherwise the category cannot be decided from the value.

CarlEgid does not ship breakpoint tables: EUCAST publishes them for free and updates them every year, so the user
gives the table of the version in force (biology.breakpoints_file, a CSV with the columns organism, antibiotic,
mic_s, mic_r, zone_s, zone_r, version; or the breakpoints in the call). The version used is always stated. Results
are a laboratory reading, never a therapy: the choice of a drug is the clinician's.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from engine.domains.science.biology.numeric import BiologyError, Report

CATEGORY_TEXT = {"S": "S (susceptible, standard dosing)", "I": "I (susceptible, increased exposure)",
                 "R": "R (resistant)", "?": "not decidable from this value"}


def _number(value) -> float | None:
    if value is None or str(value).strip() in ("", "-", "NA", "IE", "na", "ie"):
        return None
    try:
        return float(str(value).replace(",", ".").strip())
    except ValueError:
        return None


def parse_value(value) -> tuple[str, float]:
    """"<=0.25" -> ("<=", 0.25); "16" -> ("=", 16); ">32" -> (">", 32)."""
    text = str(value).strip().replace("≤", "<=").replace("≥", ">=").replace(" ", "").replace(",", ".")
    match = re.fullmatch(r"(<=|>=|<|>|=)?(\d+(?:\.\d+)?(?:e-?\d+)?)", text, re.IGNORECASE)
    if not match:
        raise BiologyError(f"not a MIC / zone value: {value!r}")
    return match.group(1) or "=", float(match.group(2))


def categorise_mic(value, s_bp: float | None, r_bp: float | None) -> str:
    op, mic = parse_value(value)
    if s_bp is None and r_bp is None:
        return "?"
    s_bp = s_bp if s_bp is not None else r_bp
    r_bp = r_bp if r_bp is not None else s_bp
    if op in ("<=", "<"):
        return "S" if mic <= s_bp else "?"
    if op in (">", ">="):
        return "R" if (mic >= r_bp if op == ">" else mic > r_bp) else "?"
    if mic <= s_bp:
        return "S"
    if mic > r_bp:
        return "R"
    return "I"


def categorise_zone(value, s_bp: float | None, r_bp: float | None) -> str:
    op, zone = parse_value(value)
    if s_bp is None and r_bp is None:
        return "?"
    s_bp = s_bp if s_bp is not None else r_bp
    r_bp = r_bp if r_bp is not None else s_bp
    if op in (">", ">="):
        return "S" if zone >= s_bp else "?"
    if op in ("<", "<="):                           # R needs zone < R breakpoint: "<=x" proves it only below it
        return "R" if (zone <= r_bp if op == "<" else zone < r_bp) else "?"
    if zone >= s_bp:
        return "S"
    if zone < r_bp:
        return "R"
    return "I"


def read_breakpoints(source: str | Path) -> list[dict]:
    """The rows of a breakpoint CSV (file path or text)."""
    path = Path(str(source)).expanduser() if "\n" not in str(source) else None
    text = path.read_text(encoding="utf-8-sig") if path is not None and path.is_file() else str(source)
    if path is not None and not path.is_file() and "," not in text and ";" not in text:
        raise BiologyError(f"breakpoint table not found: {source}")
    dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t") if text.strip() else csv.excel
    rows = []
    for row in csv.DictReader(io.StringIO(text), dialect=dialect):
        clean = {str(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        if clean.get("antibiotic"):
            rows.append(clean)
    if not rows:
        raise BiologyError("the breakpoint table has no rows with an 'antibiotic' column")
    return rows


# Genera of the order Enterobacterales (EUCAST tabulates them together)
ENTEROBACTERALES = {"escherichia", "klebsiella", "enterobacter", "citrobacter", "proteus", "serratia", "salmonella",
                    "shigella", "morganella", "providencia", "yersinia", "hafnia", "raoultella", "cronobacter",
                    "pantoea"}


def organism_names(organism: str) -> list[str]:
    """The organism, its genus and its EUCAST group (lower-case), most specific first."""
    text = " ".join(str(organism or "").lower().split())
    if not text:
        return []
    genus = text.split()[0].rstrip(".")
    names = [text, genus]
    if genus in ENTEROBACTERALES or text.startswith("e. coli") or text.startswith("k. pneumoniae"):
        names.append("enterobacterales")
    return names


def _find(breakpoints: list[dict], organism: str, antibiotic: str) -> dict | None:
    name = antibiotic.strip().lower()
    candidates = [row for row in breakpoints if str(row.get("antibiotic", "")).strip().lower() == name]
    for wanted in organism_names(organism):      # the most specific organism first
        for row in candidates:
            group = str(row.get("organism", "")).strip().lower()
            # a row for a group that CONTAINS the organism ("staphylococcus" for "staphylococcus aureus"), never a
            # narrower row for another species of the same genus ("streptococcus pneumoniae" for S. pyogenes)
            if group and (group == wanted or (len(group) > 3 and group in wanted)):
                return row
    generic = [row for row in candidates if not str(row.get("organism", "")).strip()]
    return generic[0] if generic else None


def interpret(organism: str, results: list[dict], breakpoints: list[dict]) -> Report:
    """results: [{"antibiotic": "ciprofloxacin", "mic": "0.5"} or {"antibiotic": ..., "zone_mm": 22}]."""
    if not results:
        raise BiologyError("give the results: antibiotic with mic or zone_mm")
    report = Report()
    versions = set()
    for item in results:
        drug = str(item.get("antibiotic") or "").strip()
        if not drug:
            raise BiologyError("every result needs the antibiotic's name")
        row = _find(breakpoints, organism, drug)
        if row is None:
            report.lines.append(f"- {drug}: no breakpoint for {organism or 'this organism'} in the table: not "
                                "interpreted (check the EUCAST table: some drugs have no breakpoint, '-' or 'IE')")
            report.rows.append({"antibiotic": drug, "value": item.get("mic", item.get("zone_mm")), "category": ""})
            continue
        if row.get("version"):
            versions.add(row["version"])
        if item.get("mic") not in (None, ""):
            category = categorise_mic(item["mic"], _number(row.get("mic_s")), _number(row.get("mic_r")))
            shown = f"MIC {item['mic']} mg/L (S <= {row.get('mic_s') or '-'}, R > {row.get('mic_r') or '-'})"
            value = item["mic"]
        elif item.get("zone_mm") not in (None, ""):
            category = categorise_zone(item["zone_mm"], _number(row.get("zone_s")), _number(row.get("zone_r")))
            shown = f"zone {item['zone_mm']} mm (S >= {row.get('zone_s') or '-'}, R < {row.get('zone_r') or '-'})"
            value = item["zone_mm"]
        else:
            raise BiologyError(f"{drug}: give mic (mg/L) or zone_mm")
        report.lines.append(f"- {drug}: {shown} -> {CATEGORY_TEXT[category]}")
        report.rows.append({"antibiotic": drug, "value": value, "category": category,
                            "breakpoint_row": row.get("organism", "")})
    head = f"Antibiogram of {organism or 'the isolate'}"
    head += f", breakpoints {', '.join(sorted(versions))}" if versions else ", breakpoints given (version not stated)"
    report.lines.insert(0, head + ":")
    report.lines.append("Laboratory categorisation only: it is not a therapy; expert rules and intrinsic resistances "
                        "(EUCAST Expert Rules) also apply.")
    return report


def mic_from_series(concentrations, growth) -> Report:
    """Broth microdilution: the lowest concentration with no visible growth; skipped wells flagged."""
    pairs = sorted(zip([float(c) for c in concentrations], [bool(g) for g in growth]))
    if len(pairs) < 2:
        raise BiologyError("give at least two concentrations with growth yes / no")
    report = Report(rows=[{"concentration": c, "growth": "yes" if g else "no"} for c, g in pairs])
    no_growth = [c for c, g in pairs if not g]
    if not no_growth:
        report.lines.append(f"Growth at every concentration: MIC > {pairs[-1][0]:g} mg/L.")
        return report
    mic = no_growth[0]
    skipped = [c for c, g in pairs if g and c > mic]
    if mic == pairs[0][0]:
        report.lines.append(f"No growth at any concentration: MIC <= {mic:g} mg/L.")
    else:
        report.lines.append(f"MIC = {mic:g} mg/L (lowest concentration without visible growth).")
    if skipped:
        report.lines.append(f"WARNING: growth again at {', '.join(f'{c:g}' for c in skipped)} mg/L above the MIC "
                            "(skipped wells): the test is not reliable, repeat it (CLSI / EUCAST reading rules).")
    return report
