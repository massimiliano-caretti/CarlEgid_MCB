"""
Model-facing definition of fiscal_files (engine/tools/formats/fiscal.py): description, input schema and the flat
`action` catalogue. The invoice shape is the one engine/formats/fiscal/fatturapa_write.py reads (its module text);
the F24 shape the one engine/formats/fiscal/ade.check_f24 reads: change them together.
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

ACTIONS = ("read", "summary", "create_invoice", "check_f24")

DESCRIPTION = (
    "Italian tax files, checked locally. action: read (path: FatturaPA .xml / .xml.p7m, .zip or "
    "folder of invoices, SdI receipt, LIPE / receipts XML, CU / 770 / F24 file: view + checks); summary (one row per "
    "invoice -> CSV + XLSX); create_invoice (checked FatturaPA XML; errors: nothing written; not sent); check_f24 "
    "(F24 totals and formats). Arguments: find_tools 'fiscal_files <action>'. Codice fiscale / IBANs masked. Bank / "
    "XBRL: financial_files. Technical checks, not tax advice; confidential."
)

_TEXT = {"type": "string"}
_AMOUNT = {"type": ["number", "string"]}
_ADDRESS = {"type": "object", "description": "Address (Sede)", "properties": {
    "street": {**_TEXT, "description": "Street"}, "number": {**_TEXT, "description": "House number"},
    "cap": {**_TEXT, "description": "Postal code (CAP)"}, "city": {**_TEXT, "description": "Comune"},
    "province": {**_TEXT, "description": "Province, 2 letters"},
    "country": {**_TEXT, "default": "IT", "description": "Country, 2 letters"}}}
_PARTY_FIELDS = {
    "vat": {**_TEXT, "description": "VAT number, e.g. IT01234567890 (required for the supplier)"},
    "tax_code": {**_TEXT, "description": "Codice fiscale"},
    "name": {**_TEXT, "description": "Company name (or first_name + last_name)"},
    "first_name": {**_TEXT, "description": "Person's first name"},
    "last_name": {**_TEXT, "description": "Person's last name"},
    "address": _ADDRESS,
}
_SUPPLIER = {"type": "object", "description": "Cedente / prestatore", "properties": {
    **_PARTY_FIELDS,
    "regime": {**_TEXT, "default": "RF01", "description": "Fiscal regime code RF01..RF19"},
    "rea": {"type": "object", "description": "REA registration", "properties": {
        "office": {**_TEXT, "description": "Province of the office, 2 letters"},
        "number": {**_TEXT, "description": "REA number"},
        "status": {**_TEXT, "default": "LN", "description": "LN (not in liquidation) or LS"}}}}}
_LINE = {"type": "object", "description": "One invoice line", "properties": {
    "description": {**_TEXT, "description": "Line text (required)"},
    "quantity": {**_AMOUNT, "description": "Quantity (omitted: none, total = unit price)"},
    "unit": {**_TEXT, "description": "Unit of measure"},
    "unit_price": {**_AMOUNT, "description": "Unit price before VAT (\"price\" is accepted too)"},
    "vat_rate": {**_AMOUNT, "default": 22, "description": "VAT %; 0 needs nature"},
    "nature": {**_TEXT, "description": "VAT nature N1 .. N7 when vat_rate is 0"},
    "reference": {**_TEXT, "description": "Legal reference of the nature (RiferimentoNormativo)"},
    "withholding": {"type": "boolean", "default": False, "description": "Line subject to withholding"},
    "discount_percent": {**_AMOUNT, "description": "Discount %"},
    "discount_amount": {**_AMOUNT, "description": "Discount per unit (when no discount_percent)"},
    "code": {**_TEXT, "description": "Item code"},
    "period_start": {**_TEXT, "format": "date", "description": "Service period start YYYY-MM-DD"},
    "period_end": {**_TEXT, "format": "date", "description": "Service period end YYYY-MM-DD"}}}

INVOICE = {
    "type": "object",
    "description": "create_invoice: the invoice description (everything not given is computed)",
    "properties": {
        "format": {"type": "string", "enum": ["FPR12", "FPA12"], "default": "FPR12",
                   "description": "FPR12 private parties, FPA12 public administration"},
        "document": {"type": "object", "description": "Document data", "properties": {
            "type": {**_TEXT, "default": "TD01", "description": "TipoDocumento (ordinary types, e.g. TD01, TD04)"},
            "date": {**_TEXT, "format": "date", "description": "YYYY-MM-DD"},
            "number": {**_TEXT, "description": "Invoice number"},
            "currency": {**_TEXT, "default": "EUR", "description": "Currency code"},
            "reasons": {"type": "array", "items": _TEXT, "description": "Causale lines"},
            "rounding": {**_AMOUNT, "description": "Rounding amount"}}},
        "lines": {"type": "array", "items": _LINE, "description": "The lines (one or more)"},
        "supplier": _SUPPLIER,
        "customer": {"type": "object", "description": "Cessionario / committente: vat or tax_code",
                     "properties": _PARTY_FIELDS},
        "progressive": {**_TEXT, "default": "00001", "description": "ProgressivoInvio (also the file name suffix)"},
        "transmitter": {"type": "object", "description": "Transmitter (omitted: the supplier's VAT number)",
                        "properties": {"country": {**_TEXT, "default": "IT", "description": "Country, 2 letters"},
                                       "id": {**_TEXT, "description": "Fiscal id of the transmitter"}}},
        "recipient_code": {**_TEXT, "description": "CodiceDestinatario (omitted: 0000000 for FPR12; FPA12: the "
                                                   "6-character office code)"},
        "pec": {**_TEXT, "description": "Recipient's PEC address"},
        "withholding": {"type": "object", "description": "Ritenuta on the lines marked withholding", "properties": {
            "type": {**_TEXT, "default": "RT01", "description": "RT01 .. RT06"},
            "rate": {**_AMOUNT, "default": 20, "description": "Rate %"},
            "amount": {**_AMOUNT, "description": "Amount (omitted: computed)"},
            "reason": {**_TEXT, "default": "A", "description": "CausalePagamento"}}},
        "pension_fund": {"type": "object", "description": "Cassa previdenziale", "properties": {
            "type": {**_TEXT, "default": "TC22", "description": "TC01 .. TC22"},
            "rate": {**_AMOUNT, "default": 4, "description": "Rate %"},
            "vat_rate": {**_AMOUNT, "default": 22, "description": "VAT % on the contribution; 0 needs nature"},
            "nature": {**_TEXT, "description": "VAT nature when vat_rate is 0"},
            "withholding": {"type": "boolean", "default": False, "description": "Subject to withholding"}}},
        "stamp_duty": {"type": ["boolean", "object"],
                       "description": "true = 2.00 EUR virtual stamp; {charge_to_customer: true} also adds it as a "
                                      "line (N1)",
                       "properties": {"charge_to_customer": {"type": "boolean", "description": "Charge the stamp"}}},
        "vat_due": {"type": "string", "enum": ["I", "D", "S"],
                    "description": "VAT due: I immediate, D deferred, S split payment (omitted: S for FPA12, else I)"},
        "payment": {"type": "object", "description": "Payment data", "properties": {
            "conditions": {**_TEXT, "default": "TP02", "description": "TP01 instalments, TP02 full, TP03 advance"},
            "method": {**_TEXT, "default": "MP05", "description": "ModalitaPagamento, e.g. MP05 bank transfer"},
            "due_date": {**_TEXT, "format": "date", "description": "YYYY-MM-DD"},
            "amount": {**_AMOUNT, "description": "Amount (omitted: the net to pay)"},
            "iban": {**_TEXT, "description": "IBAN"},
            "beneficiary": {**_TEXT, "description": "Beneficiary"}}},
    },
}

F24 = {
    "type": "object",
    "description": "check_f24: the F24 form",
    "properties": {
        "taxpayer_cf": {**_TEXT, "description": "Taxpayer's codice fiscale"},
        "sections": {"type": "array", "description": "The sections (one or more)", "items": {
            "type": "object", "properties": {
                "section": {**_TEXT, "default": "erario",
                            "description": "erario, inps, regioni, imu, inail, altri or accise"},
                "rows": {"type": "array", "description": "The rows", "items": {"type": "object", "properties": {
                    "code": {**_TEXT, "description": "Tax code (4 characters for erario / imu / regioni)"},
                    "year": {**_TEXT, "description": "Reference year, 4 digits"},
                    "installment": {**_TEXT, "description": "Instalment / month, 4 digits NNRR or 00MM"},
                    "debit": {**_AMOUNT, "description": "Amount due"},
                    "credit": {**_AMOUNT, "description": "Amount offset"}}}},
                "balance": {**_AMOUNT, "description": "Declared section balance, checked"}}}},
        "balance": {**_AMOUNT, "description": "Declared final balance, checked"},
    },
}

# the full argument schemas: the catalogue (find_tools) shows them and validation merges them in (operation_schema)
PROPERTIES: dict[str, Any] = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "read / summary: a file, .zip or folder"},
    "paths": {"type": "array", "items": {"type": "string"}, "description": "summary: more files / folders"},
    "invoice": INVOICE,
    "f24": F24,
    "name": {"type": "string", "default": "invoices_summary",
             "description": "summary: output file name without extension"},
}


def _s(description: str) -> dict:
    return {"type": "string", "description": description}


def _amount(description: str) -> dict:
    return {**_AMOUNT, "description": description}


# model-facing: the main keys only; the full shapes are in the catalogue, which validation merges in
INVOICE_BRIEF = {"type": "object", "description": "create_invoice: format, supplier, customer, document, lines, "
                 "withholding, pension_fund, stamp_duty, vat_due, payment", "properties": {
                     "lines": {"type": "array", "description": "Lines", "items": {"type": "object", "properties": {
                         "description": _s("Text"), "unit_price": _amount("Net price"),
                         "vat_rate": {**_AMOUNT, "default": 22, "description": "VAT %"}}}}}}
F24_BRIEF = {"type": "object", "description": "check_f24: taxpayer_cf, sections, balance", "properties": {
    "sections": {"type": "array", "description": "{section, rows: [{code, year, installment, debit, credit}], balance}",
                 "items": {"type": "object", "properties": {"section": {**_TEXT, "default": "erario",
                                                                           "description": "erario, inps..."}}}}}}

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {**brief_properties(PROPERTIES, {"action": "Action", "path": "A file, .zip or folder",
                                                   "paths": "summary: more", "name": "summary: output name"}),
                   "invoice": INVOICE_BRIEF, "f24": F24_BRIEF},
    "required": ["action"],
}


def _action(*names: str, required: tuple[str, ...] = ()) -> dict:
    """The flat argument schema of one action."""
    return {"type": "object", "properties": {name: PROPERTIES[name] for name in names},
            "required": list(required)}


OPERATIONS = {
    "read": OperationSpec("Readable view and checks of one tax file, zip or folder", _action("path", required=("path",))),
    "summary": OperationSpec("One row per invoice -> CSV + XLSX in the outputs folder", _action("path", "paths", "name")),
    "create_invoice": OperationSpec("A checked FatturaPA XML from the invoice description (not sent). invoice = "
                                    "{format, document {type, date, number, currency, reasons}, lines [{description, "
                                    "quantity, unit_price, vat_rate, nature, withholding, discount_percent}], supplier "
                                    "{vat, tax_code, name | first_name + last_name, address, regime, rea}, customer, "
                                    "withholding, pension_fund, stamp_duty, vat_due, payment, progressive, "
                                    "transmitter, recipient_code, pec}",
                                    _action("invoice", required=("invoice",))),
    "check_f24": OperationSpec("Totals and field formats of F24 rows", _action("f24", required=("f24",))),
}

# read / check_f24 only read; summary and create_invoice write new files into the outputs folder; offline
ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
