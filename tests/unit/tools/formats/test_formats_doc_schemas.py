"""
Input schemas of the document-format tools (engine/tools/formats: fiscal_files, financial_files, mail_archive,
calendar_contacts, word_revisions, pdf_redaction_check, digital_signature, pec_mail, pct_check, legislation,
read_health_file) as the real contract under strict validation, after the TM-4 trim (short model-facing schemas, the
full shapes in the operation catalogues):

  - the calls real models make (the catalogue / docstring examples, the existing tool tests) still pass, also with the
    alias forms run() maps (a JSON string for a list, one edit / box object for a list, "no" for a flag...) and the
    values run() clamps or defaults (TM-5: 0, negative, another view / action value);
  - wrong shapes (wrong type, missing required, unknown operation) are refused and the violation names the field;
  - the description lint is clean for every tool;
  - run() executes the dict the validation returns for the forms this branch opened (offline, temp dirs only).
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.tools.formats.finance import FinancialFilesTool
from engine.tools.formats.fiscal import FiscalFilesTool
from engine.tools.formats.health import ReadHealthFileTool
from engine.tools.formats.legal_documents import PdfRedactionCheckTool, WordRevisionsTool
from engine.tools.formats.legislation import LegislationTool
from engine.tools.formats.pim import CalendarContactsTool, MailArchiveTool
from engine.tools.formats.signatures import DigitalSignatureTool, PctCheckTool, PecMailTool
from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.operations import operation_help, operation_specs
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

TOOLS = [FiscalFilesTool(), FinancialFilesTool(), MailArchiveTool(), CalendarContactsTool(), WordRevisionsTool(),
         PdfRedactionCheckTool(), DigitalSignatureTool(), PecMailTool(), PctCheckTool(), LegislationTool(),
         ReadHealthFileTool()]


def checked(tool, arguments):
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


def violations(tool, arguments) -> list[str]:
    return checked(tool, arguments).violations


INVOICE = {
    "format": "FPR12",
    "supplier": {"vat": "IT01234567890", "name": "Studio Rossi", "regime": "RF01",
                 "address": {"street": "Via Roma", "number": "1", "cap": "20100", "city": "Milano", "province": "MI"}},
    "customer": {"tax_code": "RSSMRA80A01F205X", "first_name": "Mario", "last_name": "Rossi",
                 "address": {"street": "Via Verdi", "cap": "00100", "city": "Roma", "province": "RM"}},
    "document": {"type": "TD01", "date": "2026-10-09", "number": "12/2026", "reasons": ["Consulenza"]},
    "lines": [{"description": "Consulenza", "quantity": 2, "unit_price": "150.00", "vat_rate": 22,
               "withholding": True},
              {"description": "Spese", "price": 10, "vat_rate": 0, "nature": "N1", "discount_percent": "10"}],
    "withholding": {"type": "RT01", "rate": 20, "reason": "A"},
    "pension_fund": {"type": "TC22", "rate": 4, "vat_rate": 22},
    "stamp_duty": True,
    "vat_due": "I",
    "payment": {"method": "MP05", "due_date": "2026-11-09", "iban": "IT60X0542811101000000123456"},
}
F24 = {"taxpayer_cf": "RSSMRA80A01F205X", "balance": "1.234,00",
       "sections": [{"section": "erario", "rows": [{"code": "4001", "year": "2025", "installment": "0101",
                                                    "debit": 1234}], "balance": 1234}]}
TRANSFER = {"debtor": {"name": "ACME srl", "iban": "IT60X0542811101000000123456", "bic": "BPMOIT22XXX"},
            "execution_date": "2026-10-20", "batch_booking": False,
            "payments": [{"name": "Fornitore", "iban": "DE89370400440532013000", "amount": "1.234,50",
                          "remittance": "Fattura 12", "end_to_end_id": "E2E-1"}]}
EVENTS = [{"summary": "Flight", "start": "2026-11-03T07:10", "duration_minutes": 95, "timezone": "Europe/Rome",
           "recurrence": "FREQ=WEEKLY;BYDAY=MO", "alarm_minutes": 30,
           "attendees": ["ada@example.org", {"email": "alan@example.org", "name": "Alan"}]},
          {"title": "Stand-up", "start": "2026-11-04T09:00", "recurrence": {"freq": "HOURLY", "count": 3}}]
CONTACTS = [{"name": "Ada Lovelace", "organization": "Engines", "phones": "+39 333 1234567",
             "emails": [{"value": "ada@example.org", "type": "work"}], "addresses": ["Via Roma 1, Milano"],
             "birthday": "1815-12-10"}]


# ---------------------------------------------------------------------------
# Calls real models make (and values run() clamps, defaults or maps) pass
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool, arguments", [
    (FiscalFilesTool(), {"action": "read", "path": "fattura.xml.p7m"}),
    (FiscalFilesTool(), {"action": "READ", "path": "invoices.zip"}),
    (FiscalFilesTool(), {"action": "summary", "path": "fatture", "paths": "altre.zip", "name": "q3"}),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": INVOICE}),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": json.dumps(INVOICE)}),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": {**INVOICE, "format": "fpa12",
                                                                 "stamp_duty": {"charge_to_customer": True}}}),
    (FiscalFilesTool(), {"action": "check_f24", "f24": F24}),
    (FinancialFilesTool(), {"path": "estratto.xml"}),                                  # action defaults to read
    (FinancialFilesTool(), {"action": "read", "path": "bilancio.xbrl", "show_identifiers": "true"}),
    (FinancialFilesTool(), {"action": "compare", "paths": ["2025.xbrl", "2026.xbrl"]}),
    (FinancialFilesTool(), {"action": "match", "paths": ["conto.sta"],
                            "invoices": [{"number": "1", "date": "2026-10-01", "amount": "1.234,50",
                                          "counterparty": "Rossi", "direction": "issued", "numero": "1"}]}),
    (FinancialFilesTool(), {"action": "match", "path": "conto.sta", "invoices": json.dumps([{"amount": 10}])}),
    (FinancialFilesTool(), {"action": "match", "path": "conto.sta", "invoices_path": "fatture.json"}),
    (FinancialFilesTool(), {"action": "create_transfer", "transfer": TRANSFER, "filename": "bonifici"}),
    (FinancialFilesTool(), {"action": "create_transfer", "transfer": json.dumps(TRANSFER)}),
    (MailArchiveTool(), {"path": "inbox.mbox"}),
    (MailArchiveTool(), {"path": "inbox.mbox", "action": "search", "query": "budget", "from": "anna",
                         "since": "2026-10-01", "until": "2026-10-31"}),
    (MailArchiveTool(), {"path": "inbox.pst", "action": "message", "message": "3"}),
    (MailArchiveTool(), {"path": "inbox.mbox", "action": "thread", "message": 0}),       # run(): "no message #0"
    (CalendarContactsTool(), {"action": "read", "path": "agenda.ics"}),
    (CalendarContactsTool(), {"action": "create_events", "events": EVENTS, "name": "trip"}),
    (CalendarContactsTool(), {"action": "add_events", "path": "trip.ics", "events": json.dumps(EVENTS)}),
    (CalendarContactsTool(), {"action": "create_contacts", "contacts": CONTACTS, "version": 4.0}),
    (CalendarContactsTool(), {"action": "create_contacts", "contacts": json.dumps(CONTACTS), "version": "2.1"}),
    (WordRevisionsTool(), {"path": "lease.docx"}),                                    # action defaults to describe
    (WordRevisionsTool(), {"action": "describe", "path": "lease.docx", "view": "accept"}),
    (WordRevisionsTool(), {"action": "describe", "path": "lease.docx", "view": "clean"}),   # run(): another = marked
    (WordRevisionsTool(), {"action": "compare", "path": "v1.docx", "other_text": "New text", "author": "Avv. B"}),
    (WordRevisionsTool(), {"action": "apply_edits", "path": "lease.docx",
                           "edits": [{"find": "euro", "replace": "EUR", "occurrence": "all"},
                                     {"find": "tenant", "comment": "Check", "occurrence": 0},
                                     {"find": "month", "insert_after": " (12 per year)"}]}),
    (WordRevisionsTool(), {"action": "apply_edits", "path": "lease.docx", "edits": {"find": "euro", "delete": True}}),
    (WordRevisionsTool(), {"action": "apply_edits", "path": "lease.docx",
                           "edits": json.dumps([{"find": "euro", "replace": "EUR"}])}),
    (PdfRedactionCheckTool(), {"path": "brief.pdf"}),                                  # action defaults to check
    (PdfRedactionCheckTool(), {"action": "clean", "path": "brief.pdf", "terms": "born 1970",
                               "boxes": [{"page": 1, "rect": [72, 700, 300, 720]}], "strip_metadata": False}),
    (PdfRedactionCheckTool(), {"action": "clean", "path": "brief.pdf", "boxes": {"page": 2, "rect": [0, 0, 10, 10]},
                               "remove_hidden": "no", "remove_javascript": "off", "filename": "brief_safe"}),
    (DigitalSignatureTool(), {"path": "contratto.pdf.p7m"}),
    (DigitalSignatureTool(), {"path": "contratto.pdf.p7m", "action": "EXTRACT", "show_identifiers": "true"}),
    (DigitalSignatureTool(), {"path": "a.p7s", "content": "a.pdf", "action": "check", "check_revocation": True}),
    (PecMailTool(), {"path": "posta.eml"}),
    (PecMailTool(), {"paths": "ricevuta.eml", "action": "chain"}),
    (PecMailTool(), {"path": "pec", "action": "extract", "show_identifiers": False}),
    (PctCheckTool(), {"path": "deposito.zip", "main": "atto.pdf"}),
    (PctCheckTool(), {"action": "receipts", "paths": ["r1.eml", "r2.eml"]}),
    (PctCheckTool(), {"action": "busta", "path": "deposito"}),                         # run(): another = envelope
    (LegislationTool(), {"path": "legge.xml", "article": 5}),
    (LegislationTool(), {"path": "legge_2020.akn", "compare_with": "legge_2024.akn", "article": "2-bis"}),
    (ReadHealthFileTool(), {"path": "sleep.edf", "channels": ["Fp1", 2], "start_s": -5, "duration_s": 0}),
    (ReadHealthFileTool(), {"path": "rec.hea", "duration_s": 1e9, "plot": "false", "annotator": "atr"}),
    (ReadHealthFileTool(), {"path": "adt.hl7", "view": "SEGMENTS", "show_identifiers": True}),
    (ReadHealthFileTool(), {"path": "adt.hl7", "view": "raw"}),                       # run(): another = summary
])
def test_real_calls_pass_strict_validation(tool, arguments):
    assert violations(tool, arguments) == []


@pytest.mark.parametrize("freq", ["secondly", "minutely", "hourly", "daily", "weekly", "monthly", "yearly"])
def test_every_frequency_the_calendar_writer_accepts_passes(freq):
    # TM-5: ics._recurrence accepts every RRULE frequency (FREQ_UNITS); the schema refused hourly / minutely before
    events = [{"summary": "Check", "start": "2026-11-04T09:00", "recurrence": {"freq": freq, "count": 2}}]
    assert violations(CalendarContactsTool(), {"action": "create_events", "events": events}) == []


# ---------------------------------------------------------------------------
# Wrong shapes are refused, and the violation names the field
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool, arguments, field", [
    (FiscalFilesTool(), {"path": "fattura.xml"}, "action"),
    (FiscalFilesTool(), {"action": "delete", "path": "fattura.xml"}, "action"),
    (FiscalFilesTool(), {"action": "read"}, "path"),
    (FiscalFilesTool(), {"action": "create_invoice"}, "invoice"),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": {**INVOICE, "format": "FPX99"}}, "format"),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": {**INVOICE, "vat_due": "X"}}, "vat_due"),
    (FiscalFilesTool(), {"action": "create_invoice", "invoice": {**INVOICE, "lines": [{"withholding": [1]}]}},
     "withholding"),
    (FiscalFilesTool(), {"action": "check_f24", "f24": {"sections": {"section": "erario"}}}, "sections"),
    (FiscalFilesTool(), {"action": "summary", "paths": {"a": 1}}, "paths"),
    (FinancialFilesTool(), {"action": "wire", "path": "x.xml"}, "action"),
    (FinancialFilesTool(), {"action": "create_transfer"}, "transfer"),
    (FinancialFilesTool(), {"action": "create_transfer", "transfer": {**TRANSFER, "payments": [1]}}, "payments"),
    (FinancialFilesTool(), {"action": "read", "path": "x.xml", "show_identifiers": "maybe"}, "show_identifiers"),
    (MailArchiveTool(), {"action": "overview"}, "path"),
    (MailArchiveTool(), {"path": "inbox.mbox", "action": "delete"}, "action"),
    (MailArchiveTool(), {"path": "inbox.mbox", "action": "thread"}, "message"),
    (MailArchiveTool(), {"path": "inbox.mbox", "action": "message", "message": "third"}, "message"),
    (CalendarContactsTool(), {"events": EVENTS}, "action"),
    (CalendarContactsTool(), {"action": "sync"}, "action"),
    (CalendarContactsTool(), {"action": "create_events"}, "events"),
    (CalendarContactsTool(), {"action": "add_events", "events": EVENTS}, "path"),
    (CalendarContactsTool(), {"action": "create_events", "events": [{"summary": "No start"}]}, "start"),
    (CalendarContactsTool(), {"action": "create_events",
                              "events": [{"start": "2026-11-04", "recurrence": {"freq": "fortnightly"}}]}, "freq"),
    (CalendarContactsTool(), {"action": "create_contacts", "contacts": CONTACTS, "version": "5.0"}, "version"),
    (WordRevisionsTool(), {"action": "describe"}, "path"),
    (WordRevisionsTool(), {"action": "merge", "path": "a.docx"}, "action"),
    (WordRevisionsTool(), {"action": "apply_edits", "path": "a.docx"}, "edits"),
    (WordRevisionsTool(), {"action": "apply_edits", "path": "a.docx", "edits": [{"find": "x", "occurrence": [1]}]},
     "occurrence"),
    (PdfRedactionCheckTool(), {"action": "clean"}, "path"),
    (PdfRedactionCheckTool(), {"action": "redact", "path": "a.pdf"}, "action"),
    (PdfRedactionCheckTool(), {"action": "clean", "path": "a.pdf", "boxes": [{"page": "first"}]}, "page"),
    (DigitalSignatureTool(), {"action": "verify"}, "path"),
    (DigitalSignatureTool(), {"path": "a.p7m", "check_revocation": "maybe"}, "check_revocation"),
    (PecMailTool(), {"path": "a.eml", "show_identifiers": "maybe"}, "show_identifiers"),
    (PecMailTool(), {"paths": {"a": 1}}, "paths"),
    (PctCheckTool(), {"paths": {"a": 1}}, "paths"),
    (LegislationTool(), {"article": "5"}, "path"),
    (ReadHealthFileTool(), {"view": "summary"}, "path"),
    (ReadHealthFileTool(), {"path": "a.edf", "start_s": "the beginning"}, "start_s"),
    (ReadHealthFileTool(), {"path": "a.edf", "channels": {"Fp1": 1}}, "channels"),
])
def test_wrong_shapes_are_refused_naming_the_field(tool, arguments, field):
    found = violations(tool, arguments)
    assert found and any(field in line for line in found), found


# ---------------------------------------------------------------------------
# Lint and catalogues
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_description_lint_is_clean(tool):
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()


@pytest.mark.parametrize("tool", [tool for tool in TOOLS if operation_specs(tool)], ids=lambda tool: tool.name)
def test_every_operation_has_its_catalogue_entry(tool):
    key = tool.operation_key
    assert set(operation_specs(tool)) == set(tool.definition().input_schema["properties"][key]["enum"])
    for operation in operation_specs(tool):
        assert operation_help(tool, operation).startswith(f"{tool.name} {key}={operation!r}")


def test_the_invoice_shape_stays_reachable():
    # the model-facing invoice lists its keys; find_tools shows the full shape (its summary names every block, the
    # JSON Schema is cut at operations.MAX_HELP_CHARS)
    help_text = operation_help(FiscalFilesTool(), "create_invoice")
    for key in ("document", "lines", "supplier", "customer", "withholding", "pension_fund", "stamp_duty", "vat_due",
                "payment", "unit_price", "vat_rate"):
        assert key in help_text
    brief = FiscalFilesTool().definition().input_schema["properties"]["invoice"]["description"]
    assert all(key in brief for key in ("supplier", "customer", "document", "lines", "payment"))


# ---------------------------------------------------------------------------
# run() executes the validated dict (offline, temp dirs only)
# ---------------------------------------------------------------------------

def make_context(services, conversation_id="formats"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_checked(tool, arguments, context):
    check = checked(tool, arguments)
    assert check.violations == []
    return asyncio.run(tool.run(check.arguments, context))


def test_word_revisions_single_edit_object_and_unknown_view(services, tmp_path):
    pytest.importorskip("docx")
    from tests.support.samples.legaldocs_fixtures import make_docx

    lease = make_docx(tmp_path / "lease.docx")
    context = make_context(services)
    tool = WordRevisionsTool()
    result = run_checked(tool, {"action": "apply_edits", "path": str(lease),
                                "edits": {"find": "euro", "replace": "EUR"}}, context)
    assert result.ok and result.files[0].name == "lease_tracked.docx", result.output
    marked = run_checked(tool, {"action": "describe", "path": str(lease), "view": "marked"}, context)
    unknown = run_checked(tool, {"action": "describe", "path": str(lease), "view": "clean"}, context)
    assert unknown.ok and unknown.output == marked.output


def test_calendar_hourly_recurrence_is_written(services):
    pytest.importorskip("icalendar")
    context = make_context(services)
    result = run_checked(CalendarContactsTool(), {
        "action": "create_events", "name": "checks",
        "events": json.dumps([{"summary": "Check", "start": "2026-11-04T09:00",
                               "recurrence": {"freq": "HOURLY", "count": 3}}])}, context)
    assert result.ok, result.output
    assert b"FREQ=HOURLY" in result.files[0].read_bytes()


def test_pdf_clean_box_object_and_string_flags(services, tmp_path):
    pytest.importorskip("pypdf")
    from tests.support.samples.legaldocs_fixtures import make_pdf

    source = make_pdf(tmp_path / "brief.pdf")
    context = make_context(services)
    result = run_checked(PdfRedactionCheckTool(), {
        "action": "clean", "path": str(source), "boxes": {"page": 1, "rect": [0, 0, 10, 10]},
        "strip_metadata": "no", "remove_javascript": "off"}, context)
    assert result.ok, result.output
    stripped = next((line for line in result.output.splitlines() if line.startswith("Stripped:")), "")
    assert "metadata" not in stripped and "JavaScript" not in stripped
    assert result.files[0].parent == context.workspace / "outputs"
