"""
engine/domains/professional/legal: the computations of the Legal agent, against values worked out by hand (calendar of the year at hand).

  - deadlines: dies a quo, end of month, holidays (Christmas + St Stephen + Sunday, Easter Monday, 4 October from
    2026), Saturday only for procedural terms, the August suspension (term across August, event in August, backward
    term, two Augusts), free terms, special regimes reported;
  - TFR year by year and notice periods;
  - contract checklist, unfair terms, lease bounds;
  - letters: placeholders, the 15 / 14-day checks;
  - Normattiva / EUR-Lex addresses (the version at a date), article isolation, local version at a date;
  - citations: recognised in Italian / English forms; a citation no tool returned is caught.
"""

from __future__ import annotations

from datetime import date

import pytest

from engine.domains.professional.legal import citations, contracts, deadlines, employment, letters, sources
from tests.support.samples.legislation_samples import akn


# --------------------------------------------------------------------------- #
# Deadlines
# --------------------------------------------------------------------------- #

def _end(*args, **kwargs) -> str:
    return deadlines.compute_deadline(*args, **kwargs).end.isoformat()


def test_easter_and_holidays():
    assert deadlines.easter(2024) == date(2024, 3, 31)
    assert deadlines.easter(2026) == date(2026, 4, 5)
    assert deadlines.easter(2027) == date(2027, 3, 28)
    assert date(2026, 10, 4) in deadlines.holidays(2026) and date(2025, 10, 4) not in deadlines.holidays(2025)
    assert deadlines.holidays(2027)[date(2027, 3, 29)] == "Easter Monday"


def test_days_across_august_suspension_and_saturday():
    # 20 July + 30 days: 11 days of July, August not counted, 19 days of September -> Saturday 19 -> Monday 21
    result = deadlines.compute_deadline("2026-07-20", 30)
    assert result.end == date(2026, 9, 21)
    assert result.suspended == ["2026-08-01..2026-08-31"]
    assert result.skipped == ["2026-09-19 (Saturday)", "2026-09-20 (Sunday)"]
    assert any("art. 155 c. 4" in rule for rule in result.rules) and any("742/1969" in r for r in result.rules)


def test_event_in_august_starts_on_1_september():
    assert _end("2026-08-10", 40) == "2026-10-12"           # 40 days from 31 Aug = Sat 10 Oct -> Mon 12 Oct


def test_backward_term_skips_august_and_moves_back():
    assert _end("2026-09-10", 20, direction="before") == "2026-07-21"
    # 2026-09-30 - 20 days = 10 Sep (Thu): no August, no move
    assert _end("2026-09-30", 20, direction="before") == "2026-09-10"
    # 2026-10-12 - 10 days = Fri 2 Oct; 2026-10-14 - 10 = Sun 4 Oct (holiday) -> back to Sat 3 -> Fri 2
    result = deadlines.compute_deadline("2026-10-14", 10, direction="before")
    assert result.end == date(2026, 10, 2) and "previous working day" in " ".join(result.rules)


def test_two_augusts_in_one_year_term():
    assert _end("2026-07-01", 1, "years") == "2027-09-01"


def test_end_of_month_and_substantive_rules():
    assert _end("2026-01-31", 1, "months", "substantive") == "2026-02-28"      # a Saturday: not moved
    assert _end("2026-01-31", 1, "months", "procedural") == "2026-03-02"        # Saturday, Sunday -> Monday
    assert _end("2026-03-31", 1, "months") == "2026-04-30"
    assert _end("2024-02-29", 1, "years", "substantive") == "2025-02-28"
    # Christmas (Fri), St Stephen (Sat), Sunday -> Monday 28
    assert _end("2026-12-20", 5, "days", "substantive") == "2026-12-28"
    assert _end("2027-03-19", 10) == "2027-03-30"                                # Easter Monday 2027
    assert _end("2026-07-20", 30, "days", "substantive") == "2026-08-19"        # no suspension


def test_free_term_and_local_holiday():
    assert _end("2026-10-05", 10, "days", "substantive", free=True) == "2026-10-16"
    assert _end("2026-10-05", 10, "days", "substantive") == "2026-10-15"
    assert _end("2026-10-05", 10, "days", "substantive", extra_holidays=["2026-10-15"]) == "2026-10-16"


def test_special_regimes_are_reported():
    labour = deadlines.compute_deadline("2026-07-20", 30, matter="licenziamento")
    assert any("labour" in w and "742/1969" in w for w in labour.warnings)
    assert _end("2026-07-20", 30, august_suspension=False) == "2026-08-19"
    unknown = deadlines.compute_deadline("2026-07-20", 30, matter="marine salvage")
    assert any("not known to the calculator" in w for w in unknown.warnings)
    text = deadlines.render(deadlines.compute_deadline("2026-07-20", 30))
    assert "Not covered by the calculator" in text and "patron saint" in text


@pytest.mark.parametrize("kwargs", [{"unit": "weeks"}, {"kind": "tax"}, {"direction": "around"}, {"amount": 0}])
def test_bad_inputs(kwargs):
    arguments = {"start": "2026-01-01", "amount": 5, **kwargs}
    with pytest.raises(ValueError):
        deadlines.compute_deadline(**arguments)
    with pytest.raises(ValueError):
        deadlines.parse_date("yesterday")
    assert deadlines.parse_date("11/10/2026") == date(2026, 10, 11)


# --------------------------------------------------------------------------- #
# Employment
# --------------------------------------------------------------------------- #

def test_tfr_year_by_year():
    result = employment.compute_tfr([{"year": 2024, "pay": 27000}, {"year": 2025, "pay": 28000,
                                                                     "istat_increase": 1.2}])
    first, second = result.years
    assert (first.quota, first.contribution, first.fund_end) == (2000.0, 135.0, 1865.0)
    # 1865 x (1.5 + 0.75 x 1.2)% = 44.76; tax 17% = 7.61; + 28000 / 13.5 - 140
    assert second.revaluation_rate == 2.4 and second.revaluation == 44.76 and second.tax == 7.61
    assert second.fund_end == 3836.22 and result.total == 3836.22
    with pytest.raises(ValueError, match="ISTAT"):
        employment.compute_tfr([{"year": 2024, "pay": 1000}, {"year": 2025, "pay": 1000}])
    with pytest.raises(ValueError, match="consecutive"):
        employment.compute_tfr([{"year": 2020, "pay": 1}, {"year": 2022, "pay": 1}])


def test_notice_from_the_agreement_table():
    table = [{"level": "4", "min_years": 0, "max_years": 5, "days": 15},
             {"level": "4", "min_years": 5, "max_years": "", "days": 20}]
    assert employment.pick_notice(table, "4", 6)["days"] == 20
    data = employment.compute_notice("2026-10-11", days=20, monthly_pay=2600)
    assert data["last_day"] == "2026-10-31" and data["daily_pay"] == 100.0 and data["indemnity_in_lieu"] == 2000.0
    assert employment.compute_notice("2026-01-31", months=1)["last_day"] == "2026-02-28"
    with pytest.raises(ValueError):
        employment.pick_notice(table, "7", 1)


# --------------------------------------------------------------------------- #
# Contracts
# --------------------------------------------------------------------------- #

LEASE = """CONTRATTO DI LOCAZIONE AD USO ABITATIVO
Il locatore Mario Rossi e il conduttore Anna Bianchi convengono:
1. Durata: il contratto ha durata di quattro anni, rinnovabile.
2. Canone annuo di euro 9.600, da versare in rate mensili.
3. Deposito cauzionale pari a 4 mensilità del canone.
4. Foro competente esclusivo di Milano.
5. Il contratto si rinnova automaticamente salvo disdetta.
"""


def test_lease_checklist_figures_and_unfair_terms():
    result = contracts.review(LEASE, "rent_4_4")
    missing = {item["id"] for item in result.missing}
    assert {"energy", "registration", "property"} <= missing and "rent" not in missing
    deposit = next(f for f in result.figures if f["figure"] == "deposit")
    assert deposit["value"] == "4 months of rent" and deposit["ok"] is False
    assert next(f for f in result.figures if f["figure"] == "duration")["ok"] is True
    flagged = {item["id"] for item in result.flagged}
    assert {"forum", "renewal"} <= flagged
    text = contracts.render(result)
    assert "OUTSIDE THE LIMIT (art. 11 L. 392/1978)" in text and "art. 33 c. 2 lett. u" in text
    transitional = contracts.review(LEASE.replace("quattro anni", "24 mesi"), "rent_transitional")
    assert next(f for f in transitional.figures if f["figure"] == "duration")["ok"] is False
    with pytest.raises(ValueError):
        contracts.review(LEASE, "marriage")
    with pytest.raises(ValueError):
        contracts.review("  ", "rent_4_4")


# --------------------------------------------------------------------------- #
# Letters
# --------------------------------------------------------------------------- #

def test_letters_placeholders_and_checks():
    letter = letters.draft("diffida", {"mittente": "Mario Rossi", "termine_giorni": 10}, today=date(2026, 10, 11))
    assert "art. 1454 c.c." in letter.text and "[DA COMPLETARE: destinatario]" in letter.text
    assert "destinatario" in letter.missing and "mittente" not in letter.missing
    assert "SHORTER than the 15 days" in letter.checks[0] and "11/10/2026" in letter.text
    late = letters.draft("recesso", {"data_consegna": "2026-10-01", "data": "2026-10-20"})
    assert "last day 2026-10-15" in late.checks[0] and "LATE" in late.checks[0]
    english = letters.draft("gdpr_accesso", {"mittente": "Ann"}, language="en")
    assert english.language == "en" and "Article 15" in english.text and "[TO BE COMPLETED: riferimenti]" in english.text
    assert letters.draft("diffida", {}, language="en").language == "it"            # no English diffida
    with pytest.raises(ValueError):
        letters.draft("eviction", {})


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #

def test_normattiva_and_eurlex_addresses():
    act = sources.find_act("c.c.")
    assert sources.normattiva_url(act.urn, "1453", "2020-01-01") == (
        "https://www.normattiva.it/uri-res/N2Ls?urn:nir:stato:regio.decreto:1942-03-16;262~art1453!vig=2020-01-01")
    assert sources.nir_urn("legge", "1998-12-09", "431") == "urn:nir:stato:legge:1998-12-09;431"
    assert sources.normattiva_url("urn:nir:stato:legge:1998-12-09;431", "2 bis").endswith("~art2bis")
    assert sources.celex_number("regulation", 2016, 679) == "32016R0679"
    assert sources.celex_number("directive", 2019, 771) == "32019L0771"
    assert sources.eurlex_url("32016R0679", "en", "2016-05-04").endswith("/EN/TXT/?uri=CELEX:02016R0679-20160504")
    for bad in (lambda: sources.nir_urn("editto", "1998-12-09", "1"), lambda: sources.nir_urn("legge", "1998", "1"),
                lambda: sources.eurlex_url("GDPR"), lambda: sources.normattiva_url("http://x")):
        with pytest.raises(sources.SourceError):
            bad()


def test_article_isolation():
    page = ("Codice civile\nArt. 1453\nRisolubilità del contratto per inadempimento\nNei contratti...\n"
            "Art. 1453-bis\nAltro\nArt. 1454\nDiffida ad adempiere\n")
    body = sources.isolate_article(page, "1453")
    assert body.startswith("Art. 1453\n") and "Nei contratti" in body and "Diffida" not in body and "Altro" not in body
    assert sources.isolate_article(page, "1453 bis").startswith("Art. 1453-bis")
    assert sources.isolate_article(page, "99") == ""
    eu = "Articolo 15\nDiritto di accesso\nL'interessato ha il diritto...\nArticolo 16\nRettifica"
    assert "Rettifica" not in sources.isolate_article(eu, "15", eu=True)


def test_local_version_at_date(tmp_path):
    old = tmp_path / "v2020.xml"
    new = tmp_path / "v2023.xml"
    old.write_text(akn("2020-03-01", "Testo originale."), encoding="utf-8")
    new.write_text(akn("2023-01-15", "Testo modificato."), encoding="utf-8")
    assert sources.version_at([new, old], "2022-06-30")[0] == old
    assert sources.version_at([old, new], "2024-01-01")[0] == new
    with pytest.raises(sources.SourceError, match="no version in force"):
        sources.version_at([old, new], "2019-01-01")


# --------------------------------------------------------------------------- #
# Citations
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, keys", [
    ("ai sensi dell'art. 1454 c.c. e dell'art. 1219 cod. civ.", ["cc#1454", "cc#1219"]),
    ("artt. 1453 e 1455 c.c.", ["cc#1453", "cc#1455"]),
    ("art. 2, comma 3, della legge 9 dicembre 1998, n. 431", ["l:1998:431#2"]),
    ("L. 431/1998, art. 5", ["l:1998:431#5"]),
    ("art. 15 GDPR", ["eu:2016:679#15"]),
    ("Article 17 of Regulation (EU) 2016/679", ["eu:2016:679#17"]),
    ("art. 52 del Codice del consumo", ["dlgs:2005:206#52"]),
    ("art. 155 c.p.c.", ["cpc#155"]),
    ("art. 2-bis D.Lgs. 81/2015", ["dlgs:2015:81#2-bis"]),
    ("art. 13 della legge n. 431 del 1998", ["l:1998:431#13"]),
    ("the article 3 says so", []),
])
def test_citations_recognised(text, keys):
    assert [c.key for c in citations.extract(text)] == keys


def test_claim_check_catches_a_citation_no_tool_returned():
    outputs = ["Source: Codice civile — art. 1453 c.c. — current version — https://...\nArt. 1453\nNei contratti..."]
    report = "Per l'art. 1453 c.c. puoi chiedere la risoluzione; l'art. 1455 c.c. e Cass. n. 999/2020 lo confermano."
    assert citations.unsupported_citations(report, outputs) == ["art. 1455 c.c.", "decision n. 999/2020"]
    problems = citations.report_problems(report, outputs)
    assert len(problems) == 1 and "art. 1455 c.c." in problems[0] and "legal_source" in problems[0]
    assert citations.report_problems("Per l'art. 1453 c.c. puoi chiedere la risoluzione.", outputs) == []
    # A local file shows "Art. 2" under its own title: the act named anywhere + the bare article is enough
    local = ["Source: local file v.xml — LEGGE 1 marzo 2020, n. 12\nArt. 2 - Obblighi\n1. I comuni..."]
    assert citations.report_problems("L'art. 2 della L. 12/2020 obbliga i comuni.", local) == []
    assert citations.report_problems("L'art. 7 della L. 12/2020 lo vieta.", local) != []
