"""
Datasheets (PDF): the sections that matter for a hobby circuit, found in the text of the PDF, with their page:
absolute maximum ratings (parsed into limits: supply / pin voltage, pin / output current, power, temperature), the
recommended operating conditions, the electrical characteristics (typical values) and the pin description.

The limits are read from the PDF's own text; check() compares the circuit's values with them and says which would
exceed a rating. Tables that are images (scanned datasheets) have no text: the tool says so instead of guessing.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError

MAX_PAGES = 80
SECTIONS = {
    "absolute_maximum": re.compile(r"absolute\s+maximum\s+ratings?", re.I),
    "recommended": re.compile(r"recommended\s+operating\s+conditions?", re.I),
    "electrical": re.compile(r"(?:dc\s+|ac\s+)?electrical\s+characteristics", re.I),
    "pins": re.compile(r"pin\s+(?:configuration|description|functions?|assignments?|out)|pinout", re.I),
}
STOP = re.compile(r"^\s*(?:\d+(?:\.\d+)*\s+)?(?:recommended operating|electrical characteristics|typical "
                  r"(?:performance|characteristics)|thermal information|esd ratings|functional description|"
                  r"detailed description|application information|package information|ordering information)", re.I)
QUANTITY = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*(kV|mV|V|µA|uA|mA|A|mW|W|°C|ºC|C)\b")
LIMIT_KINDS = (
    ("pin_voltage", re.compile(r"(?:input|output|i/o|any)\s+(?:pin\s+)?voltage|voltage\s+on\s+(?:any|i/o|input|"
                               r"all)|\bV_?(?:IN|I|O|IO)\b(?!\w)", re.I), "V"),
    ("supply_voltage", re.compile(r"supply\s+voltage|\bV_?(?:CC|DD|S|SUPPLY|BAT)\b|power\s+supply", re.I), "V"),
    ("pin_current", re.compile(r"current\s+(?:per|into|out of)\s+(?:any\s+)?(?:i/o\s+)?pin|i/o\s+(?:pin\s+)?current|"
                               r"output\s+current|\bI_?(?:OH|OL|IO|O)\b", re.I), "A"),
    ("total_current", re.compile(r"(?:vcc|vdd|gnd|ground|supply)\s+(?:and\s+gnd\s+)?(?:pins?\s+)?current|total\s+"
                                 r"current|current\s+(?:on\s+|through\s+)?(?:vcc|vdd)\s+and\s+(?:gnd|ground)", re.I), "A"),
    ("power", re.compile(r"power\s+dissipation|\bP_?D\b", re.I), "W"),
    ("junction_temperature", re.compile(r"junction\s+temperature|\bT_?J\b", re.I), "C"),
    ("operating_temperature", re.compile(r"operating\s+(?:ambient\s+|free-air\s+)?temperature|\bT_?A\b", re.I), "C"),
)
RELATIVE = re.compile(r"V_?(?:CC|DD|S|IO)\s*\+\s*(\d+(?:[.,]\d+)?)\s*V?", re.I)
SCALE = {"kV": 1e3, "mV": 1e-3, "V": 1.0, "µA": 1e-6, "uA": 1e-6, "mA": 1e-3, "A": 1.0, "mW": 1e-3, "W": 1.0,
         "°C": 1.0, "ºC": 1.0, "C": 1.0}


def pdf_pages(path: Path) -> list[str]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path), strict=False)
        pages = [page.extract_text() or "" for page in reader.pages[:MAX_PAGES]]
    except (PdfReadError, OSError, ValueError) as exc:
        raise ElectronicsError(f"{path.name}: the PDF cannot be read ({exc})") from exc
    if not any(page.strip() for page in pages):
        raise ElectronicsError(f"{path.name} has no text (scanned pages): read the tables from the page images "
                               "with analyze_image")
    return pages


def sections(pages: list[str], max_lines: int = 45) -> dict:
    """The first occurrence of each section after the table of contents: its lines and its page (1-based)."""
    found: dict[str, dict] = {}
    for key, pattern in SECTIONS.items():
        for number, page in enumerate(pages, 1):
            lines = page.splitlines()
            for index, line in enumerate(lines):
                if not pattern.search(line) or re.search(r"\.{4,}\s*\d+\s*$", line):    # skip table-of-contents lines
                    continue
                body = []
                for following in lines[index + 1:] + (pages[number].splitlines() if number < len(pages) else []):
                    if body and STOP.match(following) and not pattern.search(following):
                        break
                    if following.strip():
                        body.append(following.strip())
                    if len(body) >= max_lines:
                        break
                if len(body) >= 2:
                    found[key] = {"page": number, "heading": line.strip(), "lines": body}
                    break
            if key in found:
                break
    return found


def limits(lines: list[str]) -> list[dict]:
    """Absolute maximum ratings as numbers: kind, maximum (the largest value of the line in its unit), the line."""
    out = []
    for line in lines:
        quantities = [(float(v.replace(",", ".")), u) for v, u in QUANTITY.findall(line)]
        if not quantities:
            continue
        for kind, pattern, unit in LIMIT_KINDS:
            if not pattern.search(line):
                continue
            relative = RELATIVE.search(line)
            if relative and unit == "V":                      # "VCC + 0.5 V": a limit above the supply
                out.append({"kind": kind, "above_supply": float(relative.group(1).replace(",", ".")), "unit": "V",
                            "line": line[:160]})
                break
            values = [v * SCALE[u] for v, u in quantities if (u.endswith(unit) or (unit == "C" and "C" in u))]
            if values:
                out.append({"kind": kind, "max": max(values), "unit": unit, "line": line[:160]})
                break
            # no value in this kind's unit: the line is another kind ("DC Current VCC and GND Pins 200.0 mA" names
            # VCC, yet is a current): the next kinds are tried
    return out


def read(path: Path) -> dict:
    pages = pdf_pages(path)
    found = sections(pages)
    result = {"file": path.name, "pages": len(pages), "sections": found}
    if "absolute_maximum" in found:
        result["limits"] = limits(found["absolute_maximum"]["lines"])
    else:
        result["note"] = "no 'Absolute Maximum Ratings' section found in the text"
    return result


def check(limits_found: list[dict], circuit: dict) -> list[dict]:
    """circuit: {"supply_voltage": 5, "pin_voltage": 5, "pin_current": 0.025 (A), "power": 0.5, ...}."""
    problems = []
    for kind, value in circuit.items():
        relevant = [item for item in limits_found if item["kind"] == kind]
        if not relevant:
            problems.append({"kind": kind, "value": value, "status": "no limit found in the datasheet text"})
            continue
        absolute = [item["max"] for item in relevant if "max" in item]
        supply = circuit.get("supply_voltage")
        absolute += [float(supply) + item["above_supply"] for item in relevant
                     if "above_supply" in item and supply is not None]
        if not absolute:
            problems.append({"kind": kind, "value": value, "status": "the limit is relative to the supply: give "
                             "supply_voltage too", "source_line": relevant[0]["line"]})
            continue
        limit = min(absolute)
        status = "EXCEEDS the absolute maximum" if float(value) > limit else (
            "within 10 % of the absolute maximum: no margin" if float(value) > 0.9 * limit else "ok")
        problems.append({"kind": kind, "value": float(value), "absolute_max": limit, "unit": relevant[0]["unit"],
                         "status": status, "source_line": relevant[0]["line"]})
    return problems
