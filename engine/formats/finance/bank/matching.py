"""Matching bank movements with invoices."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from engine.formats.finance.common import (NOTICE, fmt_amount, normalize_iban, parse_amount,
                                   same_amount, to_decimal)

from engine.formats.finance.bank.describe import mask_ibans
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.finance.bank.model import Movement


# --------------------------------------------------------------------------- #
# Matching movements and invoices
# --------------------------------------------------------------------------- #

LEGAL_FORMS = {"srl", "srls", "spa", "sas", "snc", "sapa", "scarl", "soc", "coop", "gmbh", "ag", "ltd", "llc",
               "inc", "sa", "sl", "bv", "nv", "sarl", "co", "the", "di", "de", "e", "and", "&"}


def _invoice_field(invoice: dict, *names: str):
    for name in names:
        if invoice.get(name) not in (None, ""):
            return invoice[name]
    return None


def normalize_invoice(invoice: dict) -> dict:
    """The fields matching needs, from the names FatturaPA readers and users commonly give (English and Italian)."""
    amount = _invoice_field(invoice, "amount", "total", "importo", "totale", "ImportoTotaleDocumento", "gross_total",
                            "amount_due", "ImportoPagamento")
    if isinstance(amount, str):
        amount = parse_amount(amount)
    else:
        amount = to_decimal(amount)
    counterparty = _invoice_field(invoice, "counterparty", "customer", "supplier", "cliente", "fornitore", "name",
                                  "denominazione", "cessionario", "cedente")
    if isinstance(counterparty, dict):
        counterparty = counterparty.get("name") or counterparty.get("denominazione") or ""
    return {"number": str(_invoice_field(invoice, "number", "numero", "Numero", "invoice_number") or ""),
            "date": str(_invoice_field(invoice, "date", "data", "Data", "invoice_date") or "")[:10],
            "due": str(_invoice_field(invoice, "due_date", "due", "scadenza", "DataScadenzaPagamento") or "")[:10],
            "amount": amount, "counterparty": str(counterparty or ""),
            "iban": normalize_iban(_invoice_field(invoice, "iban", "IBAN") or ""),
            "direction": str(_invoice_field(invoice, "direction", "tipo") or "").lower()}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in LEGAL_FORMS}


def _number_in(number: str, text: str) -> bool:
    """
    The invoice number appears in the text as a whole token (12/2024 also as 12-2024 or 122024 is not). A short
    plain number (1-3 digits) counts only after an invoice word (fattura, ft, fatt, nr, invoice, inv, n.).
    """
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", number or "") if p]
    if not parts:
        return False
    pattern = r"[^A-Za-z0-9]?".join(re.escape(p) for p in parts)
    if len(parts) == 1 and parts[0].isdigit() and len(parts[0]) <= 3:
        pattern = rf"(?:fattura|fatt|ft|fat|nr|n|no|invoice|inv|rechnung|facture)\.?\s*(?:n\.?|nr\.?|no\.?)?\s*0*{pattern}"
    return bool(re.search(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])", text, re.IGNORECASE))


def _days(a: str, b: str) -> int | None:
    try:
        return (date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days
    except ValueError:
        return None


def _score(movement: Movement, invoice: dict) -> tuple[int, list[str]]:
    reasons = []
    score = 0
    amount = invoice["amount"]
    paid = abs(movement.amount)
    if invoice["direction"] in ("issued", "sale", "attiva", "emessa", "out") and movement.amount < 0:
        return 0, []
    if invoice["direction"] in ("received", "purchase", "passiva", "ricevuta", "in") and movement.amount > 0:
        return 0, []
    if amount is not None:
        if same_amount(paid, abs(amount)):
            score += 50
            reasons.append("same amount")
        elif abs(amount) and abs(paid - abs(amount)) <= max(Decimal("15"), abs(amount) * Decimal("0.01")):
            score += 20
            reasons.append(f"amount differs by {fmt_amount(paid - abs(amount))} (fees / discount?)")
    text = " ".join((movement.description, movement.reference, movement.bank_reference))
    if _number_in(invoice["number"], text):
        score += 30
        reasons.append(f"invoice number {invoice['number']} in the description")
    if invoice["iban"] and invoice["iban"] == movement.counterparty_iban:
        score += 20
        reasons.append("same IBAN")
    names = _words(invoice["counterparty"])
    if names:
        found = names & _words(movement.counterparty + " " + movement.description)
        if found:
            share = len(found) / len(names)
            score += 20 if share >= 0.5 else 10
            reasons.append(f"counterparty words {', '.join(sorted(found))}")
    if movement.date and invoice["date"]:
        gap = _days(movement.date, invoice["date"])
        if gap is not None:
            if gap < -5:
                score -= 15
                reasons.append("paid before the invoice date")
            elif gap <= 400:
                due_gap = _days(movement.date, invoice["due"]) if invoice["due"] else None
                score += 10 if due_gap is None or abs(due_gap) <= 45 else 5
    return score, reasons


def match_movements(movements: list[Movement], invoices: list[dict], threshold: int = 50) -> dict:
    """
    {"matches": [(movement, [invoice...], score, confidence, reasons)], "unmatched_movements": [...],
     "open_invoices": [...]}: the best pairs first, each movement and invoice used once; a movement whose
    description names several invoices whose totals add up to its amount settles them together.
    """
    normalized = [(index, normalize_invoice(invoice), invoice) for index, invoice in enumerate(invoices)]
    used_invoices: set[int] = set()
    used_movements: set[int] = set()
    matches = []
    # one movement for several invoices named in it
    for m_index, movement in enumerate(movements):
        text = " ".join((movement.description, movement.reference))
        named = [(i, n, raw) for i, n, raw in normalized
                 if i not in used_invoices and n["amount"] is not None and _number_in(n["number"], text)]
        if len(named) >= 2 and same_amount(sum((abs(n["amount"]) for _, n, _ in named), Decimal(0)),
                                           abs(movement.amount)):
            matches.append((movement, [raw for _, _, raw in named], 90, "high",
                            [f"pays {len(named)} invoices named in the description, totals add up"]))
            used_movements.add(m_index)
            used_invoices.update(i for i, _, _ in named)
    candidates = []
    for m_index, movement in enumerate(movements):
        if m_index in used_movements:
            continue
        for i_index, invoice, raw in normalized:
            if i_index in used_invoices:
                continue
            score, reasons = _score(movement, invoice)
            if score >= threshold:
                candidates.append((score, m_index, i_index, reasons))
    for score, m_index, i_index, reasons in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if m_index in used_movements or i_index in used_invoices:
            continue
        used_movements.add(m_index)
        used_invoices.add(i_index)
        confidence = "high" if score >= 80 else "medium" if score >= 65 else "low"
        matches.append((movements[m_index], [normalized[i_index][2]], score, confidence, reasons))
    return {"matches": matches,
            "unmatched_movements": [m for i, m in enumerate(movements) if i not in used_movements],
            "open_invoices": [raw for i, _, raw in normalized if i not in used_invoices]}


def describe_matching(result: dict, max_listed: int = 50, mask: bool = True) -> str:
    """The matching in words; the IBANs inside the movement texts masked unless mask is False."""
    def line(movement: Movement) -> str:
        return mask_ibans(movement.line()) if mask else movement.line()

    def invoice_text(invoice: dict) -> str:
        n = normalize_invoice(invoice)
        return (f"invoice {n['number'] or '?'} of {n['date'] or '?'} {fmt_amount(n['amount'])}"
                + (f" {n['counterparty'][:40]}" if n["counterparty"] else ""))

    out = [f"Matching: {len(result['matches'])} movements matched, {len(result['unmatched_movements'])} movements "
           f"without invoice, {len(result['open_invoices'])} invoices without payment"]
    for movement, invoices, score, confidence, reasons in result["matches"][:max_listed]:
        out.append(f"  [{confidence}, score {score}] {line(movement)}")
        out.append(f"      -> {'; '.join(invoice_text(i) for i in invoices)} ({'; '.join(reasons)})")
    if result["unmatched_movements"]:
        out.append("Movements without a matching invoice:")
        out += [f"  - {line(m)}" for m in result["unmatched_movements"][:max_listed]]
    if result["open_invoices"]:
        out.append("Invoices without a matching movement:")
        out += [f"  - {invoice_text(i)}" for i in result["open_invoices"][:max_listed]]
    out.append("Low-confidence matches need a human check. " + NOTICE)
    return "\n".join(out)
