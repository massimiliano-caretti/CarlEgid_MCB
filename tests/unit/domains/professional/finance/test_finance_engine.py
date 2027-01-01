"""
engine/domains/professional/finance: the computations of the "finance" agent against values computed independently (by hand,
closed formulas, the Microsoft XIRR example), the versioned tax tables (one table per tax year, the refusal of a year
that is not there), the bank-export readers and analyses, the GnuCash readers, the public-statistics clients (mocked).
"""

from __future__ import annotations

import asyncio
import gzip
import json
import sqlite3

import httpx
import pytest

from engine.domains.professional.finance import NOTICE, PersonalFinanceError, budget, invest, ledgers, loans, rates, tables, taxes


# --------------------------------------------------------------------------- #
# Versioned tables
# --------------------------------------------------------------------------- #

def test_every_table_names_year_source_and_check_date():
    rows = tables.overview()
    assert {r["rule"] for r in rows} == set(tables.TABLES)
    assert all(r["source"] and r["checked"] for r in rows)
    assert tables.years("irpef") == [2024, 2025, 2026]
    assert tables.table("irpef", 2026).data["brackets"][1] == (50000, 0.33)
    assert tables.table("irpef", 2025).data["brackets"][1] == (50000, 0.35)


@pytest.mark.parametrize("rule,year", [("irpef", 2023), ("irpef", 2027), ("isee", 2026), ("checklist", 2026),
                                       ("forfettario", 2022)])
def test_a_missing_year_is_refused_never_guessed(rule, year):
    with pytest.raises(PersonalFinanceError) as error:
        tables.table(rule, year)
    text = str(error.value)
    assert f"no {rule} table for tax year {year}" in text and "does not apply another year's rules" in text
    assert ", ".join(map(str, tables.years(rule))) in text


def test_year_is_required():
    with pytest.raises(PersonalFinanceError, match="give the tax year"):
        tables.table("irpef", None)


# --------------------------------------------------------------------------- #
# IRPEF, checklist, IMU, ISEE, forfettario, capital gains, stamp duty
# --------------------------------------------------------------------------- #

def test_irpef_2025_employee_35000():
    result = taxes.irpef_estimate(2025, 35000, employment_income=35000)
    # 28,000 x 23% + 7,000 x 35%; detraction 1,910 x 15,000 / 22,000 + 65; extra 1,000 x 5,000 / 8,000
    assert result["gross_tax"] == 8890.0
    assert result["detractions"] == {"work": 1367.27, "employee_extra": 625.0}
    assert result["net_irpef"] == 6897.73 and result["tax_year"] == 2025 and result["notice"] == NOTICE
    assert "L. 30 December 2024 n. 207" in result["source"]


def test_irpef_2026_second_bracket_and_2024_detraction():
    assert taxes.irpef_estimate(2026, 35000, kind="none")["gross_tax"] == 6440 + 7000 * 0.33
    result = taxes.irpef_estimate(2024, 20000)
    assert result["gross_tax"] == 4600.0
    assert result["detractions"]["work"] == round(1910 + 1190 * 8000 / 13000, 2)
    assert "employee_extra" not in result["detractions"]                    # a 2025+ measure


def test_irpef_19_percent_detractions_cap_and_reductions():
    result = taxes.irpef_estimate(2025, 30000, health_expenses=1129.11, mortgage_interest=5000)
    assert result["detractions"]["health_19"] == 190.0                     # 19% over the 129.11 franchise
    assert result["detractions"]["mortgage_interest_19"] == 760.0          # interest capped at 4,000
    capped = taxes.irpef_estimate(2025, 90000, kind="none", expenses_19=20000, children=1)
    assert capped["detractions"]["other_19"] == round(14000 * 0.70 * 0.19, 2)
    reduced = taxes.irpef_estimate(2024, 180000, kind="none", expenses_19=1000)
    assert reduced["detractions"].get("other_19", 0) == 0                   # 190 x 0.5 = 95, minus 260 -> 0
    small = taxes.irpef_estimate(2025, 10000, health_expenses=5000)
    assert small["net_irpef"] == 0 and any("incapienza" in n for n in small["notes"])


def test_irpef_surcharges_only_with_the_rates_given():
    assert "surcharges" not in taxes.irpef_estimate(2025, 30000)
    assert taxes.irpef_estimate(2025, 30000, regional_rate=1.73, municipal_rate=0.8)["surcharges"] == {
        "regional": 519.0, "municipal": 240.0}


def test_checklist_items_and_amounts():
    result = taxes.checklist(2025, {"health": 629.11, "sports_children": 400, "school_fees": 500})
    items = {i["key"]: i for i in result["items"]}
    assert items["health"]["detraction"] == 95.0 and items["sports_children"]["detraction"] == 39.9
    assert "school_fees" not in items and any("school_fees" in n for n in result["notes"])
    assert taxes.checklist(2024, {"veterinary": 1000})["items"][-1]
    vet = {i["key"]: i for i in taxes.checklist(2024, {"veterinary": 1000})["items"]}["veterinary"]
    assert vet["detraction"] == round((550 - 129.11) * 0.19, 2)


def test_imu():
    assert taxes.imu(2025, "A/2", 1000, rate=1.06)["imu"] == 1780.8                 # 1000 x 1.05 x 160 x 1.06%
    assert taxes.imu(2025, "A/2", 1000, main_home=True)["imu"] == 0.0
    luxury = taxes.imu(2025, "A/1", 2000, rate=0.6, main_home=True)
    assert luxury["imu"] == 2016.0 - 200.0
    agreed = taxes.imu(2025, "A/3", 1000, rate=1.0, reductions=["concordato"], months=6, share=50)
    assert agreed["imu"] == round(1000 * 1.05 * 160 * 0.01 * 0.75 * 0.5 * 0.5, 2)
    shop = taxes.imu(2025, "C/1", 1000, rate=1.06)
    assert shop["taxable_base"] == 1000 * 1.05 * 55
    default = taxes.imu(2025, "C/6", 100)
    assert any("comune's rate was not given" in n for n in default["notes"])
    with pytest.raises(PersonalFinanceError):
        taxes.imu(2025, "Z/9", 100)


def test_isee_estimate_by_year():
    inputs = dict(members=3, children=1, incomes=40000, employment_income=40000, main_home_value=120000,
                  movable_assets=30000, government_bonds=10000)
    # ISR 40,000 - 3,000; ISP (120,000 - 52,500) x 2/3 + (30,000 - 10,000 bonds - 10,000); ISE = ISR + 20% ISP
    assert taxes.isee_estimate(2025, **inputs)["isee"] == round((37000 + 0.2 * 55000) / 2.04, 2)
    assert taxes.isee_estimate(2024, **inputs)["isee"] == round((37000 + 0.2 * 65000) / 2.04, 2)
    with pytest.raises(PersonalFinanceError):
        taxes.isee_estimate(2026, **inputs)


def test_forfettario_and_capital_gains_and_stamp_duty():
    flat = taxes.forfettario(2025, 40000, activity="professional", contributions_paid=5000)
    assert flat["taxable_income"] == 26200.0 and flat["tax"] == 3930.0
    assert taxes.forfettario(2025, 40000, coefficient=78, startup=True)["tax"] == round(31200 * 0.05, 2)
    assert any("ends from the next year" in n for n in taxes.forfettario(2025, 90000, activity="other")["notes"])
    assert any("not checked" in n for n in taxes.forfettario(2026, 1000, activity="other",
                                                             employee_income=10000)["notes"])
    gain = taxes.capital_gains(2025, 1000, government_bonds_share=0.5)
    assert gain["tax"] == 192.5                                                        # 500 x 26% + 500 x 12.5%
    used = taxes.capital_gains(2025, 1000, losses=[{"year": 2020, "amount": 300}, {"year": 2022, "amount": 400}])
    assert used["losses_used"] == [{"year": 2022, "used": 400.0}] and used["tax"] == 156.0
    loss = taxes.capital_gains(2025, -500)
    assert loss["loss_to_carry"] == 500.0 and loss["usable_until"] == 2029
    assert taxes.stamp_duty(2025, value=50000)["duty"] == 100.0
    assert taxes.stamp_duty(2025, average_balance=6000)["duty"] == 34.2
    assert taxes.stamp_duty(2025, average_balance=4000)["duty"] == 0.0


# --------------------------------------------------------------------------- #
# Loans and investments
# --------------------------------------------------------------------------- #

def test_french_schedule_against_the_closed_formula():
    result = loans.schedule(150000, 3, years=25)
    i = 0.03 / 12
    assert result["first_instalment"] == round(150000 * i / (1 - (1 + i) ** -300), 2) == 711.32
    assert all(result["checks"].values()) and len(result["schedule"]) == 300


def test_italian_schedule_by_hand():
    result = loans.schedule(1200, 12, periods=12, method="italian")
    assert result["total_interest"] == 78.0                       # 12 + 11 + ... + 1 at 1% a month
    assert result["first_instalment"] == 112.0 and result["last_instalment"] == 101.0


def test_early_repayment_and_surroga():
    reduce_payment = loans.early_repayment(100000, 3, years=20, paid_instalments=60, amount=20000,
                                           mode="reduce_payment")
    residual = loans.amortise(100000, 0.0025, 240)[59]["balance"]
    assert reduce_payment["instalment_after"] == round(loans.french_payment(residual - 20000, 0.0025, 180), 2)
    reduce_term = loans.early_repayment(100000, 3, years=20, paid_instalments=60, amount=20000)
    assert reduce_term["instalments_left_after"] < 180
    assert reduce_term["interest_saved"] > reduce_payment["interest_saved"] > 0
    switch = loans.surroga(120000, 216, 3.8, 2.9, costs=0)
    assert switch["instalment_new"] < switch["instalment_now"] and switch["break_even_instalment"] == 1
    with pytest.raises(PersonalFinanceError):
        loans.early_repayment(1000, 3, periods=10, paid_instalments=10, amount=1)


def test_taeg():
    plain = loans.taeg(10000, 5, years=5)
    assert plain["taeg_percent"] == round(((1 + 0.05 / 12) ** 12 - 1) * 100, 3)
    with_costs = loans.taeg(10000, 5, years=5, upfront_costs=200, periodic_costs=2)
    assert with_costs["taeg_percent"] > plain["taeg_percent"] and all(with_costs["checks"].values())


def test_xirr_microsoft_example_and_one_year():
    flows = [{"date": "2008-01-01", "amount": -10000}, {"date": "2008-03-01", "amount": 2750},
             {"date": "2008-10-30", "amount": 4250}, {"date": "2009-02-15", "amount": 3250},
             {"date": "2009-04-01", "amount": 2750}]
    assert abs(invest.xirr(flows)["xirr_percent"] - 37.3362535) < 1e-4
    assert invest.xirr([{"date": "2021-01-01", "amount": -1000}, {"date": "2022-01-01", "amount": 1100}])[
        "xirr_percent"] == 10.0
    with pytest.raises(PersonalFinanceError):
        invest.xirr([{"date": "2021-01-01", "amount": 100}, {"date": "2022-01-01", "amount": 100}])


def test_growth_fees_real_value_returns():
    result = invest.growth(initial=10000, contribution=0, gross_return_percent=5, fee_percent=1, years=20)
    assert result["final_without_fees"] == round(10000 * 1.05 ** 20, 2)
    assert result["final_with_fees"] == round(10000 * (1.05 * 0.99) ** 20, 2)
    real = invest.real_value(1000, index_from=100, index_to=110, nominal_final=1210)
    assert real["same_purchasing_power"] == 1100.0 and real["real_return_percent"] == 10.0
    assert invest.real_value(100, inflation_percent=[10, 10])["price_factor"] == 1.21
    assert invest.returns(100, 121, years=2)["annualised_percent"] == 10.0


# --------------------------------------------------------------------------- #
# Budget: bank exports, categories, recurring payments, anomalies
# --------------------------------------------------------------------------- #

ITALIAN_EXPORT = """Estratto conto
Intestatario;Mario
Data contabile;Data valuta;Dare;Avere;Descrizione operazioni
02/01/2026;02/01/2026;;2.500,00;Bonifico stipendio ACME SRL
05/01/2026;05/01/2026;12,99;;Pagamento NETFLIX.COM
05/02/2026;05/02/2026;12,99;;Pagamento NETFLIX.COM
05/03/2026;05/03/2026;12,99;;Pagamento NETFLIX.COM
10/01/2026;10/01/2026;85,40;;POS ESSELUNGA MILANO
11/01/2026;11/01/2026;85,40;;POS ESSELUNGA MILANO
20/01/2026;20/01/2026;1.250,00;;Rata mutuo casa
"""

REVOLUT = """Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance
CARD_PAYMENT,Current,2026-01-03 10:00:00,2026-01-04 10:00:00,Spotify,-10.99,0.00,EUR,COMPLETED,100
CARD_PAYMENT,Current,2026-01-05 10:00:00,2026-01-05 10:00:00,Amazon,-30.00,0.00,EUR,REVERTED,100
TOPUP,Current,2026-01-06 10:00:00,2026-01-06 10:00:00,Top-up,200.00,1.00,EUR,COMPLETED,300
"""


def test_italian_export_debit_credit_and_categories(tmp_path):
    path = tmp_path / "movimenti.csv"
    path.write_text(ITALIAN_EXPORT, encoding="cp1252")
    kind, entries = budget.load_movements(path)
    assert "synonyms" in kind and len(entries) == 7
    assert entries[0].amount == 2500.0 and entries[-1].amount == -1250.0 and entries[0].date == "2026-01-02"
    budget.categorise(entries)
    assert [e.category for e in entries] == ["income", "subscriptions", "subscriptions", "subscriptions",
                                             "groceries", "groceries", "loan"]
    budget.categorise(entries, {"food": ["esselunga"]})
    assert entries[4].category == "food"


def test_revolut_profile_drops_reverted_and_subtracts_fees(tmp_path):
    path = tmp_path / "revolut.csv"
    path.write_text(REVOLUT, encoding="utf-8")
    kind, entries = budget.load_movements(path)
    assert "revolut" in kind and [e.amount for e in entries] == [-10.99, 199.0]
    assert entries[0].date == "2026-01-04"


def test_xlsx_export(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Data", "Operazione", "Dettagli", "Conto o carta", "Contabilizzazione", "Categoria", "Valuta",
                  "Importo"])
    sheet.append(["2026-01-05", "Pagamento", "IPER", "conto", "si", "Spesa", "EUR", -42.5])
    path = tmp_path / "intesa.xlsx"
    book.save(path)
    kind, entries = budget.load_movements(path)
    assert "intesa_sanpaolo" in kind and entries[0].amount == -42.5 and entries[0].counterparty == "IPER"


def test_summary_recurring_anomalies(tmp_path):
    path = tmp_path / "movimenti.csv"
    path.write_text(ITALIAN_EXPORT, encoding="utf-8")
    _, entries = budget.load_movements(path)
    budget.categorise(entries)
    summary = budget.summary(entries)
    assert summary["money_in"] == 2500.0 and summary["money_out"] == round(3 * 12.99 + 2 * 85.40 + 1250, 2)
    assert summary["spending_by_category"][0]["category"] == "loan"
    recurring = budget.recurring(entries)
    assert recurring[0]["period"] == "monthly" and recurring[0]["yearly_cost"] == round(12.99 * 12, 2)
    assert recurring[0]["next_expected"] == "2026-04-04"
    found = budget.anomalies(entries)
    assert [a["kind"] for a in found] == ["possible duplicate"]
    assert "date;amount;category" in budget.to_csv(entries)


def test_unknown_export_asks_for_columns(tmp_path):
    path = tmp_path / "strano.csv"
    path.write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(PersonalFinanceError, match="give `columns`"):
        budget.load_movements(path)
    path.write_text("Quando;Quanto;Cosa\n01/02/2026;-5,00;caffè\n", encoding="utf-8")
    _, entries = budget.load_movements(path, {"date": "Quando", "amount": "Quanto", "description": "Cosa"})
    assert entries[0].amount == -5.0


def test_bank_file_through_engine_finance(tmp_path):
    qif = tmp_path / "conto.qif"
    qif.write_text("!Type:Bank\nD01/15/2026\nT-45.00\nPENEL ENERGIA\n^\nD01/20/2026\nT1000.00\nPSTIPENDIO\n^\n",
                   encoding="utf-8")
    kind, entries = budget.load_movements(qif)
    assert kind == "qif" and sorted(e.amount for e in entries) == [-45.0, 1000.0]
    budget.categorise(entries)
    assert {e.category for e in entries} == {"utilities", "income"}


# --------------------------------------------------------------------------- #
# Ledgers
# --------------------------------------------------------------------------- #

def _gnucash_sqlite(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE commodities (guid TEXT, mnemonic TEXT);
        CREATE TABLE accounts (guid TEXT, name TEXT, account_type TEXT, parent_guid TEXT, commodity_guid TEXT);
        CREATE TABLE splits (guid TEXT, tx_guid TEXT, account_guid TEXT, quantity_num INT, quantity_denom INT);
        INSERT INTO commodities VALUES ('eur', 'EUR');
        INSERT INTO accounts VALUES ('root', 'Root Account', 'ROOT', NULL, NULL);
        INSERT INTO accounts VALUES ('assets', 'Attività', 'ASSET', 'root', 'eur');
        INSERT INTO accounts VALUES ('bank', 'Conto', 'BANK', 'assets', 'eur');
        INSERT INTO accounts VALUES ('food', 'Spesa', 'EXPENSE', 'root', 'eur');
        INSERT INTO splits VALUES ('s1', 't1', 'bank', -4550, 100);
        INSERT INTO splits VALUES ('s2', 't1', 'food', 4550, 100);
        INSERT INTO splits VALUES ('s3', 't2', 'bank', 100000, 100);
    """)
    db.commit()
    db.close()


def test_gnucash_sqlite_and_xml(tmp_path):
    book = tmp_path / "casa.gnucash"
    _gnucash_sqlite(book)
    result = ledgers.balances(book)
    rows = {r["account"]: r for r in result["accounts"]}
    assert rows["Attività:Conto"]["balance"] == 954.5 and rows["Spesa"]["balance"] == 45.5
    assert rows["Spesa"]["type"] == "EXPENSE" and "SQLite" in result["format"]

    xml = """<?xml version="1.0" encoding="utf-8" ?>
<gnc-v2 xmlns:gnc="http://www.gnucash.org/XML/gnc" xmlns:act="http://www.gnucash.org/XML/act"
        xmlns:trn="http://www.gnucash.org/XML/trn" xmlns:split="http://www.gnucash.org/XML/split"
        xmlns:cmdty="http://www.gnucash.org/XML/cmdty">
<gnc:book>
<gnc:account version="2.0.0"><act:name>Root Account</act:name><act:id type="guid">r</act:id><act:type>ROOT</act:type></gnc:account>
<gnc:account version="2.0.0"><act:name>Conto</act:name><act:id type="guid">b</act:id><act:type>BANK</act:type>
<act:commodity><cmdty:space>CURRENCY</cmdty:space><cmdty:id>EUR</cmdty:id></act:commodity><act:parent type="guid">r</act:parent></gnc:account>
<gnc:transaction version="2.0.0"><trn:splits>
<trn:split><split:quantity>-1250/100</split:quantity><split:account type="guid">b</split:account></trn:split>
</trn:splits></gnc:transaction>
</gnc:book></gnc-v2>"""
    compressed = tmp_path / "old.gnucash"
    compressed.write_bytes(gzip.compress(xml.encode()))
    result = ledgers.balances(compressed)
    assert result["accounts"] == [{"account": "Conto", "currency": "EUR", "balance": -12.5, "type": "BANK"}]


def test_ledger_kinds():
    assert ledgers.ledger_kind("a.journal") == "hledger" and ledgers.ledger_kind("b.beancount") == "beancount"
    with pytest.raises(PersonalFinanceError):
        ledgers.balances("x.txt")


# --------------------------------------------------------------------------- #
# Public statistics (mocked network)
# --------------------------------------------------------------------------- #

def test_ecb_rates_last_fixing_before_the_day(monkeypatch):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text="KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
                                        "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-10-08,1.1612\n"
                                        "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-10-09,1.1650\n")

    monkeypatch.setattr(rates, "TRANSPORT", httpx.MockTransport(handler))
    result = asyncio.run(rates.ecb_rates("usd", "2026-10-11"))
    assert result["rates"] == [{"date": "2026-10-09", "rate": 1.165}]
    assert "D.USD.EUR.SP00.A" in seen[0] and "endPeriod=2026-10-11" in seen[0]


def test_hicp_index(monkeypatch):
    payload = {"value": {"0": 120.5, "1": 121.0, "2": 126.2},
               "dimension": {"time": {"category": {"index": {"2025-01": 0, "2025-02": 1, "2026-01": 2}}}}}
    monkeypatch.setattr(rates, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(200, json=payload)))
    result = asyncio.run(rates.hicp_index("2025-01", "2026-01", dataset="prc_hicp_midx", item="CP00", unit="I15"))
    assert (result["index_from"], result["index_to"]) == (120.5, 126.2)
    with pytest.raises(PersonalFinanceError, match="no prc_hicp_midx value"):
        asyncio.run(rates.hicp_index("2024-01", "2026-01", dataset="prc_hicp_midx", item="CP00", unit="I15"))


def test_results_are_json_serialisable():
    assert json.dumps(taxes.irpef_estimate(2025, 30000)) and json.dumps(loans.surroga(1000, 12, 3, 2))
