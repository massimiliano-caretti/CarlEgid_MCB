"""
The computations of the "business" agent (engine/domains/professional/business, engine/formats/fiscal/schema.py), against values computed by hand:

  - number parsing of Italian / English amounts; break-even, margin / markup, unit economics, market size, NPV / IRR,
    quote totals (pension fund, VAT, stamp duty, withholding); a monthly projection with growth, collection delays,
    loans and yearly tax;
  - KPIs of a Google Ads export (title rows, "Total" rows, Italian amounts), a Shopify orders export (one row per
    line, refunded orders out), an ODS file; months with day-first dates;
  - CRM-lite: contacts, deals, stages and history, weighted pipeline, follow-ups due, archive instead of delete;
  - the content calendar and its iCalendar; the Eurostat JSON-stat parser and the request validation;
  - the offline XSD check: a schema whose XML-Signature import resolves to a local file, errors with their line,
    entity declarations refused, the missing import reported; the official FatturaPA XSD when it is on this
    computer (a FatturaPA written by fiscal_files create_invoice must be valid against it).
"""

from __future__ import annotations

import json
import zipfile
from datetime import date
from pathlib import Path

import pytest

from engine.domains.professional.business import BusinessError, number


# --------------------------------------------------------------------------- #
# Numbers and plan arithmetic
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("raw, expected", [
    ("1.234,56 €", 1234.56), ("€1,234.56", 1234.56), ("(300)", -300.0), ("12,5%", 12.5), ("1.234.567", 1234567.0),
    ("EUR 99", 99.0), (42, 42.0), ("1,234", 1234.0), ("-7.5", -7.5),
])
def test_number_parsing(raw, expected):
    assert number(raw) == pytest.approx(expected)


def test_number_refuses_text():
    with pytest.raises(BusinessError):
        number("abc")
    assert number("", default=0.0) == 0.0


def test_break_even_by_hand():
    from engine.domains.professional.business.plan import break_even

    units = break_even(12000, price=50, variable_cost=20, expected_units=500)
    assert units["break_even_units"] == 400 and units["break_even_revenue"] == 20000
    assert units["contribution_margin_ratio_pct"] == 60 and units["expected_profit"] == 3000
    assert units["margin_of_safety_pct"] == 20
    target = break_even(12000, price=50, variable_cost=20, target_profit=3000)
    assert target["break_even_units"] == 500
    revenue = break_even(10000, variable_cost_pct=40)
    assert revenue["break_even_revenue"] == pytest.approx(16666.67)
    with pytest.raises(BusinessError):
        break_even(1000, price=10, variable_cost=12)


def test_margin_and_markup_by_hand():
    from engine.domains.professional.business.plan import margin

    result = margin(cost=60, margin_pct=40, vat_rate=22)
    assert result["price"] == 100 and result["markup_pct"] == pytest.approx(66.67) and result["price_with_vat"] == 122
    result = margin(cost=80, markup_pct=25)
    assert result["price"] == 100 and result["margin_pct"] == 20
    result = margin(price=100, margin_pct=30, discount_pct=10)
    assert result["cost"] == 70 and result["discounted_price"] == 90
    assert result["margin_after_discount_pct"] == pytest.approx(22.22)
    assert result["extra_volume_to_keep_profit_pct"] == pytest.approx(50.0)        # 30 / 20 - 1
    with pytest.raises(BusinessError):
        margin(margin_pct=30, markup_pct=40)


def test_unit_economics_and_market_size_by_hand():
    from engine.domains.professional.business.plan import market_size, unit_economics

    result = unit_economics(30, 80, 5, marketing_spend=10000, new_customers=100)
    assert result["cac"] == 100 and result["ltv"] == 480 and result["ltv_to_cac"] == 4.8
    assert result["customer_lifetime_months"] == 20 and result["cac_payback_months"] == pytest.approx(4.17)
    size = market_size(customers=1_000_000, yearly_value=120, filters=[{"name": "dog owners", "pct": 40},
                                                                       {"name": "online buyers", "pct": 50}],
                       share_pct=2, reachable=50000, conversion_pct=3, purchases_per_year=4, price=25)
    assert size["tam"] == 120_000_000 and size["sam_customers"] == 200_000 and size["sam"] == 24_000_000
    assert size["som"] == 480_000 and size["bottom_up_som"] == 150_000 and size["bottom_up_customers"] == 1500
    assert any("TAM = 1,000,000" in step for step in size["steps"])


def test_npv_irr_by_hand():
    from engine.domains.professional.business.plan import npv_irr

    result = npv_irr([-1000, 500, 500, 500], 10)
    assert result["npv"] == pytest.approx(243.43, abs=0.01)
    assert result["irr_pct"] == pytest.approx(23.375, abs=0.01)
    assert result["payback_periods"] == 2.0
    assert npv_irr([-100, 110], 5)["irr_pct"] == pytest.approx(10.0, abs=1e-6)
    assert npv_irr([100, 110], 5)["irr_pct"] is None
    assert npv_irr([-1000, 300, 400, 500], 10)["discounted_payback_periods"] is None


def test_quote_totals_by_hand():
    from engine.domains.professional.business.plan import quote, quote_markdown

    result = quote([{"description": "Consulenza", "quantity": 10, "unit_price": 80}], pension_fund_pct=4,
                   withholding_pct=20)
    assert (result["taxable"], result["pension_fund"], result["vat"], result["total"], result["withholding"],
            result["net_to_pay"]) == (800, 32, 183.04, 1015.04, 160, 855.04)
    discounted = quote([{"description": "A", "quantity": 3, "unit_price": "33,33", "discount_pct": 10},
                        {"description": "B", "unit_price": 50, "vat_rate": 10}], discount_pct=5)
    # A: 99.99 x 0.9 = 89.99 (89.991); B: 50; then 5 %: 85.49 and 47.50
    assert [r["amount"] for r in discounted["lines"]] == [89.99, 50.0]
    assert discounted["vat_by_rate"] == [{"rate": 10.0, "taxable": 47.5, "vat": 4.75},
                                         {"rate": 22.0, "taxable": 85.49, "vat": 18.81}]
    assert discounted["total"] == pytest.approx(85.49 + 47.5 + 4.75 + 18.81)
    exempt = quote([{"description": "Lezione", "unit_price": 100, "vat_rate": 0}])
    assert exempt["stamp_duty"] == 2.0 and exempt["total"] == 102.0
    assert quote([{"description": "x", "unit_price": 77, "vat_rate": 0}])["stamp_duty"] == 0.0
    text = quote_markdown(result, "Preventivo 12/2026")
    assert "| Consulenza | 10 | 80.00 | 0% | 22% | 800.00 |" in text and "| **Net to pay** | 855.04 |" in text


def test_projection_by_hand():
    from engine.domains.professional.business.plan import projection

    plain = projection({"months": 3, "start": "2027-01", "revenue": {"start": 1000, "growth_pct": 10},
                        "variable_cost_pct": 20, "fixed_costs": [{"name": "rent", "monthly": 500}]})
    assert [r["revenue"] for r in plain["rows"]] == [1000, 1100, 1210]
    assert [r["ebitda"] for r in plain["rows"]] == [300, 380, 468]
    assert [r["cash_balance"] for r in plain["rows"]] == [300, 680, 1148]
    assert plain["summary"]["first_month_ebitda_positive"] == "2027-01"
    late = projection({"months": 3, "start": "2027-01", "revenue": {"start": 1000, "growth_pct": 10},
                       "variable_cost_pct": 20, "fixed_costs": [{"name": "rent", "monthly": 500}],
                       "collection_days": 30})
    # cash in one month late: -200 - 500; +1000 - 220 - 500; +1100 - 242 - 500
    assert [r["cash_balance"] for r in late["rows"]] == [-700, -420, -62]
    assert late["summary"]["funding_need"] == 700 and late["summary"]["lowest_cash_month"] == "2027-01"
    loan = projection({"months": 4, "start": "2027-01", "revenue": {"start": 0}, "loans": [
        {"amount": 1200, "month": 1, "rate_pct": 0, "months": 12}]})
    assert [r["cash_balance"] for r in loan["rows"]] == [1200, 1100, 1000, 900]
    assert loan["loans"][0]["monthly_payment"] == 100
    taxed = projection({"months": 13, "start": "2027-01", "revenue": {"start": 1000},
                        "fixed_costs": [{"name": "rent", "monthly": 500}], "tax_pct": 20})
    assert taxed["rows"][11]["income_tax"] == 1200 and taxed["rows"][12]["income_tax"] == 100   # 6000 x 20 %, then 500 x 20 %
    assert taxed["years"]["2027"]["income_tax"] == 1200
    streams = projection({"months": 2, "start": "2027-11", "streams": [
        {"name": "cakes", "units": 100, "price": 20, "unit_cost": 6,
         "seasonality": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2]}]})
    assert [r["revenue"] for r in streams["rows"]] == [2000, 4000]
    assert [r["variable_costs"] for r in streams["rows"]] == [600, 1200]
    with pytest.raises(BusinessError):
        projection({"months": 500, "revenue": {"start": 1}})


# --------------------------------------------------------------------------- #
# KPIs
# --------------------------------------------------------------------------- #

GOOGLE_ADS = ('Campaign report\n"October 1, 2026 - November 30, 2026"\n'
              "Campaign,Day,Currency code,Cost,Impr.,Clicks,Conversions,Conv. value\n"
              'Brand,2026-10-01,EUR,"1.000,00",10000,500,25,"2.500,00"\n'
              'Brand,2026-11-02,EUR,"500,00",5000,250,10,"1.000,00"\n'
              "Promo,2026-10-03,EUR,\"200,00\",4000,100,0,0\n"
              "Total: Account,,,1700,19000,850,35,3500\n")
SHOPIFY = ("Name,Email,Financial Status,Created at,Total,Lineitem name\n"
           "#1001,a@x.it,paid,2026-10-01 10:00:00 +0200,100.00,A\n"
           "#1001,a@x.it,,2026-10-01 10:00:00 +0200,,B\n"
           "#1002,b@x.it,paid,2026-10-05 10:00:00 +0200,50.00,A\n"
           "#1003,a@x.it,refunded,2026-11-01 10:00:00 +0200,70.00,A\n"
           "#1004,a@x.it,paid,2026-11-03 10:00:00 +0200,30.00,C\n")


def test_google_ads_kpis_by_hand(tmp_path):
    from engine.domains.professional.business.kpi import analyse

    path = tmp_path / "Campaign report.csv"
    path.write_text(GOOGLE_ADS, encoding="utf-8")
    result = analyse(path, group_by="campaign")
    assert result["source"] == "google_ads" and result["header_row"] == 3
    totals = result["totals"]
    assert (totals["cost"], totals["impressions"], totals["clicks"], totals["revenue"]) == (1700, 19000, 850, 3500)
    assert totals["ctr_pct"] == pytest.approx(4.47) and totals["cpc"] == 2.0 and totals["roas"] == pytest.approx(2.06)
    assert totals["cpa"] == pytest.approx(48.57) and totals["cpm"] == pytest.approx(89.47)
    assert totals["conversion_rate_pct"] == pytest.approx(4.12) and totals["conversion_rate_base"] == "clicks"
    brand, promo = result["groups"]
    assert brand["key"] == "Brand" and brand["roas"] == pytest.approx(2.33) and promo["cpa"] is None
    assert "1 summary rows (Total ...) skipped" in result["notes"]
    months = analyse(path, group_by="month")
    assert [g["key"] for g in months["groups"]] == ["2026-10", "2026-11"]
    assert months["groups"][1]["cost"] == 500


def test_shopify_orders_counted_once_refunds_out(tmp_path):
    from engine.domains.professional.business.kpi import analyse

    path = tmp_path / "orders_export_1.csv"
    path.write_text(SHOPIFY, encoding="utf-8")
    result = analyse(path, group_by="month")
    assert result["source"] == "shopify_orders"
    totals = result["totals"]
    assert totals["orders"] == 3 and totals["revenue"] == 180 and totals["aov"] == 60
    assert totals["customers"] == 2 and totals["repeat_customers"] == 1 and totals["repeat_customer_rate_pct"] == 50
    assert result["groups"][0] == {"key": "2026-10", "revenue": 150.0, "orders": 2.0, "aov": 75.0, "customers": 2,
                                   "repeat_customers": 0, "repeat_customer_rate_pct": 0.0}
    assert "kept out of the revenue: 1 refunded" in result["notes"]


def test_explicit_columns_day_first_dates_and_unknown_columns(tmp_path):
    from engine.domains.professional.business.kpi import analyse

    path = tmp_path / "vendite.csv"
    path.write_text("Giorno;Incasso;Scontrini\n03/10/2026;1.200,50;40\n25/10/2026;800,00;20\n02/11/2026;100;5\n",
                    encoding="utf-8")
    result = analyse(path, columns={"date": "Giorno", "revenue": "Incasso", "orders": "Scontrini"}, group_by="month")
    assert result["date_order"] == "day-first"
    assert [(g["key"], g["revenue"], g["aov"]) for g in result["groups"]] == [("2026-10", 2000.5, 33.34),
                                                                            ("2026-11", 100.0, 20.0)]
    with pytest.raises(BusinessError):
        analyse(path, columns={"cost": "Spesa"})
    other = tmp_path / "notes.csv"
    other.write_text("a,b,c\nx,y,z\n", encoding="utf-8")
    with pytest.raises(BusinessError):
        analyse(other)


def _ods(path: Path, rows: list[list]) -> None:
    def cell(value):
        if isinstance(value, (int, float)):
            return (f'<table:table-cell office:value-type="float" office:value="{value}"><text:p>{value}</text:p>'
                    "</table:table-cell>")
        return f'<table:table-cell office:value-type="string"><text:p>{value}</text:p></table:table-cell>'
    body = "".join("<table:table-row>" + "".join(cell(v) for v in row) + "</table:table-row>" for row in rows)
    content = ('<?xml version="1.0" encoding="UTF-8"?><office:document-content '
               'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
               'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:spreadsheet>'
               f'<table:table table:name="Ads">{body}<table:table-row table:number-rows-repeated="1048000">'
               '<table:table-cell table:number-columns-repeated="1024"/></table:table-row></table:table>'
               "</office:spreadsheet></office:body></office:document-content>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        archive.writestr("content.xml", content)


def test_ods_export(tmp_path):
    from engine.domains.professional.business.kpi import analyse, read_rows

    path = tmp_path / "meta.ods"
    _ods(path, [["Campaign name", "Amount spent (EUR)", "Impressions", "Link clicks", "Results"],
                ["Autunno", 120.5, 30000, 600, 12], ["Natale", 79.5, 10000, 400, 8]])
    rows, sheets = read_rows(path)
    assert sheets == ["Ads"] and rows[1] == ["Autunno", "120.5", "30000", "600", "12"]
    result = analyse(path)
    assert result["source"] == "meta_ads"
    assert result["totals"]["cost"] == 200 and result["totals"]["clicks"] == 1000 and result["totals"]["cpa"] == 10
    assert result["columns_used"]["cost"] == "Amount spent (EUR)"


def test_dashboard_is_offline_and_escaped(tmp_path):
    from engine.domains.professional.business.kpi import analyse, dashboard_html

    path = tmp_path / "Campaign report.csv"
    path.write_text(GOOGLE_ADS.replace("Promo", "<script>x</script>"), encoding="utf-8")
    page = dashboard_html(analyse(path, group_by="campaign"), metric="cost")
    assert "<svg" in page and "<script>x" not in page and "&lt;script&gt;" in page
    assert "http://" not in page and "https://" not in page and "prefers-color-scheme: dark" in page


# --------------------------------------------------------------------------- #
# CRM, content calendar, Eurostat
# --------------------------------------------------------------------------- #

def test_crm_store(tmp_path):
    from engine.domains.professional.business.crm import CrmStore

    store = CrmStore(tmp_path, "owner")
    rossi = store.add_contact({"name": "Mario Rossi", "company": "Rossi Srl", "email": "m@rossi.it", "tags": ["vip"]})
    store.add_contact({"name": "Anna Bianchi"})
    deal = store.add_deal({"title": "Sito web", "contact": "Rossi", "value": "4.000,00"})
    assert deal["contact"] == rossi["id"] and deal["probability"] == 10 and deal["value"] == 4000
    store.add_deal({"title": "Logo", "contact": "Anna Bianchi", "value": 1000, "stage": "proposal"})
    store.add_deal({"title": "Vecchio", "value": 500, "stage": "lost"})
    moved = store.update_deal("Sito web", {"stage": "negotiation"})
    assert moved["probability"] == 75 and [h["stage"] for h in moved["history"]] == ["lead", "negotiation"]
    pipeline = store.pipeline()
    assert pipeline["open_value"] == 5000 and pipeline["open_weighted_value"] == 3500     # 4000 x 75 % + 1000 x 50 %
    assert pipeline["win_rate_pct"] == 0.0
    store.add_followup({"contact": "Rossi", "due": "2026-10-01", "note": "chiamare"})
    later = store.add_followup({"deal": "Logo", "due": "2026-10-20", "note": "inviare bozza"})
    far = store.add_followup({"contact": "Anna", "due": "2027-01-01", "note": "auguri"})
    due = store.due(14, today=date(2026, 10, 11))
    assert [f["note"] for f in due["overdue"]] == ["chiamare"] and [f["note"] for f in due["upcoming"]] == ["inviare bozza"]
    assert due["upcoming"][0]["deal_title"] == "Logo" and due["upcoming"][0]["contact_name"] == "Anna Bianchi"
    store.complete_followup(str(later["id"]))
    assert store.due(14, today=date(2026, 10, 11))["upcoming"] == [] and far["id"] > later["id"]
    store.update_contact("Anna Bianchi", {"archived": True})
    assert [c["name"] for c in store.find()] == ["Mario Rossi"]
    assert len(store.find(include_archived=True)) == 2                     # archived, never deleted
    assert store.find("vip")[0]["deals"][0]["title"] == "Sito web"
    with pytest.raises(BusinessError):
        store.add_deal({"title": "x", "contact": "Nessuno"})
    columns, rows = store.export_rows("deals")
    assert columns[2] == "title" and len(rows) == 3
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert len(raw["contacts"]) == 2 and len(raw["followups"]) == 3


def test_crm_refuses_a_broken_file_untouched(tmp_path):
    from engine.domains.professional.business.crm import CrmStore

    store = CrmStore(tmp_path, "owner")
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{broken", encoding="utf-8")
    with pytest.raises(BusinessError):
        store.add_contact({"name": "x"})
    assert store.path.read_text(encoding="utf-8") == "{broken"


def test_content_calendar_and_ics():
    from engine.domains.professional.business.content import build, to_ics

    rows = build("2026-11-02", 2, [{"name": "Instagram", "days": ["mon", "gio"], "time": "18:30", "format": "reel"}],
                 themes=["prodotto", "dietro le quinte", "cliente"],
                 events=[{"date": "2026-11-12", "title": "Lancio menu autunno", "channel": "Instagram"}])
    assert [(r["date"], r["weekday"], r["theme"]) for r in rows] == [
        ("2026-11-02", "Mon", "prodotto"), ("2026-11-05", "Thu", "dietro le quinte"),
        ("2026-11-09", "Mon", "cliente"), ("2026-11-12", "Thu", "Lancio menu autunno")]
    text = to_ics(rows, "Piano")
    assert text.count("BEGIN:VEVENT") == 4 and "DTSTART:20261102T183000" in text and text.endswith("\r\n")
    assert "SUMMARY:Instagram: Lancio menu autunno" in text
    with pytest.raises(BusinessError):
        build("2026-11-02", 2, [{"name": "X", "days": ["someday"]}])


def test_eurostat_url_and_json_stat():
    from engine.domains.professional.business.eurostat import data_url, parse

    url = data_url("demo_pjan", {"geo": ["IT", "FR"], "sex": "T", "age": "TOTAL"}, last_periods=2)
    assert url.startswith("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/demo_pjan?")
    assert "geo=IT&geo=FR" in url and "lastTimePeriod=2" in url
    for bad in (("demo pjan", {}), ("demo_pjan", {"geo": ["IT&x=1"]}), ("demo_pjan", {"ge o": "IT"})):
        with pytest.raises(BusinessError):
            data_url(*bad)
    sample = {"version": "2.0", "class": "dataset", "label": "Population on 1 January", "updated": "2026-03-20",
              "id": ["geo", "time"], "size": [2, 2],
              "dimension": {"geo": {"category": {"index": {"IT": 0, "FR": 1}, "label": {"IT": "Italy", "FR": "France"}}},
                            "time": {"category": {"index": {"2024": 0, "2025": 1}}}},
              "value": {"0": 58989749, "1": 58934177, "3": 68635943}, "status": {"1": "p"}}
    result = parse(sample, "demo_pjan")
    assert result["rows"] == [
        {"geo": "IT", "geo_label": "Italy", "time": "2024", "value": 58989749},
        {"geo": "IT", "geo_label": "Italy", "time": "2025", "value": 58934177, "flag": "p"},
        {"geo": "FR", "geo_label": "France", "time": "2025", "value": 68635943}]
    assert "databrowser/view/demo_pjan" in result["source"]
    with pytest.raises(BusinessError):
        parse({"error": [{"label": "Dataset not found"}]})


# --------------------------------------------------------------------------- #
# Offline XSD check (engine/formats/fiscal/schema.py)
# --------------------------------------------------------------------------- #

DSIG_STUB = """<?xml version="1.0" encoding="UTF-8"?>
<schema xmlns="http://www.w3.org/2001/XMLSchema" targetNamespace="http://www.w3.org/2000/09/xmldsig#"
 elementFormDefault="qualified"><element name="Signature" type="string"/></schema>"""
MAIN_XSD = """<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:ds="http://www.w3.org/2000/09/xmldsig#"
 xmlns:p="urn:test:invoice" targetNamespace="urn:test:invoice">
 <xs:import namespace="http://www.w3.org/2000/09/xmldsig#"
  schemaLocation="http://www.w3.org/TR/2002/REC-xmldsig-core-20020212/xmldsig-core-schema.xsd"/>
 <xs:element name="Invoice"><xs:complexType><xs:sequence>
  <xs:element name="Number" type="xs:string"/><xs:element name="Total" type="xs:decimal"/>
  <xs:element ref="ds:Signature" minOccurs="0"/>
 </xs:sequence></xs:complexType></xs:element></xs:schema>"""


def test_xsd_check_offline_with_a_local_import(tmp_path):
    from engine.formats.fiscal.schema import SchemaUnavailable, validate
    from engine.formats.common.safety import UnsafeDocument

    xsd = tmp_path / "invoice.xsd"
    xsd.write_text(MAIN_XSD, encoding="utf-8")
    good = b'<p:Invoice xmlns:p="urn:test:invoice"><Number>1</Number><Total>10.50</Total></p:Invoice>'
    with pytest.raises(SchemaUnavailable) as missing:                    # the import is never fetched from w3.org
        validate(good, xsd)
    assert "xmldsig-core-schema.xsd" in str(missing.value)
    (tmp_path / "xmldsig-core-schema.xsd").write_text(DSIG_STUB, encoding="utf-8")
    assert validate(good, xsd) == []
    errors = validate(b'<p:Invoice xmlns:p="urn:test:invoice">\n<Number>1</Number>\n<Total>ten</Total></p:Invoice>',
                      xsd)
    assert errors and errors[0].startswith("line 3:")
    with pytest.raises(UnsafeDocument):
        validate(b'<!DOCTYPE x [<!ENTITY a "b">]><p:Invoice xmlns:p="urn:test:invoice"/>', xsd)


def test_invoice_written_by_fiscal_files_is_valid_against_the_official_xsd():
    from engine.formats.fiscal.fatturapa_write import create_invoice
    from engine.formats.fiscal.schema import find_xsd, validate
    from tests.unit.formats.fiscal.test_fiscal_fatturapa import spec

    xsd = find_xsd()
    if xsd is None or not (xsd.parent / "xmldsig-core-schema.xsd").is_file():
        pytest.skip("the official FatturaPA XSD is not on this computer (business agent dependency fatturapa_xsd)")
    for changes in ({}, {"format": "FPA12", "recipient_code": "UFABCD", "withholding": None, "pension_fund": None,
                         "lines": [{"description": "Servizio", "unit_price": 100, "vat_rate": 22}]}):
        data, _invoice = create_invoice(spec(**changes))
        assert validate(data, xsd) == [], changes
