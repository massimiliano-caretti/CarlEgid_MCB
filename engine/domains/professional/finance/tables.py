"""
Versioned tax tables: every Italian tax rule the finance agent applies, per TAX YEAR (anno d'imposta: the year the
income was earned; the 730 filed in year Y covers tax year Y - 1), with its legal source and the date it was checked.

A computation asks `table(rule, year)`. A year that is not in the table is REFUSED with the years available: the
agent never applies a year's rules to another year and never guesses a value that was not checked. Adding a year is
adding one entry here (with its source and check date) and a test.

Rules:
  irpef            brackets, the work / pension / self-employment detractions (art. 13 TUIR), the reductions of the
                   19% detractions by income, the 2025+ cap on deductible expenses (art. 16-ter TUIR) and the
                   2025+ measures for employees (L. 207/2024, art. 1 c. 4-9)
  checklist        730 / Redditi PF deductions and detractions: rate, cap, documents to keep
  imu              IMU (L. 160/2019, art. 1 c. 738-783): multipliers per cadastral category, rates, reductions
  isee             ISEE estimate (DPCM 159/2013): deductions, allowances, equivalence scale
  forfettario      flat-rate regime for small businesses (L. 190/2014, c. 54-89): thresholds, tax rates, coefficients
  capital_gains    26% / 12.5% (government bonds), loss carry-forward, administered vs declared regime
  stamp_duty       imposta di bollo on financial products and current accounts, IVAFE abroad
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.domains.professional.finance import PersonalFinanceError

CHECKED = "2026-10-11"


@dataclass(frozen=True)
class Table:
    rule: str
    year: int
    source: str
    checked: str
    data: dict = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def header(self) -> str:
        return f"{self.rule} rules for tax year {self.year} (source: {self.source}; checked {self.checked})"


# --------------------------------------------------------------------------- #
# IRPEF
# --------------------------------------------------------------------------- #

# Work detractions (art. 13 TUIR): piecewise formulas on the total income R (net of the main home)
EMPLOYEE_2024 = {"flat_up_to": 15000, "flat": 1955, "minimum_permanent": 690, "minimum_fixed_term": 1380,
                 "band2": {"to": 28000, "base": 1910, "extra": 1190, "width": 13000},
                 "band3": {"to": 50000, "base": 1910, "width": 22000},
                 "bonus": {"from": 25000, "to": 35000, "amount": 65}}
PENSION_2022 = {"flat_up_to": 8500, "flat": 1955, "minimum": 713,
                "band2": {"to": 28000, "base": 700, "extra": 1255, "width": 19500},
                "band3": {"to": 50000, "base": 700, "width": 22000},
                "bonus": {"from": 25000, "to": 29000, "amount": 50}}
SELF_EMPLOYED_2022 = {"flat_up_to": 5500, "flat": 1265, "minimum": 0,
                      "band2": {"to": 28000, "base": 500, "extra": 765, "width": 22500},
                      "band3": {"to": 50000, "base": 500, "width": 22000},
                      "bonus": {"from": 11000, "to": 17000, "amount": 50}}
# Reduction of the 19% detractions above 120,000 euro (art. 15 c. 3-bis TUIR; health and mortgage interest excluded)
HIGH_INCOME_19 = {"from": 120000, "to": 240000}
# The 19% detractions the IRPEF estimate computes (art. 15 c. 1 lett. b and c TUIR)
DETRACTIONS_19 = {"rate": 0.19, "health_franchise": 129.11, "mortgage_interest_cap": 4000.0}
# From 2025: cap on the expenses that give detractions (art. 16-ter TUIR), base amount x coefficient by children
EXPENSE_CAP_2025 = {"over": 75000, "base_up_to_100000": 14000, "base_over_100000": 8000,
                    "coefficients": {0: 0.50, 1: 0.70, 2: 0.85, 3: 1.00}, "disabled_child": 1.00}
# From 2025, employees (L. 207/2024, art. 1 c. 4-9): an amount outside the income up to 20,000 euro, then an
# additional detraction from 20,000 to 40,000 euro
EMPLOYEE_MEASURES_2025 = {"exempt_sum": {"total_income_up_to": 20000,
                                         "bands": [(8500, 0.071), (15000, 0.053), (20000, 0.048)]},
                          "extra_detraction": {"from": 20000, "flat_to": 32000, "to": 40000, "amount": 1000}}

IRPEF = {
    2024: Table("irpef", 2024, "D.Lgs. 30 December 2023 n. 216, art. 1 and 2 (TUIR art. 11, 13, 15)", CHECKED,
                {"brackets": [(28000, 0.23), (50000, 0.35), (None, 0.43)], "employee": EMPLOYEE_2024,
                 "pension": PENSION_2022, "self_employed": SELF_EMPLOYED_2022, "high_income_19": HIGH_INCOME_19,
                 "rate_19": DETRACTIONS_19, "reduction_over_50000": 260},
                ("Above 50,000 euro of total income the 19% detractions (health expenses excluded) are reduced by "
                 "260 euro (2024 only).",)),
    2025: Table("irpef", 2025, "L. 30 December 2024 n. 207, art. 1 c. 2-10 (TUIR art. 11, 13, 15, 16-ter)", CHECKED,
                {"brackets": [(28000, 0.23), (50000, 0.35), (None, 0.43)], "employee": EMPLOYEE_2024,
                 "pension": PENSION_2022, "self_employed": SELF_EMPLOYED_2022, "high_income_19": HIGH_INCOME_19,
                 "rate_19": DETRACTIONS_19, "expense_cap": EXPENSE_CAP_2025, "employee_measures": EMPLOYEE_MEASURES_2025},
                ("Art. 16-ter TUIR: above 75,000 euro of total income the expenses that give detractions are capped "
                 "(health expenses, and mortgages / insurance / building works started before 2025, excluded).",)),
    2026: Table("irpef", 2026, "L. 30 December 2025 n. 199 (2026 budget law): second bracket 33%; L. 207/2024 "
                "measures kept", CHECKED,
                {"brackets": [(28000, 0.23), (50000, 0.33), (None, 0.43)], "employee": EMPLOYEE_2024,
                 "pension": PENSION_2022, "self_employed": SELF_EMPLOYED_2022, "high_income_19": HIGH_INCOME_19,
                 "rate_19": DETRACTIONS_19, "expense_cap": EXPENSE_CAP_2025, "employee_measures": EMPLOYEE_MEASURES_2025},
                ("Tax year 2026 is filed in 2027: check the final instructions of the Agenzia delle Entrate when "
                 "they are published.",)),
}

# --------------------------------------------------------------------------- #
# 730 / Redditi PF checklist (rate, cap, documents); `years` = the tax years the item was checked for
# --------------------------------------------------------------------------- #

def _item(key, label, kind, rate, cap, source, documents, years=(2024, 2025), franchise=0.0, note=""):
    return {"key": key, "label": label, "kind": kind, "rate": rate, "cap": cap, "franchise": franchise,
            "source": source, "documents": documents, "years": years, "note": note}


CHECKLIST_ITEMS = [
    _item("health", "Spese sanitarie (medical expenses)", "detraction", 0.19, None, "art. 15 c. 1 lett. c TUIR",
          "receipts / invoices with the fiscal code, traceable payment (not needed for medicines, medical devices, "
          "public or accredited facilities)", franchise=129.11, note="excluded from the 16-ter cap"),
    _item("mortgage_interest", "Interessi passivi mutuo abitazione principale", "detraction", 0.19, 4000.0,
          "art. 15 c. 1 lett. b TUIR", "bank certificate of the interest paid, purchase deed, mortgage contract"),
    _item("sports_children", "Attività sportive ragazzi 5-18 anni", "detraction", 0.19, 210.0,
          "art. 15 c. 1 lett. i-quinquies TUIR", "receipt of the club with the data of the payer and the child; "
          "cap per child"),
    _item("student_rent", "Canoni studenti universitari fuori sede", "detraction", 0.19, 2633.0,
          "art. 15 c. 1 lett. i-sexies TUIR", "registered rent contract, payments"),
    _item("funeral", "Spese funebri", "detraction", 0.19, 1550.0, "art. 15 c. 1 lett. d TUIR",
          "invoice; cap per death"),
    _item("life_insurance", "Assicurazioni vita / infortuni", "detraction", 0.19, 530.0,
          "art. 15 c. 1 lett. f TUIR", "certificate of the insurer"),
    _item("nursery", "Asilo nido", "detraction", 0.19, 632.0, "L. 266/2005 art. 1 c. 335",
          "receipts; cap per child; not with the INPS nursery bonus for the same expense"),
    _item("transport_pass", "Abbonamenti trasporto pubblico", "detraction", 0.19, 250.0,
          "art. 15 c. 1 lett. i-decies TUIR", "the pass and the payment"),
    _item("caregiver", "Addetti all'assistenza personale (non autosufficienti)", "detraction", 0.19, 2100.0,
          "art. 15 c. 1 lett. i-septies TUIR", "receipts and a medical certificate; only with total income up to "
          "40,000 euro"),
    _item("school_fees", "Spese di istruzione (scuole)", "detraction", 0.19, 800.0, "art. 15 c. 1 lett. e-bis TUIR",
          "receipts; cap per student", years=(2024,)),
    _item("veterinary", "Spese veterinarie", "detraction", 0.19, 550.0, "art. 15 c. 1 lett. c-bis TUIR",
          "invoices; the cap includes the 129.11 euro franchise", years=(2024,), franchise=129.11),
    _item("tenant", "Detrazione inquilini abitazione principale", "detraction", None, None, "art. 16 TUIR",
          "registered contract: 300 euro up to 15,493.71 euro of income, 150 euro up to 30,987.41; young people "
          "20-31: 20% of the rent up to 2,000 euro (minimum 991.60)"),
    _item("renovation", "Recupero edilizio", "detraction", 0.50, 96000.0, "art. 16-bis TUIR; DL 63/2013 art. 16",
          "bank transfer for building works, invoices; 10 yearly instalments; cap per housing unit",
          years=(2024,)),
    _item("renovation_2025", "Recupero edilizio (50% main home owners, 36% other cases)", "detraction", 0.50,
          96000.0, "art. 16-bis TUIR; L. 207/2024 art. 1 c. 54-55", "bank transfer for building works, invoices; "
          "10 yearly instalments; 36% when it is not the owner's main home", years=(2025,)),
    _item("furniture", "Bonus mobili", "detraction", 0.50, 5000.0, "DL 63/2013 art. 16 c. 2",
          "only with a building renovation started in the year before or the same year; traceable payment"),
    _item("pension_fund", "Previdenza complementare", "deduction", 1.0, 5164.57,
          "art. 10 c. 1 lett. e-bis TUIR; D.Lgs. 252/2005 art. 8", "certificate of the pension fund"),
    _item("domestic_workers", "Contributi colf e badanti", "deduction", 1.0, 1549.37, "art. 10 c. 2 TUIR",
          "INPS payment slips (MAV / pagoPA)"),
    _item("donations_ets", "Erogazioni liberali agli ETS", "detraction", 0.30, 30000.0,
          "D.Lgs. 117/2017 art. 83", "traceable payment and the receipt of the organisation; 35% for ODV; or a "
          "deduction of up to 10% of the income (not both)"),
    _item("alimony", "Assegno periodico al coniuge", "deduction", 1.0, None, "art. 10 c. 1 lett. c TUIR",
          "court decision, payments; not the amounts for the children"),
    _item("disability", "Spese mediche e di assistenza per persone con disabilità", "deduction", 1.0, None,
          "art. 10 c. 1 lett. b TUIR", "receipts, certificate of the disability (L. 104/1992)"),
]
CHECKLIST = {year: Table("checklist", year, "TUIR art. 10, 15, 16, 16-bis and the laws cited per item", CHECKED,
                         {"items": [i for i in CHECKLIST_ITEMS if year in i["years"]]},
                         ("Items not listed for this year were not checked for it: say so instead of guessing.",))
             for year in (2024, 2025)}

# --------------------------------------------------------------------------- #
# IMU (unchanged since 2020)
# --------------------------------------------------------------------------- #

IMU_DATA = {
    "revaluation": 1.05,
    "multipliers": {"A": 160, "A/10": 80, "B": 140, "C/1": 55, "C/2": 160, "C/3": 140, "C/4": 140, "C/5": 140,
                    "C/6": 160, "C/7": 160, "D": 65, "D/5": 80},
    "land": {"revaluation": 1.25, "multiplier": 135},
    "base_rate": 0.0086, "max_rate": 0.0106, "main_home_luxury_rate": 0.005, "main_home_detraction": 200.0,
    "luxury": ("A/1", "A/8", "A/9"),
    "reductions": {"comodato": ("base", 0.5, "loan for use to a first-degree relative (c. 747 lett. c)"),
                   "unusable": ("base", 0.5, "unfit for use and not used (c. 747 lett. b)"),
                   "historic": ("base", 0.5, "historic or artistic building (c. 747 lett. a)"),
                   "concordato": ("tax", 0.75, "rented at an agreed rent, canone concordato (c. 760)")},
    "instalments": ("16 June (first half)", "16 December (balance)"),
}
IMU = {year: Table("imu", year, "L. 27 December 2019 n. 160, art. 1 c. 738-783", CHECKED, IMU_DATA,
                   ("The comune sets its rates each year: use the rate of the comune's resolution for that year "
                    "(Dipartimento delle Finanze, 'Delibere IMU').",))
       for year in range(2020, 2027)}

# --------------------------------------------------------------------------- #
# ISEE estimate (DPCM 159/2013)
# --------------------------------------------------------------------------- #

ISEE_BASE = {
    "scale": {1: 1.00, 2: 1.57, 3: 2.04, 4: 2.46, 5: 2.85}, "scale_extra_member": 0.35,
    "children_bonus": {3: 0.20, 4: 0.35, 5: 0.50}, "disabled_member": 0.50,
    "working_parents_minor_children": 0.20, "working_parents_child_under_3": 0.30,
    "rent_deduction": 7000.0, "rent_extra_per_child_over_2": 500.0,
    "employment_deduction": {"rate": 0.20, "cap": 3000.0}, "pension_deduction": {"rate": 0.20, "cap": 1000.0},
    "main_home_allowance": 52500.0, "main_home_extra_per_child_over_2": 2500.0, "main_home_excess_share": 2 / 3,
    "movable_allowance": 6000.0, "movable_extra_per_member": 2000.0, "movable_allowance_cap": 10000.0,
    "movable_extra_per_child_over_2": 1000.0, "assets_weight": 0.20,
    "government_bonds_excluded": 0.0,
}
ISEE = {
    2024: Table("isee", 2024, "DPCM 5 December 2013 n. 159 (art. 2-5, annex 1)", CHECKED, dict(ISEE_BASE),
                ("ISEE 2024 uses the incomes of 2022 and the assets at 31 December 2022.",)),
    2025: Table("isee", 2025, "DPCM 159/2013; L. 213/2023 art. 1 c. 183 (government bonds excluded up to 50,000 "
                "euro)", CHECKED, dict(ISEE_BASE, government_bonds_excluded=50000.0),
                ("ISEE 2025 uses the incomes of 2023 and the assets at 31 December 2023.",)),
}

# --------------------------------------------------------------------------- #
# Regime forfettario
# --------------------------------------------------------------------------- #

FORFETTARIO_COEFFICIENTS = {
    "food_industry": (0.40, "ATECO 10-11: food and drink industry"),
    "trade": (0.40, "ATECO 45, 46.2-46.9, 47.1-47.7, 47.9: wholesale and retail trade"),
    "street_food": (0.40, "ATECO 47.81: street trade of food and drink"),
    "street_other": (0.54, "ATECO 47.82-47.89: street trade of other goods"),
    "construction_real_estate": (0.86, "ATECO 41-43 and 68: construction and real estate"),
    "trade_intermediaries": (0.62, "ATECO 46.1: trade intermediaries"),
    "accommodation_food_services": (0.40, "ATECO 55-56: accommodation and food services"),
    "professional": (0.78, "ATECO 64-66, 69-75, 85, 86-88: professional, scientific, technical, health, education, "
                           "financial and insurance services"),
    "other": (0.67, "other economic activities"),
}
FORFETTARIO_BASE = {"revenue_limit": 85000.0, "immediate_exit": 100000.0, "tax_rate": 0.15, "startup_rate": 0.05,
                    "startup_years": 5, "coefficients": FORFETTARIO_COEFFICIENTS}
FORFETTARIO = {
    2023: Table("forfettario", 2023, "L. 190/2014 c. 54-89 as amended by L. 197/2022", CHECKED,
                dict(FORFETTARIO_BASE, employee_income_limit=30000.0)),
    2024: Table("forfettario", 2024, "L. 190/2014 c. 54-89 as amended by L. 197/2022", CHECKED,
                dict(FORFETTARIO_BASE, employee_income_limit=30000.0)),
    2025: Table("forfettario", 2025, "L. 190/2014 c. 54-89; L. 207/2024 (employee income limit 35,000 euro)",
                CHECKED, dict(FORFETTARIO_BASE, employee_income_limit=35000.0)),
    2026: Table("forfettario", 2026, "L. 190/2014 c. 54-89", CHECKED,
                dict(FORFETTARIO_BASE, employee_income_limit=None),
                ("The employee-income limit for 2026 is not in the table (not checked): verify it before relying "
                 "on the regime.",)),
}

# --------------------------------------------------------------------------- #
# Capital gains and stamp duty (unchanged since 1 July 2014)
# --------------------------------------------------------------------------- #

CAPITAL_GAINS_DATA = {
    "rate": 0.26, "government_bonds_rate": 0.125, "government_bonds_taxable_share": 0.4808,
    "loss_carry_years": 4,
    "regimes": {
        "amministrato": "the intermediary withholds the tax on each sale and carries the losses forward inside the "
                        "same account; nothing to declare; losses do not move to another bank automatically "
                        "(certificate of the losses when the account is closed)",
        "dichiarativo": "the taxpayer declares gains and losses in the Redditi PF return (quadro RT) and pays by F24; "
                        "gains and losses of different intermediaries offset each other",
        "gestito": "the manager taxes the yearly result of the managed portfolio; losses offset inside it",
    },
    "notes": ("Gains on funds and ETFs (OICR) are capital income (redditi di capitale): losses cannot offset them; "
              "losses on ETFs are redditi diversi and can offset other gains.",
              "Government bonds: Italian and white-list states, supranational bodies; the 12.5% rate is applied "
              "as 48.08% of the gain at 26%, so their losses count 48.08% too."),
}
CAPITAL_GAINS = {year: Table("capital_gains", year, "DL 66/2014 art. 3; D.Lgs. 461/1997; TUIR art. 67-68",
                             CHECKED, CAPITAL_GAINS_DATA) for year in range(2020, 2027)}

STAMP_DUTY_DATA = {"financial_products_rate": 0.002, "current_account_flat": 34.20,
                   "current_account_threshold": 5000.0, "ivafe_rate": 0.002, "ivafe_current_account": 34.20,
                   "company_cap": 14000.0}
STAMP_DUTY = {year: Table("stamp_duty", year, "DPR 642/1972, tariff art. 13 c. 2-bis and 2-ter; DL 201/2011 "
                          "art. 19 (IVAFE)", CHECKED, STAMP_DUTY_DATA,
                          ("Natural persons: the 34.20 euro on current accounts is due only when the average yearly "
                           "balance is above 5,000 euro; companies pay at most 14,000 euro on financial products.",))
              for year in range(2020, 2027)}

TABLES: dict[str, dict[int, Table]] = {"irpef": IRPEF, "checklist": CHECKLIST, "imu": IMU, "isee": ISEE,
                                       "forfettario": FORFETTARIO, "capital_gains": CAPITAL_GAINS,
                                       "stamp_duty": STAMP_DUTY}


def years(rule: str) -> list[int]:
    return sorted(TABLES.get(rule, {}))


def table(rule: str, year) -> Table:
    """The rule's table for that tax year; PersonalFinanceError (with the years available) when it is missing."""
    if rule not in TABLES:
        raise PersonalFinanceError(f"no tax rule {rule!r}: the tables are {', '.join(TABLES)}")
    try:
        year = int(year)
    except (TypeError, ValueError):
        raise PersonalFinanceError(f"give the tax year for {rule} (years in the table: "
                                   f"{', '.join(map(str, years(rule)))})") from None
    found = TABLES[rule].get(year)
    if found is None:
        available = ", ".join(map(str, years(rule)))
        raise PersonalFinanceError(
            f"CarlEgid has no {rule} table for tax year {year} (years in the table: {available}). It does not "
            f"apply another year's rules nor guess them: tell the user, and use a year in the table only if the "
            f"user asks for it.")
    return found


def overview() -> list[dict]:
    """Every rule with its years, source and check date (the `tables` action)."""
    rows = []
    for rule, by_year in TABLES.items():
        for year, entry in sorted(by_year.items()):
            rows.append({"rule": rule, "year": year, "source": entry.source, "checked": entry.checked})
    return rows
