"""
The farm's registers, kept by CarlEgid as CSV files in its own data folder (<data_dir>/agriculture, never a user
file): rows are only APPENDED (a correction is a new row that says so); exports are NEW files in the chat's outputs
folder (.xlsx through openpyxl when installed, else .csv).

  register   the field register / "quaderno di campagna" (treatments: date, parcel, crop, area, product,
             registration number, active substances, dose, total quantity, target, BBCH, operator, pre-harvest
             interval and earliest harvest, metallic copper) and the operations that belong in it (fertilisation,
             irrigation, harvest, sowing, pruning)
  seeds      seed inventory (variety, lot, year, quantity, germination tests)
  hives      hive inspections (queen, brood, stores, varroa count and method, treatment)
  ledger     costs and revenues (date, parcel, crop, category, amount, quantity, unit)
season_report() totals per crop and parcel: costs by category, harvest, revenue, yield per hectare, cost per kg,
treatments and copper per hectare.
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path

from engine.domains.everyday.agriculture import AgricultureError

KINDS: dict[str, tuple[str, ...]] = {
    "register": ("date", "type", "parcel", "crop", "area_ha", "product", "registration_no", "active_substances",
                 "dose", "dose_unit", "total_quantity", "unit", "target", "bbch", "operator", "phi_days",
                 "earliest_harvest", "copper_kg", "water_l", "notes"),
    "seeds": ("date", "crop", "variety", "lot", "year", "quantity", "unit", "germination_percent", "source", "notes"),
    "hives": ("date", "hive", "queen_seen", "eggs", "brood_frames", "stores_frames", "temper", "varroa_method",
              "varroa_count", "bees_sampled", "drop_days", "infestation_percent", "daily_drop", "treatment", "notes"),
    "ledger": ("date", "parcel", "crop", "category", "amount", "currency", "quantity", "unit", "notes"),
}
REGISTER_TYPES = ("treatment", "fertilisation", "irrigation", "harvest", "sowing", "transplanting", "pruning",
                  "tillage", "other")


def store_path(folder: Path, kind: str) -> Path:
    if kind not in KINDS:
        raise AgricultureError(f"register kind: one of {', '.join(KINDS)}")
    return folder / f"{kind}.csv"


def _clean(value) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if text[:1] in ("=", "+", "-", "@") and not re.fullmatch(r"-?\d+(\.\d+)?", text):
        text = "'" + text                       # spreadsheet formula injection guard
    return text[:500]


def add(folder: Path, kind: str, entry: dict) -> dict:
    """Appends one row (the columns of the kind; unknown keys go to notes); derived values computed here."""
    columns = KINDS[kind] if kind in KINDS else None
    if columns is None:
        raise AgricultureError(f"register kind: one of {', '.join(KINDS)}")
    row = {c: entry.get(c) for c in columns}
    row["date"] = str(entry.get("date") or date.today().isoformat())[:10]
    try:
        date.fromisoformat(row["date"])
    except ValueError:
        raise AgricultureError("date: YYYY-MM-DD") from None
    if kind == "register":
        row["type"] = str(entry.get("type") or "treatment").lower()
        if row["type"] not in REGISTER_TYPES:
            raise AgricultureError(f"register type: one of {', '.join(REGISTER_TYPES)}")
        if row["type"] == "treatment":
            missing = [k for k in ("product", "crop", "dose", "target") if not entry.get(k)]
            if missing:
                raise AgricultureError("a treatment row needs " + ", ".join(missing) + " (the register's mandatory "
                                       "data: ask the user)")
        if entry.get("phi_days") not in (None, "") and not entry.get("earliest_harvest"):
            from datetime import timedelta
            row["earliest_harvest"] = (date.fromisoformat(row["date"]) + timedelta(days=int(entry["phi_days"]))
                                       ).isoformat()
    if kind == "hives":
        count, bees, days = entry.get("varroa_count"), entry.get("bees_sampled"), entry.get("drop_days")
        method = str(entry.get("varroa_method") or "").lower()
        if count not in (None, "") and method in ("alcohol wash", "alcohol_wash", "sugar roll", "sugar_roll",
                                                    "co2", "lavaggio", "zucchero a velo"):
            row["infestation_percent"] = round(float(count) / float(bees or 300) * 100, 2)
            row["bees_sampled"] = bees or 300
        if count not in (None, "") and method in ("natural drop", "natural_drop", "caduta naturale") and days:
            row["daily_drop"] = round(float(count) / float(days), 2)
    extra = {k: v for k, v in entry.items() if k not in columns}
    if extra:
        row["notes"] = "; ".join(filter(None, [str(row.get("notes") or "")] + [f"{k}={v}" for k, v in extra.items()]))
    path = store_path(folder, kind)
    folder.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        if new:
            writer.writeheader()
        writer.writerow({c: _clean(row.get(c)) for c in columns})
    return {c: row.get(c) for c in columns if row.get(c) not in (None, "")}


def rows(folder: Path, kind: str, filters: dict | None = None, start: str = "", end: str = "") -> list[dict]:
    path = store_path(folder, kind)
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        data = list(csv.DictReader(handle))
    out = []
    for row in data:
        if start and row.get("date", "") < start or end and row.get("date", "") > end:
            continue
        if filters and any(str(v).lower() not in str(row.get(k, "")).lower() for k, v in filters.items() if v):
            continue
        out.append({k: v for k, v in row.items() if v not in (None, "")})
    return out


def export(data: list[dict], kind: str, target_stem: Path, title: str = "") -> Path:
    """A NEW .xlsx (openpyxl) or .csv file with the rows; target_stem without suffix, already a free name."""
    columns = KINDS.get(kind) or tuple(sorted({k for row in data for k in row}))
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        target = target_stem.with_suffix(".csv")
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in data:
                writer.writerow({c: row.get(c, "") for c in columns})
        return target
    book = Workbook()
    sheet = book.active
    sheet.title = (kind or "data")[:31]
    start = 1
    if title:
        sheet.cell(row=1, column=1, value=title).font = Font(bold=True)
        start = 3
    for index, column in enumerate(columns, 1):
        sheet.cell(row=start, column=index, value=column).font = Font(bold=True)
    for r, row in enumerate(data, start + 1):
        for c, column in enumerate(columns, 1):
            value = row.get(column, "")
            try:
                value = float(value) if re.fullmatch(r"-?\d+(\.\d+)?", str(value)) else value
            except ValueError:
                pass
            sheet.cell(row=r, column=c, value=value)
    target = target_stem.with_suffix(".xlsx")
    book.save(target)
    return target


def _float(value) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def season_report(folder: Path, start: str, end: str, areas_ha: dict | None = None) -> dict:
    """Totals per crop (and parcel) over the period from the register and the ledger."""
    register = rows(folder, "register", start=start, end=end)
    ledger = rows(folder, "ledger", start=start, end=end)
    groups: dict[str, dict] = {}

    def group(row):
        key = f"{row.get('crop') or '-'} / {row.get('parcel') or '-'}"
        return groups.setdefault(key, {"costs": {}, "revenue": 0.0, "harvest_kg": 0.0, "treatments": 0,
                                       "copper_kg": 0.0, "irrigation_l": 0.0, "area_ha": None})

    for row in register:
        g = group(row)
        if row.get("area_ha"):
            g["area_ha"] = _float(row["area_ha"])
        if row.get("type") == "treatment":
            g["treatments"] += 1
            g["copper_kg"] += _float(row.get("copper_kg"))
        if row.get("type") == "harvest":
            quantity = _float(row.get("total_quantity"))
            unit = str(row.get("unit") or "kg").lower()
            g["harvest_kg"] += quantity * {"kg": 1, "q": 100, "t": 1000}.get(unit, 1)
        if row.get("type") == "irrigation":
            g["irrigation_l"] += _float(row.get("water_l"))
    for row in ledger:
        g = group(row)
        amount = _float(row.get("amount"))
        category = str(row.get("category") or "other").lower()
        if category in ("revenue", "sale", "vendita", "ricavo"):
            g["revenue"] += amount
        else:
            g["costs"][category] = round(g["costs"].get(category, 0.0) + amount, 2)
    report = []
    for key, g in sorted(groups.items()):
        crop, parcel = key.split(" / ")
        area = (areas_ha or {}).get(parcel) or g["area_ha"]
        total_cost = round(sum(g["costs"].values()), 2)
        item = {"crop": crop, "parcel": parcel, "area_ha": area, "costs": g["costs"], "total_cost": total_cost,
                "revenue": round(g["revenue"], 2), "margin": round(g["revenue"] - total_cost, 2),
                "harvest_kg": round(g["harvest_kg"], 1), "treatments": g["treatments"],
                "copper_kg": round(g["copper_kg"], 3), "irrigation_m3": round(g["irrigation_l"] / 1000, 2)}
        if area:
            item["yield_t_ha"] = round(g["harvest_kg"] / 1000 / area, 3)
            item["copper_kg_ha"] = round(g["copper_kg"] / area, 3)
            item["cost_per_ha"] = round(total_cost / area, 2)
        if g["harvest_kg"]:
            item["cost_per_kg"] = round(total_cost / g["harvest_kg"], 3)
        report.append(item)
    return {"period": [start, end], "groups": report, "register_rows": len(register), "ledger_rows": len(ledger)}
