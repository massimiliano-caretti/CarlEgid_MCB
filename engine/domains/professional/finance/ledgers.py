"""
Plain-text and desktop accounting books: account balances computed by the program of the format.

  .journal / .ledger / .hledger   hledger (`hledger -f FILE balance --flat -O csv`), started through
                                  engine/core/processes.run (cancellable); missing -> the install hint
  .beancount / .bean              the beancount library (loader.load_file; postings summed per account and currency)
  .gnucash                        GnuCash books read with the standard library: SQLite (accounts / splits tables)
                                  or XML (plain or gzip-compressed); amounts from the splits' quantity fractions

ledger_kind(path) tells the format; balances(path, ...) returns {format, program, accounts: [{account, currency,
balance}], ...}. Nothing is written to the books.
"""

from __future__ import annotations

import csv
import gzip
import io
import sqlite3
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.domains.professional.finance import NOTICE, PersonalFinanceError

HLEDGER_SUFFIXES = (".journal", ".ledger", ".hledger")
BEANCOUNT_SUFFIXES = (".beancount", ".bean")
GNUCASH_SUFFIXES = (".gnucash",)
SQLITE_MAGIC = b"SQLite format 3\x00"
GNC = {"gnc": "http://www.gnucash.org/XML/gnc", "act": "http://www.gnucash.org/XML/act",
       "trn": "http://www.gnucash.org/XML/trn", "split": "http://www.gnucash.org/XML/split",
       "cmdty": "http://www.gnucash.org/XML/cmdty"}
TIMEOUT_SECONDS = 120


def ledger_kind(path: Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in HLEDGER_SUFFIXES:
        return "hledger"
    if suffix in BEANCOUNT_SUFFIXES:
        return "beancount"
    if suffix in GNUCASH_SUFFIXES:
        return "gnucash"
    return ""


def _rows(balances: dict[tuple[str, str], Decimal | Fraction]) -> list[dict]:
    return [{"account": account, "currency": currency, "balance": float(round(Decimal(value.numerator)
                                                                                / Decimal(value.denominator), 2))
             if isinstance(value, Fraction) else float(round(value, 2))}
            for (account, currency), value in sorted(balances.items()) if value != 0]


# --------------------------------------------------------------------------- #
# hledger
# --------------------------------------------------------------------------- #

def hledger_balances(path: Path, program: str) -> dict:
    from engine.core.platform import processes

    completed = processes.run([program, "-f", str(path), "balance", "--flat", "--no-total", "-O", "csv"],
                              capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    if completed.returncode != 0:
        raise PersonalFinanceError(f"hledger could not read {path.name}: {(completed.stderr or '').strip()[:500]}")
    accounts = []
    for row in csv.reader(io.StringIO(completed.stdout)):
        if len(row) < 2 or row[0] in ("account", "Account", "total"):
            continue
        for amount in filter(None, (part.strip() for part in row[1].split(","))):
            accounts.append({"account": row[0], "amount": amount})
    return {"format": "hledger journal", "program": "hledger", "accounts": accounts}


# --------------------------------------------------------------------------- #
# beancount
# --------------------------------------------------------------------------- #

def beancount_balances(path: Path) -> dict:
    from beancount import loader
    from beancount.core import data as bean_data

    entries, errors, _options = loader.load_file(str(path))
    totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for entry in entries:
        if isinstance(entry, bean_data.Transaction):
            for posting in entry.postings:
                if posting.units is not None and posting.units.number is not None:
                    totals[(posting.account, posting.units.currency)] += posting.units.number
    result = {"format": "beancount ledger", "program": "beancount", "accounts": _rows(totals)}
    if errors:
        result["errors"] = [str(getattr(e, "message", e))[:200] for e in errors[:20]]
    return result


# --------------------------------------------------------------------------- #
# GnuCash
# --------------------------------------------------------------------------- #

def _full_names(accounts: dict[str, dict]) -> dict[str, str]:
    names = {}
    for guid in accounts:
        parts, current, seen = [], guid, set()
        while current in accounts and current not in seen:
            seen.add(current)
            account = accounts[current]
            if account["type"] == "ROOT":
                break
            parts.append(account["name"])
            current = account["parent"]
        names[guid] = ":".join(reversed(parts))
    return names


def _gnucash_sqlite(path: Path) -> tuple[dict, list]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        commodities = {guid: mnemonic for guid, mnemonic in connection.execute("SELECT guid, mnemonic FROM commodities")}
        accounts = {guid: {"name": name, "type": kind, "parent": parent, "currency": commodities.get(commodity, "")}
                    for guid, name, kind, parent, commodity in connection.execute(
                        "SELECT guid, name, account_type, parent_guid, commodity_guid FROM accounts")}
        splits = [(account, Fraction(num, den or 1)) for account, num, den in connection.execute(
            "SELECT account_guid, quantity_num, quantity_denom FROM splits")]
    except sqlite3.DatabaseError as exc:
        raise PersonalFinanceError(f"{path.name} is not a GnuCash SQLite book: {exc}") from None
    finally:
        connection.close()
    return accounts, splits


def _gnucash_xml(raw: bytes, name: str) -> tuple[dict, list]:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise PersonalFinanceError(f"{name} is not a GnuCash XML book: {exc}") from None
    accounts = {}
    for account in root.iter(f"{{{GNC['gnc']}}}account"):
        guid = account.findtext("act:id", "", GNC)
        accounts[guid] = {"name": account.findtext("act:name", "", GNC), "type": account.findtext("act:type", "", GNC),
                          "parent": account.findtext("act:parent", "", GNC),
                          "currency": account.findtext("act:commodity/cmdty:id", "", GNC)}
    splits = []
    for split in root.iter(f"{{{GNC['trn']}}}split"):
        quantity = split.findtext("split:quantity", "0/1", GNC)
        numerator, _, denominator = quantity.partition("/")
        splits.append((split.findtext("split:account", "", GNC), Fraction(int(numerator), int(denominator or 1))))
    return accounts, splits


def gnucash_balances(path: Path) -> dict:
    raw = Path(path).read_bytes()
    if raw.startswith(SQLITE_MAGIC):
        accounts, splits = _gnucash_sqlite(path)
        storage = "SQLite"
    else:
        accounts, splits = _gnucash_xml(raw, Path(path).name)
        storage = "XML"
    if not accounts:
        raise PersonalFinanceError(f"{Path(path).name}: no accounts found")
    names = _full_names(accounts)
    totals: dict[tuple[str, str], Fraction] = defaultdict(Fraction)
    for guid, quantity in splits:
        if guid in accounts:
            totals[(names[guid], accounts[guid]["currency"])] += quantity
    types = {names[g]: a["type"] for g, a in accounts.items()}
    rows = _rows(totals)
    for row in rows:
        row["type"] = types.get(row["account"], "")
    return {"format": f"GnuCash book ({storage})", "program": "Python standard library", "accounts": rows,
            "notes": ["GnuCash keeps the sign of the double entry: income, liability and equity accounts show "
                      "credit balances as negative numbers"]}


def balances(path: Path, *, hledger_program: str = "") -> dict:
    path = Path(path)
    kind = ledger_kind(path)
    if kind == "hledger":
        result = hledger_balances(path, hledger_program)
    elif kind == "beancount":
        result = beancount_balances(path)
    elif kind == "gnucash":
        result = gnucash_balances(path)
    else:
        raise PersonalFinanceError(f"{path.name}: not a .journal / .ledger / .beancount / .gnucash book")
    result["file"] = path.name
    result["notice"] = NOTICE
    return result
