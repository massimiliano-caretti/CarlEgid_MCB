"""
Quantities, costs and site schedule:

  bill_of_quantities   COMPUTO METRICO ESTIMATIVO: items with measurement lines (equal parts x length x width x
                       height, negative parts for deductions), quantities rounded to 2 decimals, amounts to the cent,
                       subtotals by category, safety costs (not subject to the discount), discount (ribasso), VAT
  progress             SAL / certificate of payment: works done to date at contract prices, discount, safety
                       costs in proportion, 0.5 % retention, previous certificates deducted
  schedule             CPM (critical path method): earliest / latest start and finish, total float, critical tasks,
                       dates on calendar or working days (Monday-Friday)
  ms_project_xml       the schedule as Microsoft Project XML (read by ProjectLibre, GanttProject, MS Project)

Prices come from the regional price list the user gives (prezzario regionale) or from the user: CarlEgid never
invents a unit price.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Sequence
from xml.sax.saxutils import escape

from engine.domains.engineering.architecture import ArchitectureError


def _money(value: float | Decimal, places: str = "0.01") -> Decimal:
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _measure(line: dict) -> Decimal:
    if line.get("quantity") is not None:
        return Decimal(str(line["quantity"]))
    value = Decimal(str(line.get("parts", 1)))
    dims = [line.get(k) for k in ("length", "width", "height", "weight")]
    if all(d is None for d in dims):
        raise ArchitectureError(f"measurement line {line.get('label') or ''}: give dimensions or a quantity")
    for d in dims:
        if d is not None:
            value *= Decimal(str(d))
    return value


def bill_of_quantities(items: Sequence[dict], safety_costs: float = 0.0, discount_pct: float = 0.0,
                       vat_pct: float | None = None, title: str = "") -> dict:
    """items [{code, description, unit, price, category?, quantity | measures [{label, parts, length, width,
    height, weight, quantity}]}]; safety_costs: amount of the safety costs (oneri della sicurezza)."""
    rows, categories = [], {}
    for item in items:
        if item.get("price") is None:
            raise ArchitectureError(f"item {item.get('code') or item.get('description')}: no unit price (take it "
                                    "from the regional price list or ask the user)")
        price = Decimal(str(item["price"]))
        if item.get("measures"):
            quantity = sum((_measure(m) for m in item["measures"]), Decimal(0))
        elif item.get("quantity") is not None:
            quantity = Decimal(str(item["quantity"]))
        else:
            raise ArchitectureError(f"item {item.get('code') or ''}: give the measures or the quantity")
        quantity = _money(quantity)
        amount = _money(quantity * price)
        category = str(item.get("category") or "works")
        categories[category] = categories.get(category, Decimal(0)) + amount
        rows.append({"code": str(item.get("code") or ""), "description": str(item.get("description") or ""),
                     "unit": str(item.get("unit") or ""), "quantity": float(quantity), "price": float(price),
                     "amount": float(amount), "category": category,
                     "measures": len(item.get("measures") or [])})
    works = sum(categories.values(), Decimal(0))
    discount = _money(works * Decimal(str(discount_pct)) / 100)
    safety = _money(safety_costs)
    contract = works - discount + safety
    out: dict[str, Any] = {"title": title, "items": rows, "categories": {k: float(v) for k, v in categories.items()},
                           "works_total": float(works), "discount_pct": discount_pct, "discount": float(discount),
                           "safety_costs_not_discounted": float(safety), "net_total": float(contract)}
    if vat_pct is not None:
        vat = _money(contract * Decimal(str(vat_pct)) / 100)
        out.update({"vat_pct": vat_pct, "vat": float(vat), "total_with_vat": float(contract + vat)})
    independent = sum(_money(Decimal(str(r["quantity"])) * Decimal(str(r["price"]))) for r in rows)
    out["check"] = {"method": "Σ quantity x price item by item = Σ of the categories", "agrees": independent == works}
    out["note"] = ("prices of the price list given by the user; a computo for a public contract follows the "
                   "regional price list in force and D.Lgs 36/2023")
    return out


def progress(items: Sequence[dict], discount_pct: float = 0.0, safety_costs: float = 0.0,
             contract_works: float | None = None, previous: float = 0.0, retention_pct: float = 0.5,
             number: int = 1) -> dict:
    """SAL: items [{code, price, done (quantity to date)}]; safety costs paid in proportion to the works done."""
    done = Decimal(0)
    rows = []
    for item in items:
        quantity = _money(Decimal(str(item["done"])))
        amount = _money(quantity * Decimal(str(item["price"])))
        done += amount
        rows.append({"code": str(item.get("code") or ""), "quantity_to_date": float(quantity),
                     "amount_to_date": float(amount)})
    discount = _money(done * Decimal(str(discount_pct)) / 100)
    net = done - discount
    safety = Decimal(0)
    if safety_costs and contract_works:
        safety = _money(Decimal(str(safety_costs)) * done / Decimal(str(contract_works)))
    gross = net + safety
    retention = _money(gross * Decimal(str(retention_pct)) / 100)
    payable = gross - retention - _money(previous)
    out = {"SAL": number, "items": rows, "works_to_date": float(done), "discount": float(discount),
           "net_works_to_date": float(net), "safety_costs_to_date": float(safety), "gross_to_date": float(gross),
           "retention": float(retention), "retention_pct": retention_pct, "previous_certificates": float(previous),
           "certificate_amount": float(payable),
           "check": {"method": "gross - retention - previous = certificate", "agrees":
                     gross - retention - _money(previous) == payable},
           "norm": "D.Lgs 36/2023 art. 11 c. 6 (0.50 % retention on the progressive net amount), Annex II.14 "
                   "(works accounting, SAL)",
           "note": "the works director signs the SAL; the RUP issues the certificate of payment"}
    if payable < 0:
        out["warning"] = "the certificate is negative: check the previous payments"
    return out


def _add_days(start: dt.date, days: int, working: bool) -> dt.date:
    if not working:
        return start + dt.timedelta(days=days)
    current, left = start, days
    while current.weekday() >= 5:
        current += dt.timedelta(days=1)
    while left > 0:
        current += dt.timedelta(days=1)
        if current.weekday() < 5:
            left -= 1
    return current


def schedule(tasks: Sequence[dict], start_date: str | None = None, working_days: bool = True) -> dict:
    """tasks [{id, name, duration (days), after [ids], lag?}]: CPM with finish-to-start links."""
    by_id: dict[str, dict] = {}
    for task in tasks:
        key = str(task["id"])
        if key in by_id:
            raise ArchitectureError(f"duplicate task id {key}")
        duration = float(task.get("duration", 0))
        if duration < 0:
            raise ArchitectureError(f"task {key}: negative duration")
        by_id[key] = {"id": key, "name": str(task.get("name") or key), "duration": duration,
                      "after": [str(a) for a in task.get("after") or []], "lag": float(task.get("lag", 0))}
    for task in by_id.values():
        for a in task["after"]:
            if a not in by_id:
                raise ArchitectureError(f"task {task['id']}: unknown predecessor {a}")
    order, state = [], {}

    def visit(key: str, path: tuple) -> None:
        if state.get(key) == 2:
            return
        if state.get(key) == 1:
            raise ArchitectureError("circular dependency: " + " -> ".join((*path, key)))
        state[key] = 1
        for a in by_id[key]["after"]:
            visit(a, (*path, key))
        state[key] = 2
        order.append(key)

    for key in by_id:
        visit(key, ())
    for key in order:
        t = by_id[key]
        t["ES"] = max((by_id[a]["EF"] + t["lag"] for a in t["after"]), default=0.0)
        t["EF"] = t["ES"] + t["duration"]
    finish = max(t["EF"] for t in by_id.values())
    successors: dict[str, list[str]] = {k: [] for k in by_id}
    for t in by_id.values():
        for a in t["after"]:
            successors[a].append(t["id"])
    for key in reversed(order):
        t = by_id[key]
        t["LF"] = min((by_id[s]["LS"] - by_id[s]["lag"] for s in successors[key]), default=finish)
        t["LS"] = t["LF"] - t["duration"]
        t["float"] = t["LS"] - t["ES"]
    critical = [k for k in order if abs(by_id[k]["float"]) < 1e-9]
    start = dt.date.fromisoformat(start_date) if start_date else None
    rows = []
    for key in order:
        t = by_id[key]
        row = {k: t[k] for k in ("id", "name", "duration", "after", "lag", "ES", "EF", "LS", "LF", "float")}
        row["critical"] = key in critical
        if start:
            row["start"] = _add_days(start, int(round(t["ES"])), working_days).isoformat()
            row["finish"] = _add_days(start, max(int(round(t["EF"])) - 1, int(round(t["ES"]))),
                                      working_days).isoformat()
        rows.append(row)
    out: dict[str, Any] = {"duration_days": finish, "critical_path": critical, "tasks": rows,
                           "days": "working days (Mon-Fri)" if working_days else "calendar days",
                           "check": {"method": "the critical tasks chain from 0 to the project end", "agrees":
                                     any(by_id[k]["EF"] == finish for k in critical)
                                     and any(by_id[k]["ES"] == 0 for k in critical)}}
    if start:
        out["start_date"] = start.isoformat()
        out["finish_date"] = _add_days(start, max(int(round(finish)) - 1, 0), working_days).isoformat()
    out["note"] = "holidays and weather days are not excluded: add them as lags or longer durations"
    return out


def ms_project_xml(plan: dict, name: str = "Schedule", start_date: str | None = None) -> str:
    """Microsoft Project XML of a schedule() result (finish-to-start links, durations in 8-hour days)."""
    start = dt.date.fromisoformat(start_date or plan.get("start_date") or dt.date.today().isoformat())
    uid = {t["id"]: i + 1 for i, t in enumerate(plan["tasks"])}
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
             '<Project xmlns="http://schemas.microsoft.com/project">',
             f"  <Name>{escape(name)}</Name>", f"  <Title>{escape(name)}</Title>",
             f"  <StartDate>{start.isoformat()}T08:00:00</StartDate>", "  <ScheduleFromStart>1</ScheduleFromStart>",
             "  <MinutesPerDay>480</MinutesPerDay>", "  <Tasks>"]
    working = plan.get("days", "").startswith("working")
    for t in plan["tasks"]:
        first = _add_days(start, int(round(t["ES"])), working)
        last = _add_days(start, max(int(round(t["EF"])) - 1, int(round(t["ES"]))), working)
        hours = int(round(t["duration"] * 8))
        lines += ["    <Task>", f"      <UID>{uid[t['id']]}</UID>", f"      <ID>{uid[t['id']]}</ID>",
                  f"      <Name>{escape(t['name'])}</Name>",
                  f"      <Start>{first.isoformat()}T08:00:00</Start>",
                  f"      <Finish>{last.isoformat()}T17:00:00</Finish>",
                  f"      <Duration>PT{hours}H0M0S</Duration>", "      <DurationFormat>7</DurationFormat>",
                  f"      <Milestone>{1 if t['duration'] == 0 else 0}</Milestone>",
                  f"      <Critical>{1 if t.get('critical') else 0}</Critical>"]
        lag = float(t.get("lag") or 0.0)
        for a in t["after"]:
            lines += ["      <PredecessorLink>", f"        <PredecessorUID>{uid[a]}</PredecessorUID>",
                      "        <Type>1</Type>"]
            if lag:
                # LinkLag in tenths of a minute, LagFormat 7 = days (8-hour working days)
                lines += [f"        <LinkLag>{int(round(lag * 480 * 10))}</LinkLag>", "        <LagFormat>7</LagFormat>"]
            lines.append("      </PredecessorLink>")
        lines.append("    </Task>")
    lines += ["  </Tasks>", "</Project>", ""]
    return "\n".join(lines)
