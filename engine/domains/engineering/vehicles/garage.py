"""
The user's vehicles on this computer: <data_dir>/vehicles/<user>/garage.json (one JSON document, written atomically:
a temporary file then a rename). Nothing leaves the computer.

  vehicle      {id, name, kind car | motorcycle, fuel petrol | diesel | lpg | cng | hybrid | electric, make, model,
                year, first_registration YYYY-MM-DD, plate, tyre, odometer [{date, km}], plan [{item, km, months}],
                services [{date, km, items, cost, note}], fuel [{date, km, amount, unit L | kWh | kg, cost, full}],
                deadlines {last_revisione, bollo_expiry, insurance_expiry}}
  plan         the maintenance items with an interval in km and / or months; a new vehicle gets GENERIC intervals
               (to be replaced with the owner's manual: the answer says so), what is due computed from the last
               service of each item and the current odometer
  consumption  full-to-full: the fuel added from one full tank to the next over the distance between them (an EV's
               charges count as "full" when nothing else is said); per fill, per month, the trend (least squares)
  deadlines    the Italian rules as dates: revisione 4 years after the first registration then every 2 years (by the
               end of the month); bollo paid by the end of the month after the expiry (most regions: check yours);
               insurance cover continues 15 days after the expiry (renew by then). An .ics calendar with reminders.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from engine.domains.engineering.vehicles import VehicleError

KINDS = ("car", "motorcycle")
FUELS = ("petrol", "diesel", "lpg", "cng", "hybrid", "electric")
# GENERIC intervals (km, months): a starting point only; the owner's manual / service book always wins
GENERIC_PLAN = {
    "car": [("engine oil and filter", 15000, 12), ("air filter", 30000, 24), ("cabin filter", 15000, 12),
            ("spark plugs", 60000, 48), ("fuel filter", 60000, 48), ("timing belt", 120000, 72),
            ("auxiliary belt", 60000, 48), ("brake fluid", None, 24), ("coolant", 100000, 60),
            ("brake pads and discs check", 20000, 12), ("tyres check and rotation", 10000, 6),
            ("12 V battery check", None, 12)],
    "motorcycle": [("engine oil and filter", 6000, 12), ("air filter", 12000, 24), ("spark plugs", 12000, 24),
                   ("chain clean and lube", 600, 1), ("chain kit", 25000, None), ("brake fluid", None, 24),
                   ("coolant", 24000, 24), ("valve clearance", 24000, None), ("fork oil", 20000, 24),
                   ("tyres check", 3000, 3), ("battery check", None, 12)],
    "electric": [("cabin filter", 15000, 12), ("brake fluid", None, 24), ("coolant", None, 60),
                 ("brake pads and discs check", 20000, 12), ("tyres check and rotation", 10000, 6),
                 ("12 V battery check", None, 12), ("high-voltage battery health check", None, 12)],
}
DIESEL_SKIP = {"spark plugs"}
PETROL_SKIP = {"fuel filter"}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", str(text or "").lower()).strip("-")[:40] or "owner"


def _day(value: Any, field: str = "date") -> date:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}", text):
            return date.fromisoformat(text + "-01")
        return date.fromisoformat(text[:10])
    except ValueError:
        raise VehicleError(f"{field}: a date as YYYY-MM-DD, got {value!r}") from None


def add_months(day: date, months: int) -> date:
    month = day.month - 1 + int(months)
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def end_of_month(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


class GarageStore:
    def __init__(self, data_dir: Path, user_id: str | None = None):
        self.path = Path(data_dir) / "vehicles" / _slug(user_id or "owner") / "garage.json"

    def load(self) -> dict:
        if not self.path.is_file():
            return {"vehicles": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise VehicleError(f"the garage file {self.path} cannot be read ({exc}); it was left as it is") from exc
        data.setdefault("vehicles", {})
        return data

    def save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=".garage-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=1)
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    # -- vehicles ----------------------------------------------------------- #

    def vehicle(self, data: dict, name: str) -> dict:
        vehicles = data["vehicles"]
        key = _slug(name)
        if key in vehicles:
            return vehicles[key]
        matches = [v for v in vehicles.values() if str(name).lower() in str(v.get("name", "")).lower()]
        if len(matches) == 1:
            return matches[0]
        known = ", ".join(v.get("name", k) for k, v in vehicles.items()) or "none yet"
        raise VehicleError(f"no vehicle {name!r} (known: {known}); add it first")

    def add_vehicle(self, info: dict, generic_plan: bool = True) -> dict:
        data = self.load()
        name = str(info.get("name") or "").strip()
        if not name:
            raise VehicleError("a vehicle needs a name (e.g. 'Panda' or 'my motorbike')")
        key = _slug(name)
        if key in data["vehicles"]:
            raise VehicleError(f"a vehicle named {name!r} already exists")
        kind = str(info.get("kind") or "car").lower()
        fuel = str(info.get("fuel") or "petrol").lower()
        if kind not in KINDS or fuel not in FUELS:
            raise VehicleError(f"kind one of {KINDS}, fuel one of {FUELS}")
        vehicle = {"id": key, "name": name, "kind": kind, "fuel": fuel,
                   **{k: info[k] for k in ("make", "model", "year", "plate", "tyre", "engine") if info.get(k)},
                   "odometer": [], "plan": [], "services": [], "fuel_log": [], "deadlines": {}}
        if info.get("first_registration"):
            vehicle["first_registration"] = _day(info["first_registration"], "first_registration").isoformat()
        if info.get("km") is not None:
            vehicle["odometer"].append({"date": date.today().isoformat(), "km": float(info["km"])})
        if generic_plan:
            vehicle["plan"] = generic_items(kind, fuel)
            vehicle["plan_is_generic"] = True
        data["vehicles"][key] = vehicle
        self.save(data)
        return vehicle

    def update(self, name: str, change) -> dict:
        data = self.load()
        vehicle = self.vehicle(data, name)
        change(vehicle)
        self.save(data)
        return vehicle


def generic_items(kind: str, fuel: str) -> list[dict]:
    rows = GENERIC_PLAN["electric" if fuel == "electric" else kind]
    skip = DIESEL_SKIP if fuel == "diesel" else (PETROL_SKIP if fuel in ("petrol", "lpg", "cng", "hybrid") else set())
    return [{"item": item, "km": km, "months": months} for item, km, months in rows if item not in skip]


def odometer(vehicle: dict) -> tuple[float | None, str]:
    """The highest reading known (odometer, services, fuel log) and its date."""
    readings = [(float(r["km"]), str(r.get("date", ""))) for key in ("odometer", "services", "fuel_log")
                for r in vehicle.get(key, []) if r.get("km") is not None]
    if not readings:
        return None, ""
    return max(readings)


def due(vehicle: dict, today: date | None = None, km_margin: float = 0.1, days_margin: int = 30) -> list[dict]:
    """Each plan item: last done, next due (km / date), status overdue | due soon | ok | never recorded."""
    today = today or date.today()
    current, _ = odometer(vehicle)
    rows = []
    for entry in vehicle.get("plan", []):
        item = str(entry["item"]).lower()
        done = [s for s in vehicle.get("services", []) if any(item == str(i).lower() for i in s.get("items", []))]
        last = max(done, key=lambda s: (s.get("date", ""), s.get("km") or 0)) if done else None
        row: dict[str, Any] = {"item": entry["item"], "interval_km": entry.get("km"),
                               "interval_months": entry.get("months")}
        if last is None:
            start_day = _day(vehicle["first_registration"]) if vehicle.get("first_registration") else None
            row["last_done"] = None
            if start_day is None and not entry.get("km"):
                row["status"] = "never recorded"
                rows.append(row)
                continue
            last = {"date": start_day.isoformat() if start_day else "", "km": 0}
            row["based_on"] = "first registration / 0 km (no service recorded)"
        else:
            row["last_done"] = {"date": last.get("date"), "km": last.get("km")}
        status = "ok"
        if entry.get("km") and last.get("km") is not None:
            row["next_km"] = float(last["km"]) + float(entry["km"])
            if current is not None:
                row["km_left"] = round(row["next_km"] - current)
                if row["km_left"] < 0:
                    status = "overdue"
                elif row["km_left"] <= float(entry["km"]) * km_margin:
                    status = "due soon"
        if entry.get("months") and last.get("date"):
            next_day = add_months(_day(last["date"]), int(entry["months"]))
            row["next_date"] = next_day.isoformat()
            if next_day < today:
                status = "overdue"
            elif (next_day - today).days <= days_margin and status != "overdue":
                status = "due soon"
        row["status"] = status if (row.get("next_km") or row.get("next_date")) else "never recorded"
        rows.append(row)
    order = {"overdue": 0, "due soon": 1, "never recorded": 2, "ok": 3}
    rows.sort(key=lambda r: (order[r["status"]], r.get("next_date") or "9999", r.get("km_left") or 1e12))
    return rows


def consumption(vehicle: dict) -> dict:
    """Full-to-full consumption per fill, per month and the trend; cost per km when the costs are known."""
    unit = "kWh" if vehicle.get("fuel") == "electric" else ("kg" if vehicle.get("fuel") == "cng" else "L")
    log = sorted((r for r in vehicle.get("fuel_log", []) if r.get("km") is not None),
                 key=lambda r: (float(r["km"]), r.get("date", "")))
    fills, last_full, added, cost = [], None, 0.0, 0.0
    for row in log:
        if last_full is None:
            if row.get("full", True):
                last_full = row
            continue
        added += float(row.get("amount") or 0)
        cost += float(row.get("cost") or 0)
        if row.get("full", True):
            distance = float(row["km"]) - float(last_full["km"])
            if distance > 0 and added > 0:
                fills.append({"date": row.get("date", ""), "km": float(row["km"]), "distance_km": distance,
                              "amount": round(added, 3), f"{unit}_per_100_km": round(added / distance * 100, 3),
                              **({"cost_per_km": round(cost / distance, 4)} if cost else {})})
            last_full, added, cost = row, 0.0, 0.0
    key = f"{unit}_per_100_km"
    out: dict[str, Any] = {"unit": unit, "fills": fills}
    if not fills:
        out["note"] = "at least two full tanks / charges with the odometer are needed"
        return out
    distance = sum(f["distance_km"] for f in fills)
    amount = sum(f["amount"] for f in fills)
    out["average"] = round(amount / distance * 100, 3)
    out["distance_km"] = round(distance, 1)
    months: dict[str, list[float]] = {}
    for fill in fills:
        months.setdefault(str(fill["date"])[:7], []).append(fill[key])
    out["per_month"] = {m: round(sum(v) / len(v), 3) for m, v in sorted(months.items())}
    if len(fills) >= 3:
        xs = [f["km"] for f in fills]
        ys = [f[key] for f in fills]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
        out["trend_per_10000_km"] = round(slope * 10000, 3)
        out["trend"] = ("rising" if slope * 10000 > 0.05 * my else "falling" if slope * 10000 < -0.05 * my
                        else "steady")
    costs = [f["cost_per_km"] for f in fills if "cost_per_km" in f]
    if costs:
        out["cost_per_km_average"] = round(sum(costs) / len(costs), 4)
    return out


def deadlines(vehicle: dict, today: date | None = None) -> list[dict]:
    """The Italian deadlines as dates (revisione, bollo, insurance), soonest first."""
    today = today or date.today()
    info = vehicle.get("deadlines", {})
    out = []
    if info.get("last_revisione"):
        nxt = end_of_month(add_months(_day(info["last_revisione"], "last_revisione"), 24))
        out.append({"what": "revisione", "due": nxt.isoformat(), "rule": "every 2 years by the end of the month "
                    "of the last one"})
    elif vehicle.get("first_registration"):
        first = _day(vehicle["first_registration"], "first_registration")
        nxt = end_of_month(add_months(first, 48))
        while nxt < today - timedelta(days=31):
            nxt = end_of_month(add_months(nxt, 24))
        out.append({"what": "revisione", "due": nxt.isoformat(), "rule": "first 4 years after the first "
                    "registration, then every 2 years (enter the date of the last one for an exact date)"})
    if info.get("bollo_expiry"):
        expiry = _day(info["bollo_expiry"], "bollo_expiry")
        out.append({"what": "bollo", "due": end_of_month(add_months(expiry, 1)).isoformat(), "expiry":
                    expiry.isoformat(), "rule": "paid by the end of the month after the expiry (most regions; "
                    "check your region's rule)"})
    if info.get("insurance_expiry"):
        expiry = _day(info["insurance_expiry"], "insurance_expiry")
        out.append({"what": "insurance", "due": expiry.isoformat(), "grace_until":
                    (expiry + timedelta(days=15)).isoformat(), "rule": "cover continues 15 days after the expiry: "
                    "renew by then"})
    for row in out:
        days = (_day(row["due"]) - today).days
        row["days_left"] = days
        row["status"] = "overdue" if days < 0 else ("within 30 days" if days <= 30 else "ok")
    out.sort(key=lambda r: r["due"])
    return out


def calendar_events(vehicle: dict, rows: list[dict], alarm_days: int = 14) -> list[dict]:
    """All-day events for engine/formats/pim/ics.write_calendar, with an alarm `alarm_days` before."""
    events = []
    for row in rows:
        when = row.get("due") or row.get("next_date")
        if not when:
            continue
        title = f"{vehicle.get('name', 'vehicle')}: {row.get('what') or row.get('item')}"
        events.append({"summary": title, "start": str(when), "description": row.get("rule") or "maintenance plan",
                       "alarm_minutes": alarm_days * 24 * 60, "categories": ["vehicle"]})
    return events
