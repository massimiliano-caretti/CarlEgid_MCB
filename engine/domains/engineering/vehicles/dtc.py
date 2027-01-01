"""
Diagnostic trouble codes (SAE J2012 / ISO 15031-6): parsing, the two-byte encoding of SAE J1979 (mode 03 / 07 / 0A /
freeze-frame answers), the structure of a code and its description.

A code is a letter (P powertrain, C chassis, B body, U network) and four characters. The first digit says who defines
it: generic codes (P0, P2, P34-P39, C0, B0, U0, and the "3" ranges of C / B / U) mean the same on every vehicle and
are described from the offline table (dtc_table.py); manufacturer codes (P1, P30-P33, C1 / C2, B1 / B2, U1 / U2) mean
different things on different makes and are described ONLY from a table the user declared (a CSV / TSV file with the
columns code, description and optionally make: vehicles.manufacturer_code_files), naming that source. A code found in
neither is still decoded by its structure, and the result says the description is unknown.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Iterable

from engine.domains.engineering.vehicles import VehicleError
from engine.domains.engineering.vehicles.dtc_table import GENERIC

CODE = re.compile(r"\b([PCBU])([0-3])([0-9A-F]{3})\b", re.IGNORECASE)
SYSTEMS = {"P": "powertrain (engine, transmission, emissions)", "C": "chassis (brakes / ABS, steering, suspension)",
           "B": "body (airbags, seat belts, lighting, climate, comfort)", "U": "network (communication between the "
           "control modules)"}
LETTERS = "PCBU"
# third character of a powertrain code (SAE J2012)
POWERTRAIN_AREAS = {
    "0": "fuel and air metering and auxiliary emission controls", "1": "fuel and air metering",
    "2": "fuel and air metering (injector circuit)", "3": "ignition system or misfire",
    "4": "auxiliary emission controls", "5": "vehicle speed controls, idle control and auxiliary inputs",
    "6": "computer and output circuits", "7": "transmission", "8": "transmission", "9": "transmission",
    "A": "hybrid propulsion", "B": "hybrid propulsion", "C": "hybrid propulsion",
}
# codes that concern the brakes, steering or airbags: always "have it checked by a mechanic"
SAFETY_CODES = frozenset({"P0571", "U0121", "U0151"})


def normalise(text: str) -> str:
    """"p0420" / "P 0420" / "P0420-00" -> "P0420"; VehicleError when it is not a trouble code."""
    compact = re.sub(r"[\s_-]", "", str(text or "")).upper()
    match = re.fullmatch(r"([PCBU])([0-3])([0-9A-F]{3})(?:[0-9A-F]{2})?", compact)
    if not match:
        raise VehicleError(f"{text!r} is not a trouble code (a letter P, C, B or U and four characters, e.g. P0420)")
    return "".join(match.groups())


def codes_in(text: str) -> list[str]:
    """Every trouble code written in a text, in order, without repetitions."""
    return list(dict.fromkeys("".join(m.groups()).upper() for m in CODE.finditer(text or "")))


def from_bytes(first: int, second: int) -> str | None:
    """The SAE J1979 two-byte form of a code -> "P0420" (0x0000 is padding: None)."""
    if not (0 <= first <= 255 and 0 <= second <= 255):
        raise VehicleError("a trouble code is two bytes")
    if first == 0 and second == 0:
        return None
    letter = LETTERS[first >> 6]
    return f"{letter}{(first >> 4) & 0x3}{first & 0xF:X}{second:02X}"


def to_bytes(code: str) -> tuple[int, int]:
    """"P0420" -> (0x04, 0x20): the inverse of from_bytes (tests, mock adapters)."""
    code = normalise(code)
    first = (LETTERS.index(code[0]) << 6) | (int(code[1]) << 4) | int(code[2], 16)
    return first, int(code[3:], 16)


def is_generic(code: str) -> bool:
    """True for SAE-defined codes (same meaning on every vehicle), False for manufacturer codes."""
    code = normalise(code)
    letter, digit = code[0], code[1]
    if letter == "P":
        if digit in "02":
            return True
        if digit == "1":
            return False
        return code[2] in "456789"                     # P30-P33 manufacturer, P34-P39 generic
    return digit in "03"


def structure(code: str) -> dict:
    """What the characters of a code say, whatever the table holds."""
    code = normalise(code)
    out = {"code": code, "system": SYSTEMS[code[0]],
           "defined_by": "SAE (generic: the same meaning on every vehicle)" if is_generic(code)
           else "the manufacturer (the meaning depends on the make)"}
    if code[0] == "P":
        out["area"] = POWERTRAIN_AREAS.get(code[2], "")
    return out


def safety_related(code: str) -> bool:
    """Brakes, steering, suspension, airbags / restraints: the answer says to have it checked by a mechanic."""
    code = normalise(code)
    return code[0] == "C" or code.startswith("B0") or code in SAFETY_CODES


def load_manufacturer_tables(paths: Iterable[str | Path]) -> dict[str, list[dict]]:
    """
    The user's declared tables: {code: [{"description", "make", "source"}]}. A file is CSV or TSV with a header
    (code, description[, make]) or without one (code, description[, make] by position). Missing files are skipped.
    """
    found: dict[str, list[dict]] = {}
    for raw in paths or ():
        path = Path(str(raw)).expanduser()
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        sample = text[:4096]
        delimiter = "\t" if sample.count("\t") > sample.count(",") and sample.count("\t") > sample.count(";") else (
            ";" if sample.count(";") > sample.count(",") else ",")
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
        if not rows:
            continue
        header = [cell.strip().lower() for cell in rows[0]]
        if "code" in header and "description" in header:
            index = {"code": header.index("code"), "description": header.index("description"),
                     "make": header.index("make") if "make" in header else -1}
            rows = rows[1:]
        else:
            index = {"code": 0, "description": 1, "make": 2}
        for row in rows:
            try:
                code = normalise(row[index["code"]])
                description = row[index["description"]].strip()
            except (IndexError, VehicleError):
                continue
            make = row[index["make"]].strip() if 0 <= index["make"] < len(row) else ""
            if description:
                found.setdefault(code, []).append({"description": description, "make": make, "source": str(path)})
    return found


def describe(code: str, manufacturer: dict[str, list[dict]] | None = None, make: str = "") -> dict:
    """
    The decoded code: structure, description and where the description comes from ("SAE J2012 generic table",
    the declared file, or nothing known), and whether it concerns safety.
    """
    out = structure(code)
    code = out["code"]
    if is_generic(code):
        if code in GENERIC:
            out["description"] = GENERIC[code]
            out["source"] = "SAE J2012 generic table (offline)"
        else:
            out["description"] = ""
            out["source"] = ("generic code not in CarlEgid's offline table: only its structure is known; look it up "
                             "in the SAE J2012 list or the workshop manual")
    else:
        entries = (manufacturer or {}).get(code, [])
        if make:
            wanted = make.strip().lower()
            entries = [e for e in entries if not e["make"] or e["make"].lower() == wanted] or []
        if entries:
            out["description"] = entries[0]["description"]
            out["source"] = f"declared table {entries[0]['source']}" + (
                f" (make {entries[0]['make']})" if entries[0]["make"] else "")
            if len({e["description"] for e in entries}) > 1:
                out["other_descriptions"] = [f"{e['make'] or '?'}: {e['description']}" for e in entries[1:]]
        else:
            out["description"] = ""
            out["source"] = ("manufacturer code: its meaning depends on the make and no declared table has it; never "
                             "guess it: use the workshop manual or add a table (vehicles.manufacturer_code_files)")
    out["safety"] = safety_related(code)
    return out


def describe_many(codes: Iterable[str], manufacturer: dict[str, list[dict]] | None = None, make: str = "") -> list[dict]:
    out, seen = [], set()
    for raw in codes:
        try:
            code = normalise(raw)
        except VehicleError as exc:
            out.append({"code": str(raw), "error": str(exc)})
            continue
        if code not in seen:
            seen.add(code)
            out.append(describe(code, manufacturer, make))
    return out
