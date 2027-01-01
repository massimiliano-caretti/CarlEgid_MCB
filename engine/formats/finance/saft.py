"""
OECD SAF-T (Standard Audit File for Tax) 2.0, and the 1.0 / national variants that share its element names
(Norway, Portugal, Lithuania, Poland's JPK excluded), read without the XSD.

  Header           version, country, creation date, software, company (name, registration and tax numbers),
                   currency, selection period, tax accounting basis
  MasterFiles      chart of accounts (GeneralLedgerAccounts: id, description, standard account, type, opening and
                   closing debit / credit balances), customers and suppliers (id, name, registration number,
                   account, balances), tax table
  GeneralLedgerEntries   journals and transactions with their lines (debit / credit amounts: the 2.0 structure
                   Amount + CurrencyCode + CurrencyAmount or a plain number)
  SourceDocuments  sales / purchase invoices, payments, movement of goods: counts and totals only

Checks: every transaction balanced (debits = credits), NumberOfEntries / TotalDebit / TotalCredit as declared,
accounts / customers / suppliers referred to by the lines exist, opening + movements = closing balance per
account, the opening and closing trial balances add up to zero, dates inside the selection period, duplicate ids.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.finance.common import (NOTICE, FinanceError, child, children, descendants, first_text, fmt_amount, local,
                                   mask_id, same_amount, text_of, to_decimal)

ZERO = Decimal(0)


@dataclass
class Account:
    id: str
    description: str = ""
    standard: str = ""
    type: str = ""
    opening: Decimal | None = None          # debit positive, credit negative
    closing: Decimal | None = None


@dataclass
class Party:
    id: str
    name: str = ""
    registration: str = ""
    account: str = ""
    opening: Decimal | None = None
    closing: Decimal | None = None


@dataclass
class EntryLine:
    record: str
    account: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    customer: str = ""
    supplier: str = ""
    description: str = ""


@dataclass
class Transaction:
    id: str
    journal: str
    date: str = ""
    period: str = ""
    description: str = ""
    lines: list[EntryLine] = field(default_factory=list)

    @property
    def debit(self) -> Decimal:
        return sum((line.debit for line in self.lines), ZERO)

    @property
    def credit(self) -> Decimal:
        return sum((line.credit for line in self.lines), ZERO)


@dataclass
class AuditFile:
    name: str
    header: dict = field(default_factory=dict)
    accounts: dict[str, Account] = field(default_factory=dict)
    customers: dict[str, Party] = field(default_factory=dict)
    suppliers: dict[str, Party] = field(default_factory=dict)
    tax_codes: list[str] = field(default_factory=list)
    journals: dict[str, str] = field(default_factory=dict)
    transactions: list[Transaction] = field(default_factory=list)
    declared: dict = field(default_factory=dict)
    source_documents: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


def is_saft(head: bytes) -> bool:
    return b"StandardAuditFile" in head[:4096] or (b"<AuditFile" in head[:4096] and b"<Header" in head)


def _amount(element: ElementTree.Element | None) -> Decimal:
    """A 2.0 AmountStructure (<Amount>) or a plain decimal; 0 when missing."""
    if element is None:
        return ZERO
    inner = child(element, "Amount")
    value = to_decimal((inner.text if inner is not None else element.text) or "")
    return value if value is not None else ZERO


def _balance(element: ElementTree.Element, kind: str) -> Decimal | None:
    """Debit-positive balance from <{kind}DebitBalance> / <{kind}CreditBalance> (None when neither is present)."""
    debit, credit = child(element, f"{kind}DebitBalance"), child(element, f"{kind}CreditBalance")
    if debit is None and credit is None:
        return None
    return _amount(debit) - _amount(credit)


def _party(element: ElementTree.Element, id_name: str) -> Party:
    return Party(id=text_of(element, id_name),
                 name=first_text(element, ("Name",), ("CompanyName",), ("CompanyStructure", "Name"),
                                 ("Contact", "ContactPerson", "LastName")),
                 registration=first_text(element, ("RegistrationNumber",), ("CompanyStructure", "RegistrationNumber"),
                                         ("CustomerTaxID",), ("SupplierTaxID",),
                                         ("TaxRegistration", "TaxRegistrationNumber")),
                 account=first_text(element, ("AccountID",), ("SupplierAccountID",), ("CustomerAccountID",)),
                 opening=_balance(element, "Opening"), closing=_balance(element, "Closing"))


def read_audit_file(raw: bytes, name: str = "") -> AuditFile:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(raw)
    except (ElementTree.ParseError, UnsafeDocument) as exc:
        raise FinanceError(f"SAF-T XML not read: {exc}") from exc
    if local(root.tag) != "AuditFile":
        raise FinanceError("not a SAF-T file (root AuditFile)")
    audit = AuditFile(name)
    header = child(root, "Header")
    company = child(header, "Company")
    criteria = child(header, "SelectionCriteria")
    audit.header = {
        "version": text_of(header, "AuditFileVersion"), "country": text_of(header, "AuditFileCountry"),
        "created": text_of(header, "AuditFileDateCreated"),
        "software": " ".join(filter(None, (text_of(header, "SoftwareCompanyName"), text_of(header, "SoftwareID"),
                                           text_of(header, "SoftwareVersion"), text_of(header, "ProductID")))),
        "company": first_text(company, ("Name",)) or text_of(header, "CompanyName"),
        "registration": first_text(company, ("RegistrationNumber",)) or text_of(header, "CompanyID"),
        "tax_number": first_text(company, ("TaxRegistration", "TaxRegistrationNumber")) or text_of(header, "TaxRegistrationNumber"),
        "currency": text_of(header, "DefaultCurrencyCode") or text_of(header, "CurrencyCode"),
        "basis": text_of(header, "TaxAccountingBasis"),
        "start": first_text(criteria, ("SelectionStartDate",)) or text_of(header, "StartDate"),
        "end": first_text(criteria, ("SelectionEndDate",)) or text_of(header, "EndDate"),
        "period": " - ".join(filter(None, (
            "/".join(filter(None, (text_of(criteria, "PeriodStart"), text_of(criteria, "PeriodStartYear")))),
            "/".join(filter(None, (text_of(criteria, "PeriodEnd"), text_of(criteria, "PeriodEndYear"))))))),
        "comment": text_of(header, "HeaderComment"),
    }
    masters = child(root, "MasterFiles")
    ids = Counter()
    chart = child(masters, "GeneralLedgerAccounts")
    for node in descendants(chart if chart is not None else masters, "Account"):
        account = Account(text_of(node, "AccountID"), text_of(node, "AccountDescription"),
                          text_of(node, "StandardAccountID") or text_of(node, "GroupingCode"),
                          text_of(node, "AccountType") or text_of(node, "GroupingCategory"),
                          _balance(node, "Opening"), _balance(node, "Closing"))
        ids[account.id] += 1
        audit.accounts.setdefault(account.id, account)
    duplicates = [i for i, n in ids.items() if n > 1]
    if duplicates:
        audit.issues.append(f"account ids repeated in the chart of accounts: {', '.join(duplicates[:8])}")
    for node in descendants(masters, "Customer"):
        party = _party(node, "CustomerID")
        audit.customers.setdefault(party.id, party)
    for node in descendants(masters, "Supplier"):
        party = _party(node, "SupplierID")
        audit.suppliers.setdefault(party.id, party)
    for entry in descendants(masters, "TaxTableEntry"):
        tax_type = text_of(entry, "TaxType")
        for detail in children(entry, "TaxCodeDetails") or [entry]:
            code = text_of(detail, "TaxCode")
            percent = text_of(detail, "TaxPercentage")
            text = " ".join(filter(None, (tax_type, code, f"{percent}%" if percent else "",
                                          text_of(detail, "Description"))))
            if text:
                audit.tax_codes.append(text)
    ledger = child(root, "GeneralLedgerEntries")
    if ledger is not None:
        audit.declared = {"entries": text_of(ledger, "NumberOfEntries"), "debit": text_of(ledger, "TotalDebit"),
                          "credit": text_of(ledger, "TotalCredit")}
        for journal in children(ledger, "Journal"):
            journal_id = text_of(journal, "JournalID")
            audit.journals[journal_id] = " ".join(filter(None, (text_of(journal, "Description"),
                                                                f"({text_of(journal, 'Type')})" if text_of(journal, "Type") else "")))
            for node in children(journal, "Transaction"):
                transaction = Transaction(text_of(node, "TransactionID"), journal_id,
                                          (text_of(node, "TransactionDate") or text_of(node, "GLPostingDate"))[:10],
                                          "/".join(filter(None, (text_of(node, "Period"), text_of(node, "PeriodYear")))),
                                          text_of(node, "Description"))
                lines = children(node, "Line")
                if not lines:                                       # PT 1.04: Lines / DebitLine, CreditLine
                    holder = child(node, "Lines")
                    lines = [n for n in (holder if holder is not None else []) if local(n.tag) in ("DebitLine", "CreditLine")]
                for line in lines:
                    debit, credit = child(line, "DebitAmount"), child(line, "CreditAmount")
                    transaction.lines.append(EntryLine(
                        text_of(line, "RecordID"), text_of(line, "AccountID"), _amount(debit), _amount(credit),
                        text_of(line, "CustomerID"), text_of(line, "SupplierID"), text_of(line, "Description")))
                audit.transactions.append(transaction)
    sources = child(root, "SourceDocuments")
    for section in (list(sources) if sources is not None else []):
        documents = [n for n in section if local(n.tag) in ("Invoice", "Payment", "StockMovement", "WorkDocument",
                                                            "PurchaseInvoice", "Asset", "AssetTransaction")]
        declared = text_of(section, "NumberOfEntries")
        line = f"{local(section.tag)}: {len(documents)} documents"
        totals = [f"{name} {text_of(section, name)}" for name in ("TotalDebit", "TotalCredit") if text_of(section, name)]
        if totals:
            line += " (declared " + ", ".join(totals) + ")"
        audit.source_documents.append(line)
        if declared.isdigit() and int(declared) != len(documents):
            audit.issues.append(f"{local(section.tag)}: NumberOfEntries {declared} but {len(documents)} documents")
    _check(audit)
    return audit


def _check(audit: AuditFile) -> None:
    issues = audit.issues
    unbalanced = [t for t in audit.transactions if not same_amount(t.debit, t.credit)]
    for transaction in unbalanced[:10]:
        issues.append(f"transaction {transaction.id} ({transaction.journal}) not balanced: debit "
                      f"{fmt_amount(transaction.debit)}, credit {fmt_amount(transaction.credit)}")
    if len(unbalanced) > 10:
        issues.append(f"... {len(unbalanced) - 10} more unbalanced transactions")
    total_debit = sum((t.debit for t in audit.transactions), ZERO)
    total_credit = sum((t.credit for t in audit.transactions), ZERO)
    declared = audit.declared
    if declared.get("entries", "").isdigit() and int(declared["entries"]) != len(audit.transactions):
        issues.append(f"NumberOfEntries {declared['entries']} but {len(audit.transactions)} transactions")
    for key, found in (("debit", total_debit), ("credit", total_credit)):
        value = to_decimal(declared.get(key))
        if value is not None and not same_amount(value, found):
            issues.append(f"Total{key.title()} {fmt_amount(value)} but the lines add up to {fmt_amount(found)}")
    transaction_ids = Counter(t.id for t in audit.transactions if t.id)
    repeated = [i for i, n in transaction_ids.items() if n > 1]
    if repeated:
        issues.append(f"transaction ids repeated: {', '.join(repeated[:8])}")
    lines = [line for t in audit.transactions for line in t.lines]
    if audit.accounts:
        unknown = sorted({line.account for line in lines if line.account and line.account not in audit.accounts})
        if unknown:
            issues.append(f"lines use accounts missing from the chart of accounts: {', '.join(unknown[:10])}")
    unknown_customers = sorted({line.customer for line in lines if line.customer and line.customer not in audit.customers})
    if unknown_customers:
        issues.append(f"lines refer to unknown customers: {', '.join(unknown_customers[:10])}")
    unknown_suppliers = sorted({line.supplier for line in lines if line.supplier and line.supplier not in audit.suppliers})
    if unknown_suppliers:
        issues.append(f"lines refer to unknown suppliers: {', '.join(unknown_suppliers[:10])}")
    start, end = audit.header.get("start", "")[:10], audit.header.get("end", "")[:10]
    if start and end:
        outside = [t for t in audit.transactions if t.date and not (start <= t.date <= end)]
        if outside:
            issues.append(f"{len(outside)} transactions dated outside {start} - {end} (e.g. {outside[0].id} "
                          f"{outside[0].date})")
    movement = defaultdict(lambda: ZERO)
    for line in lines:
        movement[line.account] += line.debit - line.credit
    wrong = []
    for account in audit.accounts.values():
        if account.opening is not None and account.closing is not None:
            expected = account.opening + movement.get(account.id, ZERO)
            if not same_amount(expected, account.closing):
                wrong.append(f"{account.id} (opening {fmt_amount(account.opening)} + movements "
                              f"{fmt_amount(movement.get(account.id, ZERO))} = {fmt_amount(expected)}, closing "
                              f"{fmt_amount(account.closing)})")
    if wrong:
        issues.append(f"{len(wrong)} accounts where opening + movements differ from the closing balance: "
                      + "; ".join(wrong[:5]))
    for kind in ("opening", "closing"):
        values = [getattr(a, kind) for a in audit.accounts.values() if getattr(a, kind) is not None]
        if values and not same_amount(sum(values, ZERO), ZERO):
            issues.append(f"the {kind} trial balance does not add up to zero (debit - credit = "
                          f"{fmt_amount(sum(values, ZERO))})")


def read_file(path: Path) -> AuditFile:
    path = Path(path)
    return read_audit_file(path.read_bytes(), path.name)


def _signed(value: Decimal | None) -> str:
    if value is None:
        return "-"
    return f"{fmt_amount(abs(value))} {'D' if value >= 0 else 'C'}"


def describe(audit: AuditFile, max_listed: int = 50, mask: bool = True) -> str:
    """The readable view; registration and tax numbers masked unless mask is False (the user asked for them)."""
    h = dict(audit.header)
    if mask:
        h.update({key: mask_id(h[key]) for key in ("registration", "tax_number") if h.get(key)})
    currency = h.get("currency", "")
    out = [f"SAF-T {h.get('version') or '?'} file {audit.name}" + (f" ({h['country']})" if h.get("country") else ""),
           f"  Company: {h.get('company') or '?'}" + (f", registration {h['registration']}" if h.get("registration") else "")
           + (f", tax number {h['tax_number']}" if h.get("tax_number") else ""),
           f"  Period: {h.get('start') or '?'} - {h.get('end') or '?'}" + (f" (periods {h['period']})" if h.get("period") else "")
           + (f", currency {currency}" if currency else "") + (f", basis {h['basis']}" if h.get("basis") else ""),
           f"  Created {h.get('created') or '?'} by {h.get('software') or '?'}"]
    if h.get("comment"):
        out.append(f"  Comment: {h['comment'][:200]}")
    lines = [line for t in audit.transactions for line in t.lines]
    movement = defaultdict(lambda: [ZERO, ZERO])
    for line in lines:
        movement[line.account][0] += line.debit
        movement[line.account][1] += line.credit
    out.append(f"Chart of accounts: {len(audit.accounts)} accounts (balance D = debit, C = credit)")
    for account in list(audit.accounts.values())[:max_listed]:
        debit, credit = movement.get(account.id, [ZERO, ZERO])
        out.append(f"  {account.id} {account.description[:50]}" + (f" [{account.type}]" if account.type else "")
                   + (f" std {account.standard}" if account.standard else "")
                   + f": opening {_signed(account.opening)}, debits {fmt_amount(debit)}, credits {fmt_amount(credit)}, "
                   f"closing {_signed(account.closing)}")
    if len(audit.accounts) > max_listed:
        out.append(f"  ... {len(audit.accounts) - max_listed} more accounts")
    for title, parties, key in (("Customers", audit.customers, "customer"), ("Suppliers", audit.suppliers, "supplier")):
        if not parties:
            continue
        turnover = defaultdict(lambda: ZERO)
        for line in lines:
            party = getattr(line, key)
            if party:
                turnover[party] += line.debit + line.credit
        out.append(f"{title}: {len(parties)}" + (" (largest movements first)" if turnover else ""))
        ordered = sorted(parties.values(), key=lambda p: -turnover.get(p.id, ZERO))
        for party in ordered[:max(10, max_listed // 3)]:
            out.append(f"  {party.id} {party.name[:50]}" + (f", reg. {mask_id(party.registration) if mask else party.registration}"
                                                         if party.registration else "")
                       + (f", account {party.account}" if party.account else "")
                       + (f", moved {fmt_amount(turnover[party.id])}" if turnover.get(party.id) else "")
                       + (f", closing {_signed(party.closing)}" if party.closing is not None else ""))
    if audit.tax_codes:
        out.append(f"Tax table: {len(audit.tax_codes)} codes: " + "; ".join(audit.tax_codes[:12]))
    total_debit = sum((t.debit for t in audit.transactions), ZERO)
    total_credit = sum((t.credit for t in audit.transactions), ZERO)
    out.append(f"General ledger: {len(audit.journals)} journals, {len(audit.transactions)} transactions, "
               f"{len(lines)} lines, debits {fmt_amount(total_debit, currency)}, credits "
               f"{fmt_amount(total_credit, currency)}")
    per_journal = Counter(t.journal for t in audit.transactions)
    for journal, description in list(audit.journals.items())[:20]:
        out.append(f"  Journal {journal} {description}: {per_journal.get(journal, 0)} transactions")
    for transaction in audit.transactions[:min(max_listed, 15)]:
        accounts = ", ".join(f"{line.account} {'D' if line.debit else 'C'} {fmt_amount(line.debit or line.credit)}"
                             for line in transaction.lines[:6])
        out.append(f"  - {transaction.date} {transaction.journal}/{transaction.id} {transaction.description[:50]}: "
                   f"{accounts}" + (" ..." if len(transaction.lines) > 6 else ""))
    if len(audit.transactions) > 15:
        out.append(f"  ... {len(audit.transactions) - 15} more transactions")
    if audit.source_documents:
        out.append("Source documents: " + "; ".join(audit.source_documents))
    out.append("Checks: " + ("all passed (balanced transactions, declared totals, accounts / parties referred to, "
                             "opening + movements = closing, trial balances)" if not audit.issues
                             else f"{len(audit.issues)} problems"))
    out += [f"  - {issue}" for issue in audit.issues]
    out.append(NOTICE)
    return "\n".join(out)


def short_description(audit: AuditFile) -> str:
    h = audit.header
    return (f"SAF-T {h.get('version') or ''} of {h.get('company') or '?'}, {h.get('start') or '?'} - "
            f"{h.get('end') or '?'}: {len(audit.accounts)} accounts, {len(audit.transactions)} transactions, "
            + ("checks passed" if not audit.issues else f"{len(audit.issues)} problems") + ". " + NOTICE)
