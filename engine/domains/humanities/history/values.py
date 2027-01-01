"""
Past money values: what an old amount is worth today, computed from official data (never estimated by the model).

  lira <-> euro    the irrevocable conversion rate 1 EUR = 1936.27 ITL (fixed on 31 December 1998); exact.
  ISTAT            "Il valore della moneta in Italia": coefficients that translate an amount of one year into the
                   money of another year (1861 onwards), published by ISTAT as a set of workbooks (Coeff_<from>-<to>_
                   <edition>.xlsx), updated every year. Licence CC BY 4.0 (attribution: "Fonte: Istat"). The table
                   is NOT embedded: a new edition comes out every year and an embedded copy would silently age, so
                   the user downloads the current workbooks into a folder (history.revaluation_dir) and CarlEgid
                   reads them; DOWNLOAD_HINT says where they are.
  price indices    any two index values (e.g. the ISTAT FOI index of two months) give the exact ratio.

Reading the workbooks (.xlsx through openpyxl, or the same table saved as .csv): a header row with at least two
target YEARS across, then one row per source year (its year in the first cells). The text cells of the sheets (the
notes of ISTAT, e.g. whether a result is in lire or in euro) are kept and shown with the result, so the currency is
the one ISTAT states, not a guess. Long CSV files "from_year,to_year,coefficient" are read too.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

LIRA_PER_EURO = 1936.27
FIRST_YEAR, LAST_YEAR = 1800, 2200
YEAR = re.compile(r"^\s*(1[89]\d\d|2[01]\d\d)(?:\.0)?\s*$")
DOWNLOAD_HINT = ("ISTAT revaluation coefficients are not in the folder. Download the current workbooks of \"Il valore "
                 "della moneta in Italia\" (Coeff_*.xlsx) from istat.it (search: 'Il valore della moneta in Italia "
                 "coefficienti'; the online calculator is https://rivaluta.istat.it) and put them in {folder}. "
                 "Licence CC BY 4.0, cite \"Fonte: Istat\".")


class ValuesError(ValueError):
    """The amount cannot be revalued (the text says why)."""


@dataclass
class CoefficientTable:
    coefficients: dict[tuple[int, int], float] = field(default_factory=dict)   # (from year, to year) -> coefficient
    notes: list[str] = field(default_factory=list)                              # text cells of the sheets (ISTAT's notes)
    files: list[str] = field(default_factory=list)

    @property
    def target_years(self) -> list[int]:
        return sorted({to for _, to in self.coefficients})

    @property
    def source_years(self) -> list[int]:
        return sorted({source for source, _ in self.coefficients})


def lire_to_euro(amount: float) -> float:
    return amount / LIRA_PER_EURO


def euro_to_lire(amount: float) -> float:
    return amount * LIRA_PER_EURO


def index_ratio(amount: float, index_then: float, index_now: float) -> float:
    if index_then <= 0 or index_now <= 0:
        raise ValuesError("price index values must be positive")
    return amount * index_now / index_then


def _year(value) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer():
        year = int(value)
        return year if FIRST_YEAR <= year <= LAST_YEAR else None
    match = YEAR.match(str(value or ""))
    return int(match.group(1)) if match else None


def _number(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value or "").strip().replace(" ", "")
    if not text:
        return None
    if "," in text:                                   # Italian format: 1.234,56
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def read_rows(rows: list[list], table: CoefficientTable) -> None:
    """A matrix (header of target years, one row per source year) or long rows (from, to, coefficient)."""
    header: dict[int, int] | None = None
    for row in rows:
        cells = list(row)
        texts = [str(c).strip() for c in cells if isinstance(c, str) and str(c).strip() and _year(c) is None
                 and _number(c) is None]
        if texts and len(texts) >= len([c for c in cells if c not in (None, "")]) - 1:
            note = " ".join(texts)
            if len(note) > 12 and note not in table.notes:
                table.notes.append(note[:400])
        years = {index: _year(cell) for index, cell in enumerate(cells)}
        found = {index: year for index, year in years.items() if year is not None}
        if len(found) >= 2 and all(_number(c) is None or _year(c) is not None for c in cells if c not in (None, "")):
            header = found                                    # a row of target years
            continue
        if len(cells) >= 3 and found.get(0) and found.get(1) and _number(cells[2]) is not None and header is None:
            table.coefficients[(found[0], found[1])] = float(_number(cells[2]))     # long form
            continue
        if header is None:
            continue
        first = next(((index, year) for index, year in found.items() if index not in header or index == 0), None)
        if first is None:
            continue
        source_index, source = first
        for index, target in header.items():
            if index == source_index or index >= len(cells):
                continue
            value = _number(cells[index])
            if value is not None and value > 0:
                table.coefficients[(source, target)] = value


def read_folder(folder: Path, max_files: int = 40) -> CoefficientTable:
    """Every .xlsx / .csv of the folder (openpyxl for the workbooks; ValuesError when nothing is readable)."""
    table = CoefficientTable()
    if not folder.is_dir():
        raise ValuesError(DOWNLOAD_HINT.format(folder=folder))
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".xlsx", ".csv") and not p.name.startswith("~"))
    for path in files[:max_files]:
        if path.suffix.lower() == ".csv":
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            head = text[:4096]                     # Italian files use ";" (the comma is the decimal separator)
            delimiter = ";" if ";" in head else "\t" if "\t" in head else ","
            read_rows(list(csv.reader(io.StringIO(text), delimiter=delimiter)), table)
        else:
            try:
                from openpyxl import load_workbook
            except ImportError as exc:
                raise ValuesError("reading the ISTAT .xlsx workbooks needs openpyxl (or save them as .csv)") from exc
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                for sheet in workbook.worksheets:
                    read_rows([list(row) for row in sheet.iter_rows(values_only=True)], table)
            finally:
                workbook.close()
        table.files.append(path.name)
    if not table.coefficients:
        raise ValuesError(DOWNLOAD_HINT.format(folder=folder) + " (no coefficient could be read from: "
                          + (", ".join(table.files) or "no .xlsx / .csv file") + ")")
    return table


def revalue(table: CoefficientTable, amount: float, from_year: int, to_year: int | None = None) -> dict:
    """amount of from_year in the money of to_year (default: the latest target year of the table)."""
    target = to_year or (table.target_years[-1] if table.target_years else None)
    coefficient = table.coefficients.get((int(from_year), int(target or 0)))
    if coefficient is None:
        raise ValuesError(f"no ISTAT coefficient from {from_year} to {target} in the tables read "
                          f"({', '.join(table.files)}); years available: {table.source_years[:1]}..."
                          f"{table.source_years[-1:]} -> {table.target_years[:1]}...{table.target_years[-1:]}")
    return {"amount": amount, "from_year": int(from_year), "to_year": int(target), "coefficient": coefficient,
            "value": amount * coefficient, "notes": key_notes(table.notes), "files": table.files}


CURRENCY_NOTE = re.compile(r"\b(?:lir[ae]|euro|eur|itl)\b|€", re.IGNORECASE)


def key_notes(notes: list[str], limit: int = 6) -> list[str]:
    """At most `limit` notes of the table, the ones that say the currency (lire / euro) always among them."""
    return ([n for n in notes if CURRENCY_NOTE.search(n)] + [n for n in notes if not CURRENCY_NOTE.search(n)])[:limit]
