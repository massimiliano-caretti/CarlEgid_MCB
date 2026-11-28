"""The description of an invoice and the summary table of several."""

from __future__ import annotations


from engine.formats.fiscal import codes

from engine.formats.fiscal.fatturapa.model import _money, _rate, _round
from engine.formats.fiscal.fatturapa.check import counts
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.fiscal.fatturapa.model import Invoice


def describe_invoice(invoice: Invoice, max_lines: int = 200) -> str:
    kind = "simplified invoice" if invoice.kind == "simplified" else (
        "to a public administration" if invoice.version == "FPA12" else "to private parties")
    out = [f"FatturaPA {invoice.version or '?'} ({kind}) - {invoice.source or 'file'}"]
    if invoice.signature:
        out.append(f"  {invoice.signature}")
    t = invoice.transmission
    out.append(f"Transmission: by {t.get('country', '')}{t.get('id', '')}, progressive {t.get('progressive') or '-'}, "
               f"recipient code {t.get('recipient_code') or '-'}" + (f", PEC {t['pec']}" if t.get("pec") else ""))
    out.append(f"Supplier: {invoice.supplier.line()}")
    out.append(f"Customer: {invoice.customer.line()}")
    if invoice.issuer:
        out.append(f"Issued by: {'the customer' if invoice.issuer == 'CC' else 'a third party'} on behalf of the supplier")
    for number, body in enumerate(invoice.bodies, 1):
        out.append("")
        out.append(f"Document {number}/{len(invoice.bodies)}: {body.doc_type} "
                   f"{codes.DOCUMENT_TYPES.get(body.doc_type, '(unknown type)')} no. {body.number} of {body.date}, "
                   f"currency {body.currency}")
        for reason in body.reasons[:5]:
            out.append(f"  Reason: {reason[:300]}")
        for label, values in (("Linked invoices", body.linked), ("Orders", body.orders), ("Delivery notes (DDT)", body.ddt)):
            if values:
                out.append(f"  {label}: {', '.join(values[:10])}")
        out.append(f"  Lines ({len(body.lines)}):")
        for line in body.lines[:max_lines]:
            if invoice.kind == "simplified":
                vat = f"VAT {_money(line.vat_amount)}" if line.vat_amount is not None else f"VAT {_rate(line.rate)}"
                out.append(f"    {line.number}. {line.description[:160]} - {_money(line.total)} (VAT included), {vat}"
                           + (f" {line.nature}" if line.nature else ""))
                continue
            quantity = f"{line.quantity.normalize():f} {line.unit} x ".replace("  ", " ") if line.quantity is not None else ""
            discount = "".join(f", {k} {f'{p.normalize():f}%' if p is not None else _money(a)}" for k, p, a in line.discounts)
            out.append(f"    {line.number}. {line.description[:160]} - {quantity}{_money(line.unit_price)}{discount} = "
                       f"{_money(line.total)}, VAT {_rate(line.rate)}" + (f" {line.nature}" if line.nature else "")
                       + (" [withholding]" if line.withholding else ""))
        if len(body.lines) > max_lines:
            out.append(f"    ... {len(body.lines) - max_lines} more lines")
        for fund in body.funds:
            out.append(f"  Pension fund: {fund.kind} {codes.PENSION_FUNDS.get(fund.kind, '')} {_rate(fund.rate)} of "
                       f"{_money(fund.base)} = {_money(fund.amount)}, VAT {_rate(fund.vat_rate)}"
                       + (f" {fund.nature}" if fund.nature else "") + (" [withholding]" if fund.withholding else ""))
        if body.summary:
            out.append("  VAT summary:")
            for row in body.summary:
                out.append(f"    {_rate(row.rate)}{' ' + row.nature + ' ' + codes.NATURES.get(row.nature, '') if row.nature else ''}: "
                           f"taxable {_money(row.taxable)}, VAT {_money(row.tax)}"
                           + (f", VAT due {codes.VAT_DUE.get(row.vat_due, row.vat_due)}" if row.vat_due else "")
                           + (f", ref. {row.reference[:100]}" if row.reference else ""))
        for item in body.withholdings:
            out.append(f"  Withholding: {item.kind} {codes.WITHHOLDING_TYPES.get(item.kind, '')} {_rate(item.rate)} = "
                       f"{_money(item.amount)} (payment reason {item.reason or '-'})")
        if body.has_stamp:
            out.append(f"  Stamp duty: virtual {body.stamp_virtual or '-'}, amount {_money(body.stamp_amount)}")
        out.append(f"  Totals: taxable {_money(body.taxable_total)}, VAT {_money(body.tax_total)}, document total "
                   f"{_money(body.total) if body.total is not None else _money(body.computed_total) + ' (computed)'}"
                   + (f", net to pay {_money(body.net_to_pay)}" if invoice.kind == "ordinary" else ""))
        if body.payments:
            out.append(f"  Payment ({codes.PAYMENT_CONDITIONS.get(body.payment_conditions, body.payment_conditions or '-')}):")
            for p in body.payments[:20]:
                out.append(f"    {p.method} {codes.PAYMENT_METHODS.get(p.method, '')}, due {p.due or '-'}, {_money(p.amount)}"
                           + (f", IBAN {p.iban}" if p.iban else "") + (f", to {p.beneficiary}" if p.beneficiary else ""))
        for attachment in body.attachments:
            out.append(f"  Attachment: {attachment['name']} ({attachment['format'] or '?'}"
                       f"{', ' + attachment['compression'] if attachment['compression'] else ''}, ~{attachment['bytes'] // 1024} KB)"
                       + (f" - {attachment['description']}" if attachment["description"] else ""))
    errors, warnings = counts(invoice.issues)
    out.append("")
    out.append(f"Checks ({codes.SPEC_VERSION}): {errors} errors, {warnings} warnings")
    out.extend(f"  {issue.text()}" for issue in invoice.issues)
    return "\n".join(out)


SUMMARY_HEADER = ["file", "type", "number", "date", "currency", "supplier", "supplier VAT", "customer",
                  "customer VAT / CF", "taxable", "VAT", "total", "withholding", "stamp duty", "net to pay",
                  "due dates", "errors", "warnings"]


def summary_rows(invoices: list[Invoice]) -> list[list]:
    """One row per document (an invoice file can hold several bodies): numbers as floats for the spreadsheet."""
    rows = []
    for invoice in invoices:
        errors, warnings = counts(invoice.issues)
        for body in invoice.bodies:
            total = body.total if body.total is not None else body.computed_total
            rows.append([invoice.source, body.doc_type, body.number, body.date, body.currency, invoice.supplier.name,
                         invoice.supplier.vat or invoice.supplier.tax_code, invoice.customer.name,
                         invoice.customer.vat or invoice.customer.tax_code, float(_round(body.taxable_total)),
                         float(_round(body.tax_total)), float(_round(total)), float(_round(body.withholding_total)),
                         float(body.stamp_amount or 0), float(_round(body.net_to_pay)),
                         " ".join(p.due for p in body.payments if p.due), errors, warnings])
    return rows
