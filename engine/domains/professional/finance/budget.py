"""
Household budget from bank files: movements, spending categories, recurring payments, anomalies, monthly totals.

Sources (load_movements):
  - the bank formats of engine/formats/finance/bank (CBI, camt.052/053/054, MT940, OFX, QIF): read by that module;
  - bank exports as CSV / TSV / XLSX: the header row is found in the first rows, its columns are mapped by a bank
    PROFILE (exact column names of a known export) or else by SYNONYMS (Italian and English names of date, amount,
    debit / credit, description, counterparty, currency); `columns` given by the user wins over both.
    Amounts in either convention ("1.234,56" / "1,234.56"); dates ISO, day-first (dd/mm/yyyy, dd.mm.yy) or
    month-first when date_order="mdy".

Categories: the user's rules first ({category: [words]}), then CATEGORY_RULES (merchant and keyword lists, whole
words, case-insensitive), then the bank's own category column, else "other". Every number is computed here.
"""

from __future__ import annotations

import csv
import io
import re
import statistics
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from engine.formats.finance.common import parse_amount
from engine.domains.professional.finance import PersonalFinanceError

MAX_HEADER_SCAN = 40
TABLE_SUFFIXES = (".csv", ".tsv", ".txt", ".xlsx", ".xlsm")


@dataclass
class Entry:
    """One movement of the budget: signed amount (money in > 0, out < 0)."""
    date: str
    amount: float
    description: str = ""
    counterparty: str = ""
    currency: str = ""
    bank_category: str = ""
    category: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return f"{self.counterparty} {self.description}".strip()


# --------------------------------------------------------------------------- #
# Column profiles of bank exports
# --------------------------------------------------------------------------- #

# Exact headers of known exports (lower-case). A profile is chosen when all its `needs` columns are present.
PROFILES = {
    "revolut": {"needs": ("completed date", "description", "amount", "state"),
                "date": "completed date", "amount": "amount", "description": "description", "currency": "currency",
                "fee": "fee", "state": "state"},
    "n26": {"needs": ("booking date", "partner name", "amount (eur)"), "date": "booking date",
            "amount": "amount (eur)", "counterparty": "partner name", "description": "payment reference"},
    "n26_legacy": {"needs": ("date", "payee", "amount (eur)"), "date": "date", "amount": "amount (eur)",
                   "counterparty": "payee", "description": "payment reference"},
    "intesa_sanpaolo": {"needs": ("data", "operazione", "dettagli", "importo"), "date": "data",
                        "amount": "importo", "description": "operazione", "counterparty": "dettagli",
                        "bank_category": "categoria"},
    "paypal": {"needs": ("date", "name", "gross", "currency"), "date": "date", "amount": "gross",
               "counterparty": "name", "description": "type", "currency": "currency", "state": "status"},
}
SYNONYMS = {
    "date": ("data contabile", "data operazione", "data contabilizzazione", "data registrazione", "data movimento",
             "data", "booking date", "transaction date", "completed date", "posting date", "date"),
    "amount": ("importo", "importo (eur)", "importo eur", "importo in euro", "ammontare", "amount", "amount (eur)",
               "transaction amount", "gross"),
    "debit": ("uscite", "dare", "addebiti", "addebito", "importo dare", "debit", "debits", "money out", "paid out",
              "withdrawal"),
    "credit": ("entrate", "avere", "accrediti", "accredito", "importo avere", "credit", "credits", "money in",
               "paid in", "deposit"),
    "description": ("descrizione", "descrizione operazione", "descrizione operazioni", "descrizione estesa", "causale", "operazione",
                    "description", "details", "payment reference", "reference", "memo", "narrative"),
    "counterparty": ("beneficiario", "controparte", "ordinante", "esercente", "payee", "partner name", "merchant",
                     "counterparty", "name"),
    "currency": ("divisa", "currency"),
    "bank_category": ("categoria", "category"),
}
DROPPED_STATES = {"reverted", "declined", "failed", "pending", "denied", "cancelled", "canceled"}


def _norm(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", text).strip().lower()


def parse_date(value, order: str = "dmy") -> str:
    """YYYY-MM-DD from a date cell (datetime, ISO, day-first or month-first); '' when not a date."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    match = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        y, m, d = map(int, match.groups())
    else:
        match = re.match(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", text)
        if not match:
            return ""
        a, b, y = map(int, match.groups())
        d, m = (b, a) if order == "mdy" else (a, b)
        if y < 100:
            y += 2000
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return ""


def _amount(value) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    number = parse_amount(str(value).replace("€", "").replace("EUR", "").strip())
    return None if number is None else float(number)


def map_columns(header: list[str], columns: dict | None = None) -> tuple[str, dict[str, int]]:
    """(profile name or 'synonyms' / 'given', {field: column index}) for a header row."""
    names = [_norm(h) for h in header]
    position = {name: i for i, name in enumerate(names) if name}
    if columns:
        mapped = {}
        for key, column in columns.items():
            index = position.get(_norm(column))
            if index is None:
                raise PersonalFinanceError(f"column {column!r} not found; the columns are: {', '.join(header)}")
            mapped[key] = index
        return "given", mapped
    for profile, spec in PROFILES.items():
        if all(n in position for n in spec["needs"]):
            return profile, {k: position[v] for k, v in spec.items() if k != "needs" and v in position}
    mapped = {}
    for key, options in SYNONYMS.items():
        for option in options:
            if option in position and position[option] not in mapped.values():
                mapped[key] = position[option]
                break
    return "synonyms", mapped


def _usable(mapped: dict) -> bool:
    return "date" in mapped and ("amount" in mapped or "debit" in mapped or "credit" in mapped)


def entries_from_rows(rows: list[list], columns: dict | None = None, date_order: str = "dmy") -> tuple[str, list[Entry]]:
    """The movements of a table: the header row is the first that maps a date and an amount."""
    for start, row in enumerate(rows[:MAX_HEADER_SCAN]):
        profile, mapped = map_columns([str(c or "") for c in row], columns)
        if _usable(mapped):
            break
    else:
        raise PersonalFinanceError("no header with a date and an amount column in the first rows: give `columns` "
                                   "({date, amount | debit + credit, description, counterparty})")

    def cell(row, key):
        index = mapped.get(key)
        return row[index] if index is not None and index < len(row) else None

    entries = []
    for row in rows[start + 1:]:
        if not row or all(c in (None, "") for c in row):
            continue
        when = parse_date(cell(row, "date"), date_order)
        if not when:
            continue
        state = _norm(cell(row, "state"))
        if state in DROPPED_STATES:
            continue
        amount = _amount(cell(row, "amount"))
        if amount is None:
            debit, credit = _amount(cell(row, "debit")), _amount(cell(row, "credit"))
            if debit is None and credit is None:
                continue
            amount = (abs(credit) if credit else 0.0) - (abs(debit) if debit else 0.0)
        fee = _amount(cell(row, "fee"))
        if fee:
            amount -= abs(fee)
        entries.append(Entry(when, amount, str(cell(row, "description") or "").strip(),
                             str(cell(row, "counterparty") or "").strip(), str(cell(row, "currency") or "").strip(),
                             str(cell(row, "bank_category") or "").strip()))
    return profile, entries


def _delimiter(sample: str) -> str:
    """
    The delimiter that splits the most cells consistently: for each candidate, the modal number of fields per line
    (above 1) times the lines that have it. Bank exports often start with a few title lines, and amounts written
    "12,99" make a comma look like a delimiter on single lines, so the csv sniffer alone is not reliable.
    """
    lines = [line for line in sample.splitlines() if line.strip()][:200]
    best, best_score = ",", 0
    for candidate in (";", "\t", ",", "|"):
        counts = [len(next(csv.reader([line], delimiter=candidate))) for line in lines]
        counts = [c for c in counts if c > 1]
        if not counts:
            continue
        modal = statistics.mode(counts)
        score = modal * counts.count(modal)
        if score > best_score:
            best, best_score = candidate, score
    return best


def _csv_rows(text: str) -> list[list[str]]:
    try:
        return list(csv.reader(io.StringIO(text), delimiter=_delimiter(text[:65536])))
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise PersonalFinanceError(f"unreadable statement: {exc}") from None


def _xlsx_rows(path: Path) -> list[list]:
    try:
        import openpyxl
    except ImportError:
        raise PersonalFinanceError("reading .xlsx needs openpyxl (python -m pip install openpyxl)") from None
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book.worksheets[0]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        book.close()


def load_movements(path: Path, columns: dict | None = None, date_order: str = "dmy") -> tuple[str, list[Entry]]:
    """(source description, entries) of a bank file or a bank export table."""
    from engine.formats.finance import finance_kind

    path = Path(path)
    kind = finance_kind(path)
    if kind and kind not in ("xbrl", "ixbrl", "saft"):
        from engine.formats.finance.bank import movements_of, read_bank_file

        kind, content = read_bank_file(path)
        moves = movements_of(content)
        return kind, [Entry(m.date, float(m.amount), m.description, m.counterparty, m.currency) for m in moves
                      if m.date and getattr(m, "status", "") not in ("PDNG", "INFO")]
    suffix = path.suffix.lower()
    if suffix not in TABLE_SUFFIXES:
        raise PersonalFinanceError(f"{path.name}: not a bank file (CBI, camt, MT940, OFX, QIF) nor a CSV / XLSX "
                                   "export")
    if suffix in (".xlsx", ".xlsm"):
        rows = _xlsx_rows(path)
    else:
        raw = path.read_bytes()
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        rows = _csv_rows(text)
    profile, entries = entries_from_rows(rows, columns, date_order)
    return f"{suffix[1:]} export (columns: {profile})", entries


# --------------------------------------------------------------------------- #
# Categories
# --------------------------------------------------------------------------- #

CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("income", ("stipendio", "emolumenti", "salary", "payroll", "pensione inps", "accredito pensione", "rimborso 730")),
    ("cash", ("prelievo", "prelevamento", "bancomat", "atm withdrawal", "cash withdrawal")),
    ("groceries", ("esselunga", "conad", "coop", "carrefour", "lidl", "eurospin", "pam", "despar", "aldi", "penny",
                   "md discount", "iper", "tigros", "famila", "bennet", "unes", "crai", "naturasi", "supermercato",
                   "supermarket", "grocery", "tesco", "sainsbury")),
    ("eating_out", ("ristorante", "pizzeria", "trattoria", "osteria", "bar ", "caffe", "mcdonald", "burger king",
                    "deliveroo", "just eat", "glovo", "uber eats", "restaurant", "starbucks")),
    ("utilities", ("eni plenitude", "plenitude")),     # before "eni" (fuel): an energy bill, never a refuel
    ("fuel", ("eni", "enilive", "q8", "tamoil", "esso", "ip ", "api ", "carburante", "benzina", "distributore",
              "shell", "fuel", "petrol")),
    ("transport", ("trenitalia", "italo", "atm", "atac", "gtt", "autostrade", "telepass", "uber", "taxi",
                   "flixbus", "ryanair", "easyjet", "ita airways", "parcheggio", "parking")),
    ("utilities", ("enel", "hera", "a2a", "iren", "acea", "edison", "eni plenitude", "sorgenia", "servizio "
                   "elettrico", "bolletta", "acquedotto", "gas naturale", "energia elettrica", "electricity")),
    ("telecom", ("tim", "telecom italia", "vodafone", "windtre", "wind tre", "iliad", "fastweb", "ho mobile",
                 "kena", "very mobile", "poste mobile", "sky wifi")),
    ("subscriptions", ("netflix", "spotify", "disney", "amazon prime", "prime video", "dazn", "now tv", "sky italia",
                       "apple.com", "icloud", "google storage", "youtube premium", "audible", "patreon")),
    ("health", ("farmacia", "parafarmacia", "ospedale", "asl", "dentista", "medico", "laboratorio analisi",
                "pharmacy", "clinic")),
    ("insurance", ("assicurazione", "assicurazioni", "unipol", "generali", "allianz", "axa", "zurich", "reale mutua",
                   "insurance")),
    ("home", ("affitto", "canone locazione", "condominio", "ikea", "leroy merlin", "brico", "obi", "rent ")),
    ("loan", ("rata mutuo", "mutuo", "finanziamento", "prestito", "rata prestito", "findomestic", "agos", "compass",
              "loan", "mortgage")),
    ("taxes", ("f24", "agenzia entrate", "agenzia delle entrate", "pagopa", "tari", "imu", "bollo auto",
               "imposta di bollo", "tax")),
    ("shopping", ("amazon", "zalando", "ebay", "decathlon", "mediaworld", "unieuro", "euronics", "shein",
                  "aliexpress")),
    ("bank_fees", ("commissioni", "canone conto", "spese tenuta conto", "competenze", "commissione", "bank fee")),
    ("transfers", ("bonifico", "giroconto", "giro conto", "satispay", "paypal", "postepay", "transfer")),
]


def _compiled(rules: list[tuple[str, tuple[str, ...]]]) -> list[tuple[str, re.Pattern]]:
    compiled = []
    for category, words in rules:
        alternatives = "|".join(re.escape(_norm(w).strip()) for w in words if _norm(w).strip())
        if alternatives:
            compiled.append((category, re.compile(rf"(?<![a-z0-9])(?:{alternatives})(?![a-z0-9])")))
    return compiled


DEFAULT_PATTERNS = _compiled(CATEGORY_RULES)


def categorise(entries: list[Entry], user_rules: dict | None = None) -> None:
    rules = [(str(c), (w,) if isinstance(w, str) else tuple(str(x) for x in w)) for c, w in (user_rules or {}).items()]
    patterns = _compiled(rules) + DEFAULT_PATTERNS
    for entry in entries:
        text = _norm(entry.text) + " "
        entry.category = next((c for c, p in patterns if p.search(text)), "")
        if not entry.category:
            entry.category = _norm(entry.bank_category).replace(" ", "_") or ("other_income" if entry.amount > 0
                                                                               else "other")


# --------------------------------------------------------------------------- #
# Analyses
# --------------------------------------------------------------------------- #

def _r(value: float) -> float:
    return round(value + 0.0, 2)


def merchant_key(entry: Entry) -> str:
    """A stable key for the same payee: words without numbers, dates, card digits."""
    text = _norm(entry.counterparty or entry.description)
    text = re.sub(r"\d+[/.\-]\d+([/.\-]\d+)?", " ", text)
    words = [w for w in re.findall(r"[a-z][a-z&']+", text) if w not in {"pagamento", "pos", "carta", "card",
                                                                       "addebito", "sdd", "del", "di", "the", "a",
                                                                       "da", "per", "payment", "to", "from", "con"}]
    return " ".join(words[:3])


def summary(entries: list[Entry], top: int = 10) -> dict:
    money_in = sum(e.amount for e in entries if e.amount > 0)
    money_out = -sum(e.amount for e in entries if e.amount < 0)
    by_month: dict[str, dict] = defaultdict(lambda: {"in": 0.0, "out": 0.0})
    by_category: dict[str, float] = defaultdict(float)
    by_merchant: dict[str, float] = defaultdict(float)
    for e in entries:
        month = by_month[e.date[:7]]
        if e.amount > 0:
            month["in"] += e.amount
        else:
            month["out"] -= e.amount
            by_category[e.category] -= e.amount
            by_merchant[merchant_key(e) or "?"] -= e.amount
    months = sorted(by_month)
    return {"movements": len(entries), "from": min(e.date for e in entries) if entries else "",
            "to": max(e.date for e in entries) if entries else "", "money_in": _r(money_in), "money_out": _r(money_out),
            "net": _r(money_in - money_out),
            "savings_rate_percent": _r((money_in - money_out) / money_in * 100) if money_in else None,
            "by_month": [{"month": m, "in": _r(by_month[m]["in"]), "out": _r(by_month[m]["out"]),
                          "net": _r(by_month[m]["in"] - by_month[m]["out"])} for m in months],
            "spending_by_category": [{"category": c, "total": _r(v), "share_percent": _r(v / money_out * 100),
                                      "monthly_average": _r(v / max(1, len(months)))}
                                     for c, v in sorted(by_category.items(), key=lambda kv: -kv[1])],
            "top_payees": [{"payee": k, "total": _r(v)} for k, v in
                           sorted(by_merchant.items(), key=lambda kv: -kv[1])[:top]]}


# (name, typical days between payments, tolerance in days, payments per year)
PERIODS = (("weekly", 7, 2, 52), ("monthly", 30.4, 5, 12), ("bimonthly", 61, 7, 6), ("quarterly", 91.3, 10, 4),
           ("half-yearly", 182.6, 15, 2), ("yearly", 365.25, 20, 1))


def recurring(entries: list[Entry], min_count: int = 3, amount_tolerance: float = 0.20) -> list[dict]:
    """Payments to the same payee at a regular interval with similar amounts (yearly: 2 occurrences are enough)."""
    groups: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        if e.amount < 0 and merchant_key(e):
            groups[merchant_key(e)].append(e)
    found = []
    for key, items in groups.items():
        items.sort(key=lambda e: e.date)
        if len(items) < 2:
            continue
        days = [(date.fromisoformat(b.date) - date.fromisoformat(a.date)).days for a, b in zip(items, items[1:])]
        interval = statistics.median(days)
        period = next((name for name, length, slack, _ in PERIODS if abs(interval - length) <= slack), "")
        needed = 2 if period in ("half-yearly", "yearly") else min_count
        amounts = [-e.amount for e in items]
        mean = statistics.fmean(amounts)
        spread = (max(amounts) - min(amounts)) / mean if mean else 1
        if not period or len(items) < needed or spread > amount_tolerance:
            continue
        length, per_year = next((length, n) for name, length, _, n in PERIODS if name == period)
        last = date.fromisoformat(items[-1].date)
        found.append({"payee": key, "period": period, "count": len(items), "average_amount": _r(mean),
                      "last_amount": _r(amounts[-1]), "yearly_cost": _r(mean * per_year),
                      "last_date": items[-1].date,
                      "next_expected": date.fromordinal(last.toordinal() + round(length)).isoformat(),
                      "category": items[-1].category,
                      "amount_changed": abs(amounts[-1] - amounts[0]) > 0.005})
    return sorted(found, key=lambda r: -r["yearly_cost"])


def anomalies(entries: list[Entry], threshold: float = 3.5, min_group: int = 5) -> list[dict]:
    """Outliers per category (robust z-score on the median absolute deviation), duplicates, a first large payee."""
    found = []
    by_category: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        if e.amount < 0:
            by_category[e.category].append(e)
    for category, items in by_category.items():
        if len(items) < min_group:
            continue
        amounts = [-e.amount for e in items]
        median = statistics.median(amounts)
        mad = statistics.median(abs(a - median) for a in amounts)
        if mad == 0:
            continue
        for e in items:
            score = 0.6745 * (-e.amount - median) / mad
            if score > threshold:
                found.append({"kind": "unusual amount", "date": e.date, "amount": _r(e.amount), "category": category,
                              "payee": merchant_key(e), "detail": f"robust z {score:.1f}; the category's median is "
                                                                  f"{median:.2f}"})
    ordered = sorted((e for e in entries if e.amount < 0), key=lambda e: e.date)
    seen: dict[tuple, Entry] = {}
    for e in ordered:
        key = (merchant_key(e), round(e.amount, 2))
        previous = seen.get(key)
        if previous and (date.fromisoformat(e.date) - date.fromisoformat(previous.date)).days <= 2 and key[0]:
            found.append({"kind": "possible duplicate", "date": e.date, "amount": _r(e.amount),
                          "category": e.category, "payee": key[0], "detail": f"same payee and amount on "
                                                                              f"{previous.date}"})
        seen[key] = e
    outflows = [-e.amount for e in ordered]
    if len(outflows) >= 20:
        typical = statistics.median(outflows)
        first_seen: set[str] = set()
        for e in ordered:
            key = merchant_key(e)
            if key and key not in first_seen and -e.amount > 10 * typical and -e.amount > 100:
                found.append({"kind": "large first payment", "date": e.date, "amount": _r(e.amount),
                              "category": e.category, "payee": key,
                              "detail": f"a new payee, more than 10 times the typical payment ({typical:.2f})"})
            first_seen.add(key)
    return sorted(found, key=lambda r: r["date"])


def to_csv(entries: list[Entry]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["date", "amount", "category", "payee", "description", "currency"])
    for e in sorted(entries, key=lambda e: e.date):
        writer.writerow([e.date, f"{e.amount:.2f}", e.category, e.counterparty, e.description, e.currency])
    return out.getvalue()
