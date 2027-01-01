"""
Diagnostic criteria mapping: the classification, the evidence check, the threshold rule.

Classification
  ICD-11 (WHO, CC BY-ND 3.0 IGO): the codes and titles of the common categories of chapter 06 are built in (BUILTIN);
  the whole classification comes from the WHO release file the user loads (psychology.icd11_release: the MMS
  "simple tabulation" as tab-separated text / CSV / Excel, or a JSON list of {code, title}). The clinical descriptions
  and diagnostic requirements (CDDR) are not bundled: the professional gives them, or the agent reads them from the
  WHO publication the professional loaded.
  DSM-5-TR (APA copyright): NEVER bundled. Criteria are used only from the copy the professional loads
  (psychology.dsm_file or a path given in the call); without it the mapping refuses the "dsm5tr" source.

Mapping (map_criteria): the model proposes, for each criterion, a status (met / not_met / not_explored) and QUOTED
evidence. The code then
  1. checks every quote VERBATIM against the transcript (case, spacing, quote marks and dashes normalised): a quote
     not found is reported as "not found" and a "met" criterion without one verified quote becomes "met_unverified"
     (not counted); a quote said only by a clinician speaker is not evidence of the patient's symptom;
  2. applies the threshold rule: at least `min_met` of the criteria (or of `count_of`), all of `required_all`, at
     least one of `required_any`, the minimum duration and the functional impairment when the rule asks for them;
  3. answers "threshold reached", "threshold not reached" (even counting every not-explored criterion as met it could
     not be reached) or "undetermined" (it depends on the criteria not explored: they are listed to explore next).
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from pathlib import Path

ICD11_BROWSER = "https://icd.who.int/browse/2024-01/mms/en"
BUILTIN: dict[str, str] = {
    "6A02": "Autism spectrum disorder",
    "6A05": "Attention deficit hyperactivity disorder",
    "6A20": "Schizophrenia",
    "6A60": "Bipolar type I disorder",
    "6A61": "Bipolar type II disorder",
    "6A70": "Single episode depressive disorder",
    "6A71": "Recurrent depressive disorder",
    "6A72": "Dysthymic disorder",
    "6A73": "Mixed depressive and anxiety disorder",
    "6B00": "Generalised anxiety disorder",
    "6B01": "Panic disorder",
    "6B02": "Agoraphobia",
    "6B03": "Specific phobia",
    "6B04": "Social anxiety disorder",
    "6B20": "Obsessive-compulsive disorder",
    "6B40": "Post traumatic stress disorder",
    "6B41": "Complex post traumatic stress disorder",
    "6B43": "Adjustment disorder",
    "6B80": "Anorexia Nervosa",
    "6B81": "Bulimia Nervosa",
    "6B82": "Binge eating disorder",
    "6C40": "Disorders due to use of alcohol",
    "6D10": "Personality disorder",
    "7A00": "Chronic insomnia",
}
# Scales that screen for a category (a screening cut-off is never a diagnosis: it says what to assess)
SCREENS: dict[str, tuple[str, ...]] = {
    "6A70": ("phq9", "who5"), "6A71": ("phq9", "who5"), "6A72": ("phq9",), "6A73": ("phq9", "gad7"),
    "6B00": ("gad7",), "6B40": ("pcl5",), "6B41": ("pcl5",), "6A05": ("asrs",), "6C40": ("audit",),
}
STATUSES = ("met", "not_met", "not_explored")
QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "«": '"', "»": '"',
                        "–": "-", "—": "-", "…": "..."})


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #

def _clean_title(title: str) -> str:
    return re.sub(r"^[-\s]+", "", str(title or "")).strip()


def read_release(path: Path) -> dict[str, str]:
    """code -> title from a WHO ICD-11 release file (simple tabulation TXT / CSV / XLSX, or JSON)."""
    path = Path(path).expanduser()
    suffix = path.suffix.lower()
    rows: list[dict] = []
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else [{"code": k, "title": v} for k, v in dict(data).items()]
    elif suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        sheet = load_workbook(path, read_only=True, data_only=True).active
        values = sheet.iter_rows(values_only=True)
        header = [str(h or "").strip() for h in next(values, ())]
        rows = [dict(zip(header, row)) for row in values]
    elif suffix in (".txt", ".tsv", ".csv"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        delimiter = "\t" if "\t" in text.split("\n", 1)[0] else ("," if suffix == ".csv" else "\t")
        rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    else:
        raise ValueError(f"{path.name}: ICD-11 release files are read from .txt / .tsv / .csv / .xlsx / .json")
    table = {}
    for row in rows:
        lowered = {str(k or "").strip().lower(): v for k, v in dict(row).items()}
        code, title = str(lowered.get("code") or "").strip(), _clean_title(lowered.get("title") or "")
        if code and title:
            table[code] = title
    if not table:
        raise ValueError(f"{path.name}: no Code / Title columns found")
    return table


def lookup(query: str, release: dict[str, str] | None = None, limit: int = 25) -> list[dict]:
    """Categories whose code starts with the query or whose title contains all its words."""
    table = release or BUILTIN
    query = str(query or "").strip()
    if not query:
        return [{"code": c, "title": t} for c, t in list(table.items())[:limit]]
    upper = query.upper()
    words = [w for w in re.split(r"\W+", query.lower()) if w]
    found = [{"code": c, "title": t} for c, t in table.items()
             if c.upper().startswith(upper) or (words and all(w in t.lower() for w in words))]
    for item in found:
        item["screening_scales"] = list(SCREENS.get(item["code"], ()))
    return found[:limit]


# --------------------------------------------------------------------------- #
# Evidence check and threshold rule
# --------------------------------------------------------------------------- #

def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or "")).translate(QUOTES).lower()
    text = re.sub(r"[\"']", "", text)
    return " ".join(re.sub(r"[^\w\s.,;:!?-]", " ", text).split()).strip(" .,;:!?-")


def find_quote(quote: str, turns: list[tuple[str, str]]) -> list[str]:
    """Speakers of the turns that contain the quote verbatim, as whole words ([] = not found): "sad" is not found in
    "sadness", so a fragment of a word is never evidence."""
    wanted = normalise(quote)
    if len(wanted) < 3:
        return []
    pattern = re.compile(r"(?<!\w)" + re.escape(wanted) + r"(?!\w)")
    return [speaker for speaker, words in turns if pattern.search(normalise(words))]


def map_criteria(criteria: list[dict], turns: list[tuple[str, str]], rule: dict | None = None,
                 clinician_speakers: list[str] | None = None) -> dict:
    rule = dict(rule or {})
    clinicians = {s.lower() for s in clinician_speakers or []}
    mapped, ids = [], []
    for index, criterion in enumerate(criteria or []):
        cid = str(criterion.get("id") or f"C{index + 1}")
        status = str(criterion.get("status") or "not_explored")
        if status not in STATUSES:
            raise ValueError(f"criterion {cid}: status must be one of {', '.join(STATUSES)}")
        evidence = []
        for quote in criterion.get("evidence") or []:
            speakers = find_quote(str(quote), turns)
            patient = [s for s in speakers if s.lower() not in clinicians]
            evidence.append({"quote": str(quote), "found": bool(speakers), "speakers": sorted(set(speakers)),
                             "patient_said_it": bool(patient)})
        verified = [e for e in evidence if e["found"] and e["patient_said_it"]]
        final = status
        if status == "met" and not verified:
            final = "met_unverified"
        mapped.append({"id": cid, "text": str(criterion.get("text") or ""), "proposed": status, "status": final,
                       "evidence": evidence, "duration": criterion.get("duration") or "",
                       "note": criterion.get("note") or ""})
        ids.append(cid)
    by_id = {m["id"]: m for m in mapped}
    unknown = [c for key in ("count_of", "required_all", "required_any") for c in rule.get(key) or []
               if c not in by_id]
    if unknown:
        raise ValueError(f"the rule names criteria not in the list: {', '.join(sorted(set(unknown)))}")
    counted = [by_id[c] for c in (rule.get("count_of") or ids)]
    met = [m["id"] for m in counted if m["status"] == "met"]
    open_ = [m["id"] for m in counted if m["status"] in ("not_explored", "met_unverified")]
    checks: dict[str, str] = {}
    min_met = int(rule.get("min_met") or 0)
    if min_met:
        checks["count"] = ("yes" if len(met) >= min_met else
                           "no" if len(met) + len(open_) < min_met else "open")
    for cid in rule.get("required_all") or []:
        status = by_id[cid]["status"]
        checks[f"required {cid}"] = "yes" if status == "met" else "no" if status == "not_met" else "open"
    any_of = rule.get("required_any") or []
    if any_of:
        statuses = [by_id[c]["status"] for c in any_of]
        checks["one of " + "/".join(any_of)] = ("yes" if "met" in statuses else
                                               "no" if all(s == "not_met" for s in statuses) else "open")
    needed, observed = rule.get("duration_required_weeks"), rule.get("duration_observed_weeks")
    if needed:
        checks["duration"] = "open" if observed is None else ("yes" if float(observed) >= float(needed) else "no")
    if rule.get("impairment_required"):
        impaired = rule.get("impairment_observed")
        checks["functional impairment"] = "open" if impaired is None else ("yes" if impaired else "no")
    if not checks:
        outcome = "no rule given: criteria mapped only"
    elif "no" in checks.values():
        outcome = "threshold not reached"
    elif "open" in checks.values():
        outcome = "undetermined"
    else:
        outcome = "threshold reached"
    return {"criteria": mapped, "met": met, "met_count": len(met),
            "not_met": [m["id"] for m in counted if m["status"] == "not_met"],
            "to_explore": open_, "unverified_quotes": [e["quote"] for m in mapped for e in m["evidence"]
                                                       if not e["found"]],
            "checks": checks, "outcome": outcome}
