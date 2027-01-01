"""
I66 XBRL and inline XBRL financial statements (engine/formats/finance/xbrl.py) and the wiring shared by the accounting
files (engine/tools/formats/finance.py, inspect_file, summarize_document, uploads, knowledge, tool selection):

  - an itcc-ci instance: contexts (instant / duration / dimensions), units (a divide), facts with decimals; the
    Registro Imprese concepts mapped to readable lines for two years, the company name; ratios with formula and
    numbers; checks (OK, and a 500 EUR mismatch in the prior year); dimensional facts kept off the face;
  - an IFRS inline XBRL report: scale, sign, num-dot / num-comma formats, fixed-zero;
  - comparison between the years of one file and between two files; broken references and duplicates reported;
    entity declarations refused; every result says it is a technical check, not tax / financial advice;
  - the financial_files tool (read / compare), inspect_file, summarize_document, the upload description (and
    finance.describe_attachments off), the knowledge extractor, the financial mark of the privacy rule;
  - selection: offered by keyword only, unrelated turns byte-identical; the settings defaults.
"""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import pytest

from engine.formats.finance.common import NOTICE, FinanceError
from engine.formats.finance.xbrl import (compare_instances, describe, inline_number, key_values, period_ends, read_instance,
                                 short_description, split_name)
from tests.support.samples.finance_samples import CAMT053, ITCC, IXBRL


def make_context(services, conversation_id="finance"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def test_itcc_instance_contexts_units_and_facts():
    instance = read_instance(ITCC, "rossi.xbrl")
    assert instance.format == "XBRL" and len(instance.contexts) == 5
    assert instance.contexts["d_2023"].period == "2023-01-01..2023-12-31"
    assert instance.contexts["i_2023_dim"].dims == (("itcc-ci:Axis", "itcc-ci:Member"),)
    assert instance.units["eps"].measure == "iso4217:EUR/xbrli:shares" and instance.currency == "EUR"
    assert "Italian balance sheet taxonomy" in instance.taxonomies[0]
    assert period_ends(instance) == ["2023-12-31", "2022-12-31"]
    values = key_values(instance, "2023-12-31")
    assert values["total_assets"][0] == Decimal("1000000")             # the dimensional 5 is not the face value
    assert values["current_liabilities"][0] == Decimal("300000")
    assert values["net_income"][1].concept == "itcc-ci:UtilePerditaEsercizio"
    assert values["year_result_in_equity"][1].concept == "itcc-ci:PatrimonioNettoUtilePerditaEsercizio"
    assert values["total_liabilities"][0] == Decimal("600000")          # derived: total passivo - equity


def test_description_lines_ratios_checks_and_notice():
    text = describe(read_instance(ITCC, "rossi.xbrl"))
    assert "Company: ROSSI SRL" in text and "Entity identifier: 01******890" in text       # masked by default
    assert "01234567890" not in text
    assert "Entity identifier: 01234567890" in describe(read_instance(ITCC, "rossi.xbrl"), mask=False)
    assert "Total assets [Totale attivo]: 1,000,000.00 | 900,000.00" in text
    assert "Current ratio: current assets / current liabilities = 600,000.00 EUR / 300,000.00 EUR = 2.00" in text
    assert "ROE: net income / equity = 50,000.00 EUR / 400,000.00 EUR = 12.5%" in text
    assert "Quick ratio: (current assets - inventories) / current liabilities = 500,000.00 EUR" in text
    assert "EBITDA: operating result + depreciation = 100,000.00 EUR + 30,000.00 EUR = 130,000.00 EUR" in text
    assert "OK: total assets = total equity and liabilities" in text
    assert "OK: profit of the income statement = profit shown in equity" in text
    assert "MISMATCH: total assets = total equity and liabilities: 900,000.00 EUR vs total equity and liabilities = " \
           "900,500.00 EUR (difference -500.00 EUR)" in text
    assert "Altri Ricavi Proventi Altri [itcc-ci:AltriRicaviProventiAltri]" in text      # unmapped: by name
    assert "Revenue from sales and services: 2,000,000.00 | 1,800,000.00; change 200,000.00 EUR (+11.1%)" in text
    assert text.rstrip().endswith(NOTICE)


def test_inline_xbrl_scale_sign_and_formats():
    instance = read_instance(IXBRL, "acme.xhtml")
    assert instance.format == "inline XBRL" and instance.schema_refs == ["https://example.com/acme-2023.xsd"]
    values = key_values(instance, "2023-12-31")
    assert values["total_assets"][0] == Decimal("12500000")
    assert values["revenue"][0] == Decimal("20000000")                  # num-comma-decimal "20.000" x 10^3
    assert values["net_income"][0] == Decimal("-250000")                # sign="-"
    text = describe(instance)
    assert "Company: ACME S.p.A." in text and "Inline scale used: 10^3" in text
    assert "OK: total assets = equity + liabilities" in text
    assert "Net margin: net income / revenue" in text and "Other Income" in text
    assert short_description(instance).startswith("inline XBRL statement of ACME S.p.A.; 7 facts")


@pytest.mark.parametrize(("text", "fmt", "scale", "negative", "expected"), [
    ("1,234.5", "ixt:num-dot-decimal", 0, False, "1234.5"), ("1.234,5", "ixt:num-comma-decimal", 0, False, "1234.5"),
    ("1 234,50", "ixt:numcommadecimal", 0, False, "1234.50"), ("-", "ixt:fixed-zero", 0, False, "0"),
    ("12", "", 6, True, "-12000000"), ("3,5", "ixt:numcommadecimal", -2, False, "0.035"), ("", "ixt:nocontent", 0, False, None)])
def test_inline_numbers(text, fmt, scale, negative, expected):
    value = inline_number(text, fmt, scale, negative)
    assert (value is None and expected is None) or value == Decimal(expected)


def test_comparison_between_years_and_files():
    rossi = read_instance(ITCC, "rossi.xbrl")
    acme = read_instance(IXBRL, "acme.xhtml")
    years = compare_instances([rossi])
    assert years.startswith("Comparison 2023-12-31 vs 2022-12-31")
    assert "Total equity: 400,000.00 | 350,000.00; change 50,000.00 EUR (+14.3%)" in years
    assert "ROE 12.5% | 11.4%" in years and years.rstrip().endswith(NOTICE)
    files = compare_instances([acme, rossi])
    assert "Comparison acme.xhtml 2023-12-31 vs rossi.xbrl 2023-12-31" in files
    assert "Total assets: 12,500,000.00 | 1,000,000.00" in files
    with pytest.raises(FinanceError):
        compare_instances([acme])                                        # one period only


def test_problems_are_reported():
    broken = ITCC.replace(b'contextRef="d_2022" unitRef="eur" decimals="0">40000',
                          b'contextRef="nowhere" unitRef="usd" decimals="0">40000')
    broken = broken.replace(b"</xbrli:xbrl>", b'<itcc-ci:TotaleAttivo contextRef="i_2023" unitRef="eur" '
                                              b'decimals="0">999</itcc-ci:TotaleAttivo></xbrli:xbrl>')
    instance = read_instance(broken, "broken.xbrl")
    issues = " ".join(instance.issues)
    assert "contexts that are not defined: nowhere" in issues and "units that are not defined: usd" in issues
    assert "duplicate facts with different values: itcc-ci:TotaleAttivo (i_2023): 1000000 and 999" in issues
    with pytest.raises(FinanceError, match="entity"):
        read_instance(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><xbrl>&a;</xbrl>')
    with pytest.raises(FinanceError, match="neither"):
        read_instance(b"<html><body>plain page</body></html>")


def test_split_name():
    assert split_name("AttivoCircolanteTotaleCrediti") == "Attivo Circolante Totale Crediti"
    assert split_name("ProfitLossBeforeTax") == "Profit Loss Before Tax"


# --------------------------------------------------------------------------- #
# Tool and wiring
# --------------------------------------------------------------------------- #

def test_detection_by_content(tmp_path):
    from engine.formats.finance import finance_kind

    cases = {"bilancio.xbrl": ITCC, "bilancio.xml": ITCC, "report.xhtml": IXBRL, "report.html": IXBRL,
             "page.html": b"<html><body>hello</body></html>", "estratto.xml": CAMT053,
             "notes.txt": b"just some notes", "fattura.xml": b"<?xml version='1.0'?><FatturaElettronica/>"}
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
    kinds = {name: finance_kind(tmp_path / name) for name in cases}
    assert kinds == {"bilancio.xbrl": "xbrl", "bilancio.xml": "xbrl", "report.xhtml": "ixbrl", "report.html": "ixbrl",
                     "page.html": "", "estratto.xml": "camt.053", "notes.txt": "", "fattura.xml": ""}


def test_tool_read_and_compare_mark_the_turn_as_financial(services, tmp_path, monkeypatch):
    from engine.tools.formats.finance import FinancialFilesTool

    marks = []
    monkeypatch.setattr("engine.formats.finance.common.mark_financial", lambda context, what: marks.append(what))
    monkeypatch.setattr("engine.tools.formats.finance.mark_financial", lambda context, what: marks.append(what))
    (tmp_path / "rossi.xbrl").write_bytes(ITCC)
    (tmp_path / "acme.xhtml").write_bytes(IXBRL)
    context = make_context(services)
    tool = FinancialFilesTool()
    read = asyncio.run(tool.run({"action": "read", "path": str(tmp_path / "rossi.xbrl")}, context))
    assert read.ok and "ROE: net income / equity" in read.output and NOTICE in read.output
    assert "01234567890" not in read.output
    shown = asyncio.run(tool.run({"action": "read", "path": str(tmp_path / "rossi.xbrl"), "show_identifiers": True},
                                 context))
    assert "Entity identifier: 01234567890" in shown.output
    compared = asyncio.run(tool.run({"action": "compare", "paths": [str(tmp_path / "acme.xhtml"),
                                                                    str(tmp_path / "rossi.xbrl")]}, context))
    assert compared.ok and "Comparison acme.xhtml 2023-12-31 vs rossi.xbrl 2023-12-31" in compared.output
    assert "rossi.xbrl" in marks and "acme.xhtml" in marks
    missing = asyncio.run(tool.run({"action": "read", "path": str(tmp_path / "none.xbrl")}, context))
    assert not missing.ok and "file not found" in missing.output
    services.settings.finance.max_file_mb = 0
    big = asyncio.run(tool.run({"action": "read", "path": str(tmp_path / "rossi.xbrl")}, context))
    assert not big.ok and "finance.max_file_mb" in big.output


def test_mark_sensitive_is_called_when_the_privacy_module_exists(monkeypatch):
    import sys
    import types

    from engine.formats.finance.common import mark_financial

    calls = []
    module = types.ModuleType("engine.security.privacy.sensitive")
    module.mark_sensitive = lambda context, kind, what: calls.append((kind, what))
    package = sys.modules.get("engine.security.privacy") or types.ModuleType("engine.security.privacy")
    monkeypatch.setitem(sys.modules, "engine.security.privacy", package)
    monkeypatch.setitem(sys.modules, "engine.security.privacy.sensitive", module)
    mark_financial(object(), "bilancio.xbrl")
    assert calls == [("financial", "bilancio.xbrl")]
    module.mark_sensitive = lambda *args: (_ for _ in ()).throw(RuntimeError("boom"))
    mark_financial(object(), "x")                                         # never breaks the reading


def test_inspect_file_and_summarize_document(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    (tmp_path / "bilancio.xml").write_bytes(ITCC)
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(tmp_path / "bilancio.xml")}, context))
        assert result.ok and "XBRL financial statement bilancio.xml" in result.output, tool.name
        assert NOTICE in result.output


def test_upload_description_unless_turned_off(services):
    from engine.api.routes.files.files import describe_finance_upload, upload_describers

    assert describe_finance_upload in upload_describers()
    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "bilancio.xbrl", ITCC, origin="upload")
    described = asyncio.run(describe_finance_upload(services, info))
    assert described["description"].startswith("XBRL statement of ROSSI SRL; 26 facts; periods 2023-12-31")
    assert NOTICE in described["description"]
    services.settings.finance.describe_attachments = False
    other = services.files.save_bytes(conversation["id"], "again.xbrl", ITCC, origin="upload")
    assert asyncio.run(describe_finance_upload(services, other)).get("description") in (None, "")


def test_knowledge_extractor(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    (tmp_path / "bilancio.xbrl").write_bytes(ITCC)
    (tmp_path / "plain.xml").write_bytes(b"<root><a>1</a></root>")
    assert extractor_for(tmp_path / "bilancio.xbrl").name == "finance"
    assert extractor_for(tmp_path / "plain.xml").name == "text"
    document = load_document_full(tmp_path / "bilancio.xbrl")
    joined = "\n".join(section.text for section in document.sections)
    assert document.extractor == "finance" and "Total assets [Totale attivo]" in joined


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    return asyncio.run(ToolSelector(registry, SameVector(), "embed-model").select(text, computer_access=True,
                                                                                  conversation_id="c1"))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "fix the failing test in parser.py", "riassumi questo articolo"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text)
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "financial_files"]), text)
    assert "financial_files" not in {t.name for t in with_tool}
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["analizza il bilancio XBRL della società", "compute ratios from this iXBRL report",
                                  "leggi l'estratto conto camt.053", "riconcilia i movimenti con le fatture",
                                  "crea un bonifico SEPA pain.001", "open statement.mt940", "check this SAF-T file",
                                  "importa il file .qif", "资产负债表"])
def test_requests_naming_the_formats_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "financial_files" in [t.name for t in selected(ToolRegistry(), text)]


def test_settings_defaults():
    import yaml

    from engine.core.settings import PROJECT_ROOT, FinanceSettings

    raw = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert raw["finance"] == {"describe_attachments": True, "max_file_mb": 200, "max_listed": 50,
                              "match_threshold": 50}
    assert FinanceSettings().match_threshold == 50
