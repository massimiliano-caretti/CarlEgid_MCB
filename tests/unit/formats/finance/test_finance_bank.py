"""
I67 bank files (engine/formats/finance/bank.py) and the financial_files tool actions match / create_transfer:

  - camt.053 (balances, entries, counterparty, end-to-end id, declared summary), pain.001 with wrong control sum /
    IBAN / repeated end-to-end id, pain.008 (mandate, creditor id), MT940 (:61: + structured :86:), OFX SGML
    (ledger / available balance, implied opening), QIF (day / month order guessed), a CBI RH flat file (IBAN rebuilt
    from the 61 record, 62 + 63 records): the same movements in every format, balance check OK, and MISMATCH when a
    movement is changed;
  - detection by content (and plain text / CSV files left alone);
  - IBAN / BIC checks, amounts in both conventions, SEPA character set;
  - matching against invoice dicts (English and Italian field names, direction, several invoices in one payment,
    a short number needing an invoice word, a payment before the invoice);
  - pain.001.001.09 creation: sums, validation errors (nothing written), notes for adapted text, the file read back,
    outputs never overwritten, IBANs masked unless show_identifiers;
  - every result carries the "technical check" notice.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal

import pytest

from engine.formats.finance import bank
from engine.formats.finance.common import NOTICE, bic_problem, iban_problem, parse_amount, sepa_text
from tests.support.samples.finance_samples import CAMT053, INVOICES, MT940, OFX, PAIN001_03, PAIN008, QIF, cbi_file
from tests.unit.formats.finance.test_finance_xbrl import make_context

STATEMENTS = [("camt.053.001.02", CAMT053, ".xml"), ("mt940", MT940, ".sta"), ("ofx", OFX, ".ofx"),
              ("qif", QIF, ".qif"), ("cbi", cbi_file(), ".txt")]


@pytest.mark.parametrize(("kind", "raw", "suffix"), STATEMENTS)
def test_every_statement_format_gives_the_same_movements(kind, raw, suffix):
    found, statements = bank.read_bank_bytes(raw, suffix)
    assert found == kind
    movements = sorted(bank.movements_of(statements), key=lambda m: m.date)
    assert [m.amount for m in movements] == [Decimal("1220.00"), Decimal("-269.50")]
    assert movements[0].date == "2024-01-10" and "15/2024" in movements[0].description
    if kind not in ("ofx", "qif"):
        assert statements[0].balance_check().startswith("OK: opening 1,000.00 EUR + movements 950.50 EUR")
    text = bank.describe_statements(kind, statements)
    assert "2 movements" in text and text.rstrip().endswith(NOTICE)


def test_camt_details():
    _kind, (statement,) = bank.read_bank_bytes(CAMT053, ".xml")
    assert statement.account == "IT60X0542811101000000123456" and statement.owner == "Rossi Srl"
    credit = statement.movements[0]
    assert credit.counterparty == "Bianchi SpA" and credit.counterparty_iban == "DE89370400440532013000"
    assert credit.reference == "E2E-77" and credit.code == "PMNT/RCDT/ESCT" and credit.bank_reference == "BR-1"
    assert statement.movements[1].counterparty == "Enel Energia" and not statement.issues
    wrong = CAMT053.replace(b"<NbOfNtries>2</NbOfNtries><Sum>1489.50</Sum>", b"<NbOfNtries>3</NbOfNtries><Sum>9.00</Sum>")
    _kind, (bad,) = bank.read_bank_bytes(wrong, ".xml")
    assert any("declares 3 entries" in i for i in bad.issues) and any("sum of 9.00" in i for i in bad.issues)
    camt054 = CAMT053.replace(b"camt.053.001.02", b"camt.054.001.08").replace(b"<Stmt>", b"<Ntfctn>") \
        .replace(b"</Stmt>", b"</Ntfctn>")
    kind, notifications = bank.read_bank_bytes(camt054, ".xml")
    assert kind == "camt.054.001.08" and len(notifications[0].movements) == 2


def test_balance_mismatch_is_reported():
    changed = MT940.replace(b":61:240120DR269,50", b":61:240120DR260,50")
    _kind, (statement,) = bank.read_bank_bytes(changed, ".sta")
    assert statement.balance_check().startswith("MISMATCH") and "difference -9.00 EUR" in statement.balance_check()


def test_mt940_structured_details_and_cbi_layout():
    _kind, (statement,) = bank.read_bank_bytes(MT940, ".sta")
    first = statement.movements[0]
    assert first.counterparty == "Bianchi SpA" and first.description == "Saldo fattura 15/2024"
    assert first.reference == "E2E-77" and first.bank_reference == "BR1" and first.code == "NTRF"
    assert statement.movements[1].reference == ""                        # NONREF
    _kind, (cbi,) = bank.read_bank_bytes(cbi_file(), ".txt")
    assert cbi.account == "IT60X0542811101000000123456" and cbi.closing == Decimal("1950.50")
    assert cbi.movements[0].code == "48" and cbi.movements[0].counterparty.startswith("BIANCHI SPA")
    assert cbi.declared["sender"] == "03069" and not cbi.issues


def test_ofx_and_qif_specifics():
    _kind, (ofx,) = bank.read_bank_bytes(OFX, ".ofx")
    assert ofx.closing == Decimal("1950.50") and ofx.available == Decimal("1900.00")
    assert ofx.declared["implied_opening"] == Decimal("1000.00") and ofx.account == "12345 987654"
    _kind, (qif,) = bank.read_bank_bytes(QIF, ".qif")
    assert qif.declared["date_order"] == "day/month" and qif.movements[0].date == "2024-01-31"
    us = QIF.replace(b"D31/01/2024", b"D01/31/2024").replace(b"D10/01/2024", b"D01/10/'24")
    _kind, (us_qif,) = bank.read_bank_bytes(us, ".qif")
    assert us_qif.declared["date_order"] == "month/day" and us_qif.movements[1].date == "2024-01-10"


def test_payment_orders_are_checked():
    kind, order = bank.read_bank_bytes(PAIN001_03, ".xml")
    assert kind == "pain.001.001.03" and len(order.payments) == 2 and order.total == Decimal("300.00")
    issues = " ".join(order.issues)
    assert "block P1: CtrlSum 350.00 but the transactions add up to 300.00" in issues
    assert "DE89370400440532013001: wrong check digits" in issues and "end-to-end id repeated" in issues
    text = bank.describe_payment_order(order)
    assert "Checks: 3 problems" in text and "DE89...3001" in text and "DE89370400440532013001" not in text
    kind, debit = bank.read_bank_bytes(PAIN008, ".xml")
    assert kind == "pain.008.001.02" and not debit.issues
    assert debit.payments[0].mandate == "MAND-1" and debit.blocks[0].creditor_id == "IT66ZZZA1B2C3D4E5F6G7H8"
    assert debit.blocks[0].sequence == "RCUR" and debit.blocks[0].scheme == "CORE"


def test_detection_by_content(tmp_path):
    from engine.formats.finance import finance_kind

    cases = {"a.sta": MT940, "b.txt": MT940, "c.ofx": OFX, "d.qif": QIF, "e.txt": cbi_file(), "f": cbi_file(),
             "g.xml": PAIN001_03, "h.xml": PAIN008, "i.txt": b"shopping list\nmilk\n", "j.csv": b"a;b\n1;2\n",
             "k.qif": b"not a qif"}
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
    kinds = {name: finance_kind(tmp_path / name) for name in cases}
    assert kinds == {"a.sta": "mt940", "b.txt": "mt940", "c.ofx": "ofx", "d.qif": "qif", "e.txt": "cbi", "f": "cbi",
                     "g.xml": "pain.001", "h.xml": "pain.008", "i.txt": "", "j.csv": "", "k.qif": ""}


def test_iban_bic_amounts_and_sepa_text():
    assert iban_problem("IT60 X054 2811 1010 0000 0123 456") == ""
    assert "check digits" in iban_problem("IT61X0542811101000000123456")
    assert "IT IBANs have 27" in iban_problem("IT60X05428111010000001234")
    assert bic_problem("BCITITMM") == "" and bic_problem("DEUTDEFF500") == "" and bic_problem("BCIT") != ""
    assert parse_amount("1.234,56") == Decimal("1234.56") and parse_amount("1,234.56") == Decimal("1234.56")
    assert parse_amount("(12.00)") == Decimal("-12.00") and parse_amount("1.234") == Decimal("1234")
    assert parse_amount("12,5") == Decimal("12.5") and parse_amount("abc") is None
    assert sepa_text("Società Bianchi & C. – n°5", 70) == ("Societa Bianchi + C. n5", True)


def test_matching_against_invoices():
    _kind, statements = bank.read_bank_bytes(CAMT053, ".xml")
    result = bank.match_movements(bank.movements_of(statements), INVOICES)
    assert len(result["matches"]) == 2 and [i["numero"] for i in result["open_invoices"]] == ["A-9"]
    first = result["matches"][0]
    assert first[1][0]["number"] == "15/2024" and first[3] == "high" and "same amount" in first[4]
    text = bank.describe_matching(result)
    assert "invoices without payment" in text and NOTICE in text
    # direction: an issued invoice is never matched to money going out
    swapped = [dict(INVOICES[2], direction="issued")]
    assert not bank.match_movements(bank.movements_of(statements), swapped)["matches"]


def test_one_payment_for_several_invoices_and_number_rules():
    movement = bank.Movement(date="2024-02-01", amount=Decimal("300"), description="Saldo fatture A-1 e A-2")
    invoices = [{"number": "A-1", "amount": 100, "date": "2024-01-01"}, {"number": "A-2", "amount": 200,
                                                                          "date": "2024-01-02"}]
    result = bank.match_movements([movement], invoices)
    assert len(result["matches"]) == 1 and len(result["matches"][0][1]) == 2 and not result["open_invoices"]
    assert bank._number_in("12", "pagamento fattura n. 12 del mese")
    assert not bank._number_in("12", "pagamento del 12 gennaio")
    assert bank._number_in("2024/15", "rif 2024-15") and not bank._number_in("15", "rif 2024150")
    early = bank.Movement(date="2023-12-01", amount=Decimal("100"), description="anticipo")
    score, reasons = bank._score(early, bank.normalize_invoice({"number": "Z", "amount": 100, "date": "2024-01-10"}))
    assert "paid before the invoice date" in reasons and score < 50


TRANSFER = {"debtor": {"name": "Rossi Srl", "iban": "IT60 X054 2811 1010 0000 0123 456", "bic": "BCITITMM"},
            "execution_date": "2030-01-10",
            "payments": [{"name": "Società Bianchi & C.", "iban": "DE89370400440532013000", "amount": "1.220,00",
                          "remittance": "Fattura 15/2024"},
                         {"name": "Verdi", "iban": "GB82WEST12345698765432", "bic": "WESTGB2L", "amount": 10.5}]}


def test_pain001_09_created_and_read_back():
    data, errors, notes = bank.build_pain001(TRANSFER, now=datetime(2029, 12, 1, 10, 0, 0))
    assert not errors and any("Societa Bianchi + C." in n for n in notes)
    text = data.decode()
    assert "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09" in text and "<CtrlSum>1230.50</CtrlSum>" in text
    assert text.count("<NbOfTxs>2</NbOfTxs>") == 2 and "<BICFI>BCITITMM</BICFI>" in text
    assert "<ChrgBr>SLEV</ChrgBr>" in text and "<ReqdExctnDt>\n        <Dt>2030-01-10</Dt>" in text
    kind, order = bank.read_bank_bytes(data, ".xml")
    assert kind == "pain.001.001.09" and not order.issues and order.total == Decimal("1230.50")


def test_pain001_validation_errors():
    bad = {"debtor": {"name": "", "iban": "IT60X0542811101000000123457", "bic": "XX"},
           "execution_date": "2020-01-01",
           "payments": [{"name": "A", "iban": "DE89370400440532013000", "amount": "-5"},
                        {"name": "B", "iban": "DE89370400440532013000", "amount": "1234", "currency": "USD"},
                        {"name": "", "iban": "nope", "amount": 2},
                        {"name": "E", "iban": "DE89370400440532013000", "amount": 1.005},
                        {"name": "C", "iban": "DE89370400440532013000", "amount": 1, "end_to_end_id": "X"},
                        {"name": "D", "iban": "DE89370400440532013000", "amount": 1, "end_to_end_id": "X"}]}
    data, errors, _notes = bank.build_pain001(bad, now=datetime(2024, 1, 1))
    joined = " ".join(errors)
    assert data == b"" and "debtor.name missing" in joined and "wrong check digits" in joined
    assert "BIC 'XX'" in joined and "in the past" in joined and "must be a positive number" in joined
    assert "currency USD" in joined and "more than 2 decimals" in joined and "end_to_end_id X repeated" in joined
    assert "creditor name missing" in joined
    assert bank.build_pain001({"debtor": {}, "payments": []})[1][0].startswith("payments: at least one")


def test_tool_match_and_create_transfer(services, tmp_path):
    from engine.tools.formats.finance import FinancialFilesTool

    (tmp_path / "estratto.xml").write_bytes(CAMT053)
    (tmp_path / "gennaio.sta").write_bytes(MT940)
    (tmp_path / "fatture.json").write_text(json.dumps({"invoices": INVOICES}), encoding="utf-8")
    context = make_context(services)
    tool = FinancialFilesTool()
    matched = asyncio.run(tool.run({"action": "match", "paths": [str(tmp_path / "estratto.xml")],
                                    "invoices": INVOICES}, context))
    assert matched.ok and "2 movements matched" in matched.output and NOTICE in matched.output
    from_file = asyncio.run(tool.run({"action": "match", "paths": [str(tmp_path / "gennaio.sta")],
                                      "invoices_path": str(tmp_path / "fatture.json")}, context))
    assert from_file.ok and "1 invoices without payment" in from_file.output
    no_invoices = asyncio.run(tool.run({"action": "match", "paths": [str(tmp_path / "gennaio.sta")]}, context))
    assert not no_invoices.ok and "match needs invoices" in no_invoices.output
    transfer = dict(TRANSFER, execution_date="2099-01-10")
    first = asyncio.run(tool.run({"action": "create_transfer", "transfer": transfer, "filename": "bonifici"}, context))
    second = asyncio.run(tool.run({"action": "create_transfer", "transfer": json.dumps(transfer),
                                   "filename": "bonifici"}, context))
    assert first.ok and second.ok and [f.name for f in first.files + second.files] == ["bonifici.xml", "bonifici_2.xml"]
    assert "nothing was sent" in first.output and "Checks: all passed" in first.output
    assert "IT60...3456" in first.output and "IT60X0542811101000000123456" not in first.output
    shown = asyncio.run(tool.run({"action": "create_transfer", "transfer": transfer, "show_identifiers": True}, context))
    assert "IT60X0542811101000000123456" in shown.output
    broken = dict(transfer, payments=[{"name": "A", "iban": "DE89370400440532013001", "amount": 5}])
    refused = asyncio.run(tool.run({"action": "create_transfer", "transfer": broken}, context))
    assert not refused.ok and "NOT written" in refused.output and "DE89...3001" in refused.output
    assert "financial_files create_transfer: 1 payments" in tool.permission_summary({"action": "create_transfer",
                                                                                    "transfer": broken})


def test_inspect_file_masks_the_account(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    (tmp_path / "rh.txt").write_bytes(cbi_file())
    result = asyncio.run(InspectFileTool().run({"path": str(tmp_path / "rh.txt")}, make_context(services)))
    assert result.ok and "Bank file rh.txt (cbi)" in result.output and "account IT60...3456" in result.output
    assert "Balance check: OK" in result.output


def test_chat_turns_read_a_statement_then_match_invoices(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    path = tmp_path / "estratto.xml"
    path.write_bytes(CAMT053)
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("financial_files")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("financial_files", action="read", path=str(path)),
                        {"message": {"content": "The balances match."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message="Check estratto.xml")))
        fake.scripts = [call("financial_files", action="match", paths=[str(path)], invoices=INVOICES),
                        {"message": {"content": "Two invoices are paid."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Match it with my invoices")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Balance check: OK" in tool_messages[0]["content"] and NOTICE in tool_messages[0]["content"]
    assert "2 movements matched" in tool_messages[1]["content"]
