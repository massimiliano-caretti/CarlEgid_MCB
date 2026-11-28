"""
The pantry kept on this computer: <data_dir>/cooking/pantry.csv (CarlEgid's own file, never one of the user's).

One row per item: id, name, quantity, unit, expiry (YYYY-MM-DD), location, barcode, added, notes. Adding an item that
already exists with the same name, unit and expiry adds the quantities; using an item takes from the earliest expiry
first, converting between compatible units (g / kg, ml / l / cups...); an item used up leaves the pantry. Every save
keeps the previous version next to it (pantry.prev.csv), so a mistaken change can be undone by hand.

The user's own pantry CSV files are only READ (import, columns in Italian or English, dates as YYYY-MM-DD,
DD/MM/YYYY, DD.MM.YYYY or DD-MM-YYYY); exports are new files in the chat's outputs folder.
"""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import tempfile
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from engine.domains.everyday.cooking import CookingError
from engine.domains.everyday.cooking.units import COUNT, fmt, unit_factor, unit_of

COLUMNS = ("id", "name", "quantity", "unit", "expiry", "location", "barcode", "added", "notes")
IMPORT_ALIASES = {
    "name": ("name", "item", "food", "product", "nome", "prodotto", "alimento", "articolo"),
    "quantity": ("quantity", "qty", "amount", "quantita", "qta", "q.ta"),
    "unit": ("unit", "units", "unita", "unita di misura", "um"),
    "expiry": ("expiry", "expiry date", "expires", "best before", "use by", "scadenza", "data di scadenza",
               "da consumarsi entro"),
    "location": ("location", "where", "posizione", "dove", "luogo"),
    "barcode": ("barcode", "ean", "gtin", "codice a barre", "codice"),
    "notes": ("notes", "note"),
}
MAX_IMPORT_BYTES = 10 * 1024 * 1024
STOPWORDS = {"di", "de", "del", "della", "dello", "dei", "degli", "delle", "of", "the", "a", "an", "fresh", "fresco",
             "fresca", "freschi", "fresche", "e", "and", "con", "with", "in", "al", "alla", "allo"}


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


def stem(word: str) -> str:
    """A crude Italian / English stem: "uova" ~ "uovo", "tomatoes" ~ "tomato", "eggs" ~ "egg"."""
    word = _fold(word)
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith("oes") and len(word) > 4:
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    if len(word) >= 4 and word[-1] in "aeiou":
        word = word[:-1]
    return word


def stems(name: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[^\W\d_]{3,}", _fold(name)) if w not in STOPWORDS}


def same_food(ingredient: str, item: str) -> bool:
    """The pantry item names the ingredient (or the other way round): "farina 00" ~ "farina", "olio" ~ "olio evo"."""
    a, b = stems(ingredient), stems(item)
    return bool(a and b) and (a <= b or b <= a)


def parse_date(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, pattern).date().isoformat()
        except ValueError:
            continue
    raise CookingError(f"date not understood: {raw!r} (use YYYY-MM-DD or DD/MM/YYYY)")


class Pantry:
    def __init__(self, path: Path):
        self.path = Path(path)

    # ---- storage ----

    def load(self) -> list[dict]:
        if not self.path.is_file():
            return []
        with open(self.path, encoding="utf-8", newline="") as handle:
            return [{c: row.get(c, "") or "" for c in COLUMNS} for row in csv.DictReader(handle)]

    def save(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_file():
            shutil.copy2(self.path, self.path.with_name("pantry.prev.csv"))
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".pantry", suffix=".csv")
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows({c: row.get(c, "") for c in COLUMNS} for row in rows)
        os.replace(temporary, self.path)

    # ---- operations ----

    def add(self, items: list[dict], today: date | None = None) -> list[str]:
        rows = self.load()
        today = today or date.today()
        done = []
        next_id = max((int(r["id"]) for r in rows if str(r.get("id")).isdigit()), default=0) + 1
        for item in items:
            name = " ".join(str(item.get("name") or "").split())
            if not name:
                raise CookingError("every pantry item needs a name")
            unit = unit_of(item.get("unit") or "") or ("" if not item.get("unit") else str(item.get("unit")))
            quantity = float(item.get("quantity")) if item.get("quantity") not in (None, "") else None
            expiry = parse_date(item.get("expiry") or "")
            same = next((r for r in rows if _fold(r["name"]) == _fold(name) and r["unit"] == unit
                         and r["expiry"] == expiry), None)
            if same and quantity is not None and same["quantity"] != "":
                same["quantity"] = fmt(float(same["quantity"]) + quantity)
                done.append(f"{name}: now {same['quantity']} {unit}".strip())
                continue
            rows.append({"id": str(next_id), "name": name, "quantity": fmt(quantity) if quantity is not None else "",
                         "unit": unit, "expiry": expiry, "location": str(item.get("location") or ""),
                         "barcode": re.sub(r"\D", "", str(item.get("barcode") or "")), "added": today.isoformat(),
                         "notes": str(item.get("notes") or "")})
            done.append(f"{name}: added (id {next_id})")
            next_id += 1
        self.save(rows)
        return done

    def use(self, name: str, quantity: float | None, unit: str = "") -> list[str]:
        """Takes `quantity unit` of `name`, earliest expiry first; quantity None = the whole item."""
        rows = self.load()
        matches = sorted((r for r in rows if same_food(name, r["name"])), key=lambda r: r["expiry"] or "9999")
        if not matches:
            raise CookingError(f"{name!r} is not in the pantry")
        done = []
        if quantity is None:
            first = matches[0]
            rows.remove(first)
            self.save(rows)
            return [f"{first['name']} (id {first['id']}): used up, removed"]
        wanted_unit = unit_of(unit) if unit else ""
        left = float(quantity)
        for row in matches:
            if left <= 1e-9:
                break
            if row["quantity"] == "":
                continue
            have = float(row["quantity"])
            factor = _ratio(wanted_unit, row["unit"])
            if factor is None:
                continue
            take = min(have, left * factor)
            row["quantity"] = fmt(have - take)
            left -= take / factor
            done.append(f"{row['name']} (id {row['id']}): -{fmt(take)} {row['unit']}".strip())
            if float(row["quantity"]) <= 1e-9:
                rows.remove(row)
                done[-1] += ", used up, removed"
        if left > 1e-9:
            done.append(f"{fmt(left)} {wanted_unit} of {name} were not in the pantry (compatible units)".strip())
        self.save(rows)
        return done

    def remove(self, item_id: str) -> str:
        rows = self.load()
        row = next((r for r in rows if r["id"] == str(item_id)), None)
        if row is None:
            raise CookingError(f"no pantry item with id {item_id}")
        rows.remove(row)
        self.save(rows)
        return f"{row['name']} (id {row['id']}) removed from the pantry (previous version kept in pantry.prev.csv)"

    def expiring(self, days: int, today: date | None = None) -> list[dict]:
        today = today or date.today()
        limit = today + timedelta(days=int(days))
        out = []
        for row in self.load():
            if not row["expiry"]:
                continue
            when = date.fromisoformat(row["expiry"])
            if when <= limit:
                out.append({**row, "days_left": (when - today).days, "expired": when < today})
        return sorted(out, key=lambda r: r["expiry"])

    def import_csv(self, path: Path) -> tuple[list[str], list[str]]:
        """Adds the rows of the user's CSV (read only). (added, problems)."""
        if Path(path).stat().st_size > MAX_IMPORT_BYTES:
            raise CookingError("the pantry file is larger than 10 MB")
        raw = Path(path).read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        try:                                    # a damaged file (stray new-lines in a sniffed dialect): said, not a crash
            reader = csv.DictReader(io.StringIO(text), dialect=dialect)
            fieldnames, rows = reader.fieldnames, list(reader)
        except csv.Error as exc:
            raise CookingError(f"the pantry file is not a readable CSV: {exc}") from exc
        columns = {_fold(c).strip(): c for c in fieldnames or [] if c}
        mapping = {key: next((columns[a] for a in aliases if a in columns), None)
                   for key, aliases in IMPORT_ALIASES.items()}
        if not mapping["name"]:
            raise CookingError("no name column (name / nome / prodotto / item)")
        items, problems = [], []
        for number, row in enumerate(rows, 2):
            item = {key: (row.get(column) or "").strip() for key, column in mapping.items() if column}
            if not item.get("name"):
                continue
            try:
                item["expiry"] = parse_date(item.get("expiry", ""))
                quantity = str(item.get("quantity") or "").replace(",", ".")
                item["quantity"] = float(quantity) if quantity else None
            except (CookingError, ValueError) as exc:
                problems.append(f"line {number}: {exc}")
                continue
            items.append(item)
        return (self.add(items) if items else []), problems

    def export_csv(self, target: Path) -> Path:
        rows = self.load()
        with open(target, "x", encoding="utf-8", newline="") as out:      # "x": never replaces a file
            writer = csv.DictWriter(out, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        return target

    def stock(self, name: str) -> list[dict]:
        return [r for r in self.load() if same_food(name, r["name"])]


def _ratio(wanted: str, have: str) -> float | None:
    """Units of `have` per unit of `wanted` (None = not compatible); "" = pieces."""
    if wanted == have:
        return 1.0
    if not wanted or not have:
        return None
    try:
        kind_a, factor_a = unit_factor(wanted)
        kind_b, factor_b = unit_factor(have)
    except CookingError:
        return None
    if kind_a != kind_b or kind_a == COUNT:
        return None
    return factor_a / factor_b


def table(rows: list[dict]) -> str:
    if not rows:
        return "The pantry is empty."
    lines = ["| id | item | quantity | expiry | where |", "|---|---|---|---|---|"]
    for row in sorted(rows, key=lambda r: (r.get("expiry") or "9999", r["name"])):
        flag = ""
        if "days_left" in row:
            flag = " EXPIRED" if row["expired"] else f" ({row['days_left']} d)"
        lines.append(f"| {row['id']} | {row['name']} | {row['quantity']} {row['unit']} | {row['expiry']}{flag} | "
                     f"{row['location']} |")
    return "\n".join(lines)
