"""
KPI tables from the exports of shops, ad platforms and web analytics (CSV / TSV, Excel .xlsx, OpenDocument .ods).

Reading: the raw rows of the file (csv with the delimiter sniffed, openpyxl, a small ODS reader on the safe zip
and XML helpers of engine/knowledge/format_safety); the header is the first row with three or more cells that look
like a header (Google Ads puts a title and a date range above it); "Total ..." summary rows are skipped.

Columns: matched by name against the usual headers in English and Italian (Shopify, WooCommerce, Google Ads, Meta
Ads, GA4, generic) -> date, campaign, channel, impressions, clicks, cost, conversions, revenue, orders, customer,
sessions, users; the caller can map them explicitly ({"cost": "Spesa totale"}). A Shopify orders export has one row
per order LINE: orders are counted once (by "Name"), the total taken from the order's first row, refunded / voided
orders kept out of the revenue and reported.

KPIs (only when both terms exist; never invented): CTR, CPC, CPM, conversion rate, CPA, ROAS, AOV, revenue per
session, repeat-customer rate; grouped by month (dates parsed column-wide, day-first unless the data say otherwise),
by campaign / channel or by any column. dashboard_html() is an offline page (inline SVG bars, light / dark).
"""

from __future__ import annotations

import csv
import html
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

from engine.domains.professional.business import BusinessError, number, ratio

MAX_ROWS = 200_000
MAX_GROUPS = 500
MAX_ODS_REPEAT = 1000                  # repeated empty cells / rows in ODS files are capped (they can say "1048576")
SUFFIXES = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".ods")

ORDER_ID_ALIASES = ("order id", "id ordine", "order number", "numero ordine")
FIELDS = ("date", "campaign", "channel", "impressions", "clicks", "cost", "conversions", "revenue", "orders",
          "customer", "sessions", "users")
NUMERIC = ("impressions", "clicks", "cost", "conversions", "revenue", "orders", "sessions", "users")
ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("date", "day", "giorno", "data", "created at", "order date", "data ordine", "data dell'ordine",
             "reporting starts", "inizio report", "month", "mese", "date created", "paid at"),
    "campaign": ("campaign", "campaign name", "campagna", "nome campagna", "nome della campagna"),
    "channel": ("channel", "canale", "session source / medium", "source / medium", "sessione sorgente / mezzo",
                "sorgente / mezzo", "session default channel group", "default channel group",
                "gruppo di canali predefinito della sessione", "source", "sorgente", "network", "rete"),
    "impressions": ("impressions", "impr.", "impr", "impressioni", "impression"),
    "clicks": ("clicks", "clic", "link clicks", "clic sul link", "clicks (all)", "clic (tutti)"),
    "cost": ("cost", "costo", "spend", "spesa", "amount spent", "importo speso", "cost (converted currency)"),
    "conversions": ("conversions", "conversioni", "results", "risultati", "purchases", "acquisti", "key events",
                    "eventi chiave", "conv.", "all conv."),
    "revenue": ("conv. value", "conversion value", "total conversion value", "valore conv.", "valore conversione",
                "purchases conversion value", "valore di conversione degli acquisti", "total revenue",
                "entrate totali", "revenue", "ricavi", "fatturato", "total sales", "vendite totali", "sales",
                "vendite", "order total", "totale ordine", "total", "totale"),
    "orders": ("orders", "ordini", "transactions", "transazioni", "order id", "id ordine", "order number",
               "numero ordine"),
    "customer": ("email", "customer email", "e-mail", "customer", "cliente", "customer id", "id cliente",
                 "billing email", "email di fatturazione"),
    "sessions": ("sessions", "sessioni"),
    "users": ("users", "utenti", "total users", "utenti totali", "active users", "utenti attivi"),
}
PREFIXES = {"cost": ("amount spent", "importo speso", "cost (", "costo ("), "revenue": ("purchases conversion value",)}
SHOPIFY_MARKS = {"name", "financial status", "lineitem name"}
EXCLUDED_STATUSES = {"refunded", "voided", "rimborsato", "annullato"}
TOTAL_ROW = re.compile(r"^\s*(total|totale|totals|totali|grand total)\b", re.IGNORECASE)
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%Y%m%d")


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _ods_rows(path: Path, sheet: str | None) -> tuple[list[list], list[str]]:
    from engine.formats.common.safety import SafeZip

    table_ns = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    office_ns = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    text_ns = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    with SafeZip(path) as archive:
        root = archive.xml("content.xml")
    tables = root.findall(f".//{{{table_ns}}}table")
    if not tables:
        raise BusinessError(f"{path.name}: no sheet found")
    names = [t.get(f"{{{table_ns}}}name") or f"Sheet{i + 1}" for i, t in enumerate(tables)]
    chosen = tables[names.index(sheet)] if sheet in names else tables[0]
    rows: list[list] = []
    for row in chosen.iter(f"{{{table_ns}}}table-row"):
        cells: list = []
        for cell in row:
            if not cell.tag.endswith("table-cell") and not cell.tag.endswith("covered-table-cell"):
                continue
            kind = cell.get(f"{{{office_ns}}}value-type")
            if kind in ("float", "percentage", "currency"):
                value = cell.get(f"{{{office_ns}}}value")
            elif kind == "date":
                value = cell.get(f"{{{office_ns}}}date-value")
            else:
                value = "\n".join("".join(p.itertext()) for p in cell.findall(f"{{{text_ns}}}p"))
            repeat = min(int(cell.get(f"{{{table_ns}}}number-columns-repeated") or 1), MAX_ODS_REPEAT)
            cells.extend([value] * repeat)
        while cells and cells[-1] in (None, ""):
            cells.pop()
        repeat = min(int(row.get(f"{{{table_ns}}}number-rows-repeated") or 1), MAX_ODS_REPEAT)
        if not cells:
            rows.extend([[]] * min(repeat, 2))
            continue
        rows.extend([cells] * repeat)
        if len(rows) > MAX_ROWS:
            break
    return rows, names


def read_rows(path: Path, sheet: str | None = None) -> tuple[list[list], list[str]]:
    """The raw rows of a table file and its sheet names ([] for text files)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise BusinessError(f"{path.name}: not a table file ({', '.join(SUFFIXES)})")
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except (zipfile.BadZipFile, KeyError, OSError, ValueError, NotImplementedError) as exc:   # not a workbook
            raise BusinessError(f"{path.name}: not a readable workbook ({exc})") from None
        try:
            names = workbook.sheetnames
            chosen = sheet if sheet in names else names[0]
            rows = []
            for row in workbook[chosen].iter_rows(values_only=True):
                rows.append(list(row))
                if len(rows) > MAX_ROWS:
                    break
        finally:
            workbook.close()
        return rows, names
    if suffix == ".ods":
        return _ods_rows(path, sheet)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if suffix == ".tsv" else csv.excel
    rows = []
    try:
        for row in csv.reader(text.splitlines(), dialect):
            rows.append(row)
            if len(rows) > MAX_ROWS:
                break
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise BusinessError(f"{path.name}: unreadable table ({exc})") from None
    return rows, []


def _norm(name) -> str:
    text = re.sub(r"\s+", " ", str(name or "").strip().lower())
    return re.sub(r"\s*\((?:eur|usd|gbp|chf|€|\$)\)$", "", text)


def _header_index(rows: list[list]) -> int:
    known = {alias for aliases in ALIASES.values() for alias in aliases} | SHOPIFY_MARKS
    for index, row in enumerate(rows[:30]):
        cells = [_norm(c) for c in row if c not in (None, "")]
        if len(cells) >= 3 and (any(c in known for c in cells) or all(not _looks_numeric(c) for c in cells)):
            return index
    return 0


def _looks_numeric(text: str) -> bool:
    try:
        number(text)
        return True
    except BusinessError:
        return False


def map_columns(header: list[str], explicit: dict | None = None) -> dict[str, int]:
    """field -> column index: the explicit mapping first, then the aliases (exact name, then the known prefixes)."""
    names = [_norm(h) for h in header]
    mapping: dict[str, int] = {}
    for field_name, column in (explicit or {}).items():
        if field_name not in FIELDS:
            raise BusinessError(f"columns: unknown field {field_name!r} (fields: {', '.join(FIELDS)})")
        wanted = _norm(column)
        if wanted not in names:
            raise BusinessError(f"columns: no column named {column!r}; the columns are: {', '.join(header[:40])}")
        mapping[field_name] = names.index(wanted)
    used = set(mapping.values())
    for field_name in FIELDS:
        if field_name in mapping:
            continue
        for alias in ALIASES[field_name]:
            if alias in names and names.index(alias) not in used:
                mapping[field_name] = names.index(alias)
                used.add(mapping[field_name])
                break
        else:
            for index, name in enumerate(names):
                if index not in used and any(name.startswith(p) for p in PREFIXES.get(field_name, ())):
                    mapping[field_name] = index
                    used.add(index)
                    break
    return mapping


def detect_source(header: list[str]) -> str:
    names = {_norm(h) for h in header}
    if SHOPIFY_MARKS <= names:
        return "shopify_orders"
    if {"impr.", "conv. value"} & names or ("impr." in names and "cost" in names):
        return "google_ads"
    if any(n.startswith("amount spent") or n.startswith("importo speso") for n in names) or "reporting starts" in names:
        return "meta_ads"
    if "sessions" in names or "sessioni" in names or "key events" in names or "eventi chiave" in names:
        return "ga4"
    if "order number" in names or "order total" in names:
        return "woocommerce_orders"
    return "generic"


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #

def _day_first(values: list) -> bool:
    """Column-wide: a first part above 12 means day-first, a second part above 12 month-first; default day-first."""
    for value in values:
        match = re.match(r"^\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", str(value or ""))
        if match:
            first, second = int(match.group(1)), int(match.group(2))
            if first > 12:
                return True
            if second > 12:
                return False
    return True


def parse_date(value, day_first: bool = True) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    match = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", text)
    if match:
        a, b, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        year += 2000 if year < 100 else 0
        day, month = (a, b) if day_first else (b, a)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    match = re.match(r"^(\d{4})-(\d{2})$", text)
    if match:
        return date(int(match.group(1)), int(match.group(2)), 1)
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(text[:30], pattern).date()
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------- #
# KPIs
# --------------------------------------------------------------------------- #

def _kpis(sums: dict, customers: dict | None = None) -> dict:
    result = {key: round(sums[key], 2) for key in NUMERIC if key in sums}
    get = sums.get
    if "impressions" in sums and "clicks" in sums:
        value = ratio(get("clicks"), get("impressions"), 6)
        result["ctr_pct"] = round(value * 100, 2) if value is not None else None
    if "cost" in sums:
        if "clicks" in sums:
            result["cpc"] = ratio(get("cost"), get("clicks"), 2)
        if "impressions" in sums:
            value = ratio(get("cost"), get("impressions"), 8)
            result["cpm"] = round(value * 1000, 2) if value is not None else None
        if "conversions" in sums:
            result["cpa"] = ratio(get("cost"), get("conversions"), 2)
        if "revenue" in sums:
            result["roas"] = ratio(get("revenue"), get("cost"), 2)
    if "conversions" in sums:
        base = "sessions" if "sessions" in sums else "clicks" if "clicks" in sums else ""
        if base:
            value = ratio(get("conversions"), get(base), 6)
            result["conversion_rate_pct"] = round(value * 100, 2) if value is not None else None
            result["conversion_rate_base"] = base
    if "orders" in sums and "revenue" in sums:
        result["aov"] = ratio(get("revenue"), get("orders"), 2)
    if "sessions" in sums and "revenue" in sums:
        result["revenue_per_session"] = ratio(get("revenue"), get("sessions"), 2)
    if customers:
        repeat = sum(1 for count in customers.values() if count > 1)
        result["customers"] = len(customers)
        result["repeat_customers"] = repeat
        result["repeat_customer_rate_pct"] = round(repeat / len(customers) * 100, 2)
    return result


def analyse(path: Path, columns: dict | None = None, group_by: str = "", sheet: str | None = None) -> dict:
    """The KPIs of one export (totals, and per group when group_by is month / campaign / channel / a column)."""
    rows, sheets = read_rows(Path(path), sheet)
    rows = [r for r in rows if r and any(c not in (None, "") for c in r)]
    if not rows:
        raise BusinessError(f"{Path(path).name}: the file is empty")
    start = _header_index(rows)
    header = [str(c if c is not None else "").strip() for c in rows[start]]
    body = rows[start + 1:]
    mapping = map_columns(header, columns)
    source = detect_source(header)
    numeric = [f for f in NUMERIC if f in mapping]
    if not numeric and source != "shopify_orders":
        raise BusinessError("no known measure column (impressions, clicks, cost, conversions, revenue, orders, "
                            f"sessions, users); the columns are: {', '.join(header[:40])}. Map them with columns")
    group_index = None
    group_field = (group_by or "").strip()
    if group_field and group_field != "month":
        if group_field in mapping:
            group_index = mapping[group_field]
        elif _norm(group_field) in [_norm(h) for h in header]:
            group_index = [_norm(h) for h in header].index(_norm(group_field))
        else:
            raise BusinessError(f"group_by {group_by!r}: not a field or column; the columns are: {', '.join(header[:40])}")
    if group_field == "month" and "date" not in mapping:
        raise BusinessError("group_by month needs a date column (map it with columns {\"date\": \"...\"})")
    day_first = _day_first([r[mapping["date"]] for r in body[:500] if len(r) > mapping["date"]]) if "date" in mapping else True
    shopify = source == "shopify_orders"
    header_norm = [_norm(h) for h in header]
    order_col = header_norm.index("name") if shopify else None
    status_col = header_norm.index("financial status") if shopify else None
    if shopify:
        mapping.setdefault("revenue", header_norm.index("total") if "total" in header_norm else -1)
        if mapping["revenue"] < 0:
            raise BusinessError("Shopify export without the Total column")
    totals: dict[str, float] = {}
    groups: dict[str, dict[str, float]] = {}
    customers_all: dict[str, int] = {}
    customers_by: dict[str, dict[str, int]] = {}
    seen_orders: set[str] = set()
    # an order NUMBER column counts the distinct orders, never their ids summed (1001+1002+1003 "orders": review
    # 2026-10-29)
    id_orders = not shopify and "orders" in mapping and header_norm[mapping["orders"]] in ORDER_ID_ALIASES
    counted_ids: set[str] = set()
    if id_orders:
        numeric = [f for f in numeric if f != "orders"]
    excluded: dict[str, int] = {}
    skipped, bad_cells, undated = 0, 0, 0

    def cell(row: list, index: int):
        return row[index] if 0 <= index < len(row) else None

    for row in body:
        first = next((str(c) for c in row if c not in (None, "")), "")
        if TOTAL_ROW.match(first) or first.startswith("--"):
            skipped += 1
            continue
        if shopify:
            order = str(cell(row, order_col) or "").strip()
            if not order or order in seen_orders:
                continue                                # a further line of an order already counted
            seen_orders.add(order)
            status = str(cell(row, status_col) or "").strip().lower()
            if status in EXCLUDED_STATUSES:
                excluded[status] = excluded.get(status, 0) + 1
                continue
        key = None
        if group_field == "month":
            day = parse_date(cell(row, mapping["date"]), day_first)
            if day is None:
                undated += 1
                continue
            key = f"{day.year:04d}-{day.month:02d}"
        elif group_index is not None:
            key = str(cell(row, group_index) or "(empty)").strip()[:120]
        values: dict[str, float] = {}
        for field_name in numeric:
            raw = cell(row, mapping[field_name])
            try:
                values[field_name] = number(raw, field_name, default=0.0)
            except BusinessError:
                bad_cells += 1
                values[field_name] = 0.0
        if id_orders:
            order = str(cell(row, mapping["orders"]) or "").strip()
            values["orders"] = 1.0 if order and order not in counted_ids else 0.0
            counted_ids.add(order)
        if shopify:
            try:
                values["revenue"] = number(cell(row, mapping["revenue"]), "revenue", default=0.0)
            except BusinessError:
                bad_cells += 1
                values["revenue"] = 0.0
            values["orders"] = 1.0
        for field_name, value in values.items():
            totals[field_name] = totals.get(field_name, 0.0) + value
            if key is not None:
                groups.setdefault(key, {}).setdefault(field_name, 0.0)
                groups[key][field_name] += value
        if "customer" in mapping:
            who = str(cell(row, mapping["customer"]) or "").strip().lower()
            if who:
                customers_all[who] = customers_all.get(who, 0) + 1
                if key is not None:
                    bucket = customers_by.setdefault(key, {})
                    bucket[who] = bucket.get(who, 0) + 1
    if len(groups) > MAX_GROUPS:
        raise BusinessError(f"group_by {group_by!r} gives {len(groups)} groups (at most {MAX_GROUPS})")
    ordered = sorted(groups) if group_field == "month" else sorted(groups, key=lambda k: -groups[k].get(
        "revenue", groups[k].get("cost", 0.0)))
    notes = []
    if shopify:
        notes.append(f"Shopify orders export: {len(seen_orders)} orders counted once each (one row per order line)")
    if excluded:
        notes.append("kept out of the revenue: " + ", ".join(f"{n} {s}" for s, n in sorted(excluded.items())))
    if skipped:
        notes.append(f"{skipped} summary rows (Total ...) skipped")
    if bad_cells:
        notes.append(f"{bad_cells} cells were not numbers and counted as 0")
    if undated:
        notes.append(f"{undated} rows without a readable date left out of the months")
    return {
        "file": Path(path).name, "source": source, "sheet": sheet or (sheets[0] if sheets else None),
        "header_row": start + 1, "rows": len(body),
        "columns_used": {f: header[i] for f, i in mapping.items() if 0 <= i < len(header)},
        "date_order": ("day-first" if day_first else "month-first") if "date" in mapping else None,
        "totals": _kpis(totals, customers_all if "customer" in mapping else None),
        "group_by": group_field or None,
        "groups": [{"key": k, **_kpis(groups[k], customers_by.get(k) if "customer" in mapping else None)}
                   for k in ordered],
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# Outputs
# --------------------------------------------------------------------------- #

def group_table(result: dict) -> tuple[list[str], list[list]]:
    """The groups (or the totals alone) as a header and rows, for CSV / XLSX."""
    rows = result["groups"] or [{"key": "total", **result["totals"]}]
    columns = ["key"] + [c for c in dict.fromkeys(k for r in rows for k in r if k != "key")]
    return columns, [[r.get(c, "") if r.get(c) is not None else "" for c in columns] for r in rows]


def dashboard_html(result: dict, title: str = "", metric: str = "") -> str:
    """A self-contained page (no network): KPI tiles, an SVG bar chart of one metric per group, the table."""
    esc = html.escape
    title = title or f"KPI — {result['file']}"
    totals = result["totals"]
    tiles = "".join(f'<div class="tile"><span>{esc(k)}</span><b>{esc(_fmt(v))}</b></div>'
                    for k, v in totals.items() if v is not None and k != "conversion_rate_base")
    columns, rows = group_table(result)
    metric = metric if metric in columns else next((m for m in ("revenue", "cost", "conversions", "clicks", "orders",
                                                                "sessions") if m in columns), "")
    chart = ""
    if result["groups"] and metric:
        values = [(str(r[0]), float(r[columns.index(metric)] or 0)) for r in rows][:60]
        top = max((v for _, v in values), default=0) or 1
        bar_h, gap, label_w, width = 18, 6, 160, 640
        height = len(values) * (bar_h + gap) + 10
        bars = []
        for i, (label, value) in enumerate(values):
            y = 5 + i * (bar_h + gap)
            w = max(0.0, value / top * (width - label_w - 90))
            bars.append(f'<text x="{label_w - 6}" y="{y + 13}" text-anchor="end">{esc(label[:24])}</text>'
                        f'<rect x="{label_w}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="3"></rect>'
                        f'<text x="{label_w + w + 6:.1f}" y="{y + 13}">{esc(_fmt(value))}</text>')
        chart = (f'<h2>{esc(metric)} by {esc(str(result["group_by"]))}</h2><svg viewBox="0 0 {width} {height}" '
                 f'role="img" aria-label="{esc(metric)}">{"".join(bars)}</svg>')
    head = "".join(f"<th>{esc(c)}</th>" for c in columns)
    body = "".join("<tr>" + "".join(f"<td>{esc(_fmt(v))}</td>" for v in r) + "</tr>" for r in rows)
    notes = "".join(f"<li>{esc(n)}</li>" for n in result["notes"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<style>
:root {{ --bg: #ffffff; --fg: #1d232b; --muted: #5d6875; --card: #f3f5f8; --bar: #2f6fb3; --line: #d8dde4; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #15191e; --fg: #e8ecf1; --muted: #a1abb8; --card: #20262d;
  --bar: #6aa6e8; --line: #343c46; }} }}
body {{ background: var(--bg); color: var(--fg); font: 15px/1.45 system-ui, sans-serif; margin: 0; padding: 16px; }}
main {{ max-width: 1000px; margin: 0 auto; }}
.tiles {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }}
.tile {{ background: var(--card); border-radius: 8px; padding: 10px 12px; }}
.tile span {{ display: block; color: var(--muted); font-size: 12px; }} .tile b {{ font-size: 20px; }}
svg {{ width: 100%; height: auto; }} svg rect {{ fill: var(--bar); }} svg text {{ fill: var(--fg); font-size: 12px; }}
.scroll {{ overflow-x: auto; }} table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border-bottom: 1px solid var(--line); padding: 5px 8px; text-align: right; white-space: nowrap; }}
th:first-child, td:first-child {{ text-align: left; }} small, li {{ color: var(--muted); }}
</style></head><body><main>
<h1>{esc(title)}</h1>
<p><small>Source: {esc(result['file'])} ({esc(result['source'])}), {result['rows']} rows. Computed by CarlEgid.</small></p>
<div class="tiles">{tiles}</div>
{chart}
<h2>Table</h2><div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>
<ul>{notes}</ul>
</main></body></html>
"""


def _fmt(value) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)
