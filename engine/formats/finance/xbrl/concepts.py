"""Concepts as readable lines, the values of each period, ratios and consistency checks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation

from engine.formats.finance.common import fmt_amount

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.finance.xbrl.model import Context, Fact, Instance


# --------------------------------------------------------------------------- #
# Concepts -> readable lines
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Line:
    key: str
    label: str
    italian: str
    statement: str                     # "BS" balance sheet (instants) | "IS" income statement (durations)
    patterns: tuple[str, ...]


# Ordered by statement. Italian names are those of the itcc-ci taxonomy (the PCI 2011-2018 versions) as far as
# known here; the patterns also accept the variants with the parent heading prepended.
LINES: tuple[Line, ...] = (
    Line("fixed_assets", "Fixed (non-current) assets", "Totale immobilizzazioni", "BS",
         (r"^(Immobilizzazioni)?TotaleImmobilizzazioni$", r"^NoncurrentAssets$", r"^AssetsNoncurrent$")),
    Line("inventories", "Inventories", "Rimanenze", "BS",
         (r"^(AttivoCircolante)?Rimanenze(TotaleRimanenze)?$", r"^TotaleRimanenze$", r"^Inventories$",
          r"^InventoryNet$")),
    Line("receivables", "Receivables (current assets)", "Crediti dell'attivo circolante", "BS",
         (r"^AttivoCircolanteCrediti(TotaleCrediti)?$", r"^(AttivoCircolante)?TotaleCrediti$",
          r"^TradeAndOtherCurrentReceivables$", r"^AccountsReceivableNetCurrent$")),
    Line("receivables_short", "Receivables due within one year", "Crediti esigibili entro l'esercizio successivo",
         "BS", (r"^(AttivoCircolante)?Crediti(TotaleCrediti)?EsigibiliEntroEsercizioSuccessivo$",)),
    Line("cash", "Cash and cash equivalents", "Disponibilita' liquide", "BS",
         (r"^(AttivoCircolante)?DisponibilitaLiquide(TotaleDisponibilitaLiquide)?$", r"^TotaleDisponibilitaLiquide$",
          r"^CashAndCashEquivalents$", r"^CashAndCashEquivalentsAtCarryingValue$", r"^Cash$")),
    Line("current_assets", "Current assets", "Totale attivo circolante", "BS",
         (r"^(AttivoCircolante)?TotaleAttivoCircolante$", r"^CurrentAssets$", r"^AssetsCurrent$")),
    Line("total_assets", "Total assets", "Totale attivo", "BS", (r"^TotaleAttivo$", r"^Assets$")),
    Line("share_capital", "Share capital", "Capitale", "BS",
         (r"^PatrimonioNettoCapitale$", r"^IssuedCapital$", r"^CommonStockValue$")),
    Line("year_result_in_equity", "Profit (loss) for the year, in equity", "Utile (perdita) dell'esercizio (PN)",
         "BS", (r"^PatrimonioNettoUtilePerditaEsercizio$",)),
    Line("equity", "Total equity", "Totale patrimonio netto", "BS",
         (r"^(PatrimonioNetto)?TotalePatrimonioNetto$", r"^Equity$", r"^StockholdersEquity$",
          r"^StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest$")),
    Line("provisions", "Provisions for risks and charges", "Totale fondi per rischi e oneri", "BS",
         (r"^(FondiRischiOneri)?TotaleFondiRischiOneri$", r"^Provisions$")),
    Line("severance", "Employee severance indemnity (TFR)", "Trattamento di fine rapporto", "BS",
         (r"^TrattamentoFineRapportoLavoroSubordinato$",)),
    Line("debts", "Total debts", "Totale debiti", "BS", (r"^(Debiti)?TotaleDebiti$",)),
    Line("current_liabilities", "Current liabilities", "Debiti esigibili entro l'esercizio successivo", "BS",
         (r"^Debiti(TotaleDebiti)?EsigibiliEntroEsercizioSuccessivo$", r"^CurrentLiabilities$",
          r"^LiabilitiesCurrent$")),
    Line("total_liabilities", "Total liabilities", "Passivita'", "BS", (r"^Liabilities$",)),
    Line("total_equity_and_liabilities", "Total equity and liabilities", "Totale passivo", "BS",
         (r"^TotalePassivo$", r"^EquityAndLiabilities$", r"^LiabilitiesAndStockholdersEquity$")),
    Line("revenue", "Revenue from sales and services", "Ricavi delle vendite e delle prestazioni", "IS",
         (r"^(ValoreProduzione)?RicaviVenditePrestazioni$", r"^Revenue$", r"^RevenueFromContractsWithCustomers$",
          r"^Revenues$", r"^RevenueFromContractWithCustomerExcludingAssessedTax$", r"^SalesRevenueNet$",
          r"^TurnoverRevenue$")),
    Line("production_value", "Value of production", "Totale valore della produzione", "IS",
         (r"^(ValoreProduzione)?TotaleValoreProduzione$",)),
    Line("personnel_costs", "Personnel costs", "Totale costi per il personale", "IS",
         (r"^(CostiProduzione)?(CostiPersonale)?TotaleCostiPersonale$", r"^EmployeeBenefitsExpense$")),
    Line("depreciation", "Depreciation, amortisation and write-downs", "Totale ammortamenti e svalutazioni", "IS",
         (r"^(CostiProduzione)?(AmmortamentiSvalutazioni)?TotaleAmmortamentiSvalutazioni$",
          r"^DepreciationAndAmortisationExpense$",
          r"^DepreciationAmortisationAndImpairmentLossReversalOfImpairmentLossRecognisedInProfitOrLoss$",
          r"^DepreciationDepletionAndAmortization$", r"^DepreciationAndAmortization$")),
    Line("production_costs", "Costs of production", "Totale costi della produzione", "IS",
         (r"^(CostiProduzione)?TotaleCostiProduzione$",)),
    Line("operating_result", "Operating result (EBIT)", "Differenza tra valore e costi della produzione", "IS",
         (r"^DifferenzaValoreCostiProduzione$", r"^ProfitLossFromOperatingActivities$", r"^OperatingIncomeLoss$",
          r"^OperatingProfitLoss$")),
    Line("interest_expense", "Interest and other financial charges", "Interessi e altri oneri finanziari", "IS",
         (r"TotaleInteressiAltriOneriFinanziari$", r"^(ProventiOneriFinanziari)?InteressiAltriOneriFinanziari$",
          r"^FinanceCosts$", r"^InterestExpense$")),
    Line("financial_result", "Financial income and charges", "Totale proventi e oneri finanziari", "IS",
         (r"^(ProventiOneriFinanziari)?TotaleProventiOneriFinanziari\w*$", r"^FinanceIncomeCost$")),
    Line("pretax", "Result before taxes", "Risultato prima delle imposte", "IS",
         (r"^RisultatoPrimaImposte$", r"^ProfitLossBeforeTax$",
          r"^IncomeLossFromContinuingOperationsBeforeIncomeTaxes\w*$")),
    Line("taxes", "Income taxes", "Imposte sul reddito dell'esercizio", "IS",
         (r"TotaleImposteRedditoEsercizio\w*$", r"^ImposteRedditoEsercizio\w*Totale\w*$",
          r"^IncomeTaxExpenseContinuingOperations$", r"^IncomeTaxExpenseBenefit$")),
    Line("net_income", "Profit (loss) for the year", "Utile (perdita) dell'esercizio", "IS",
         (r"^UtilePerditaEsercizio$", r"^ProfitLoss$", r"^NetIncomeLoss$")),
)
LINE_BY_KEY = {line.key: line for line in LINES}
COMPILED = tuple((line, tuple(re.compile(p) for p in line.patterns)) for line in LINES)

# Company data facts (text) shown on top
COMPANY_FACTS = (
    (r"^DatiAnagraficiDenominazione$|^NameOfReportingEntityOrOtherMeansOfIdentification$|^EntityRegistrantName$|"
     r"^EntityCurrentLegalOrRegisteredName$", "Company"),
    (r"^DatiAnagraficiCodiceFiscale$|^DatiAnagraficiPartitaIva$|^EntityCentralIndexKey$", "Tax / registration id"),
    (r"^DatiAnagraficiSede$|^DomicileOfEntity$|^AddressOfRegisteredOfficeOfEntity$", "Registered office"),
    (r"^DatiAnagraficiFormaGiuridica$|^LegalFormOfEntity$", "Legal form"),
    (r"^DatiAnagraficiNumeroRea$|^DatiAnagrafici\w*Rea\w*$", "REA number"),
    (r"^DatiAnagraficiSettoreAttivitaPrevalenteAteco$|^DescriptionOfNatureOfEntitysOperationsAndPrincipalActivities$",
     "Main activity"),
    (r"^LevelOfRoundingUsedInFinancialStatements$", "Rounding"),
)


def split_name(name: str) -> str:
    """CamelCase concept name -> words (AttivoCircolanteTotaleCrediti -> Attivo Circolante Totale Crediti)."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return words.replace("_", " ")


def line_of(concept: str) -> tuple[Line | None, int]:
    """The readable line of a concept (and the rank of the pattern matched: lower = better), (None, 99) if none."""
    name = concept.rsplit(":", 1)[-1]
    for line, patterns in COMPILED:
        for rank, pattern in enumerate(patterns):
            if pattern.search(name):
                return line, rank
    return None, 99


def readable(concept: str) -> str:
    line, _ = line_of(concept)
    words = split_name(concept.rsplit(":", 1)[-1])
    return f"{line.label} ({words})" if line else words


# --------------------------------------------------------------------------- #
# Periods and values
# --------------------------------------------------------------------------- #

def _plain(instance: Instance, fact: Fact) -> Context | None:
    """The context of a fact when it has no dimensions (the face of the statements), else None."""
    context = instance.contexts.get(fact.context_ref)
    return context if context is not None and not context.dims else None


def period_ends(instance: Instance) -> list[str]:
    """The period end dates holding facts without dimensions, newest first."""
    ends = {context.period_end for fact in instance.facts if fact.numeric and fact.value is not None
            and (context := _plain(instance, fact)) is not None and context.period_end}
    return sorted(ends, reverse=True)


def key_values(instance: Instance, end: str) -> dict[str, tuple[Decimal, Fact]]:
    """canonical key -> (value, fact) at a period end: instants for the balance sheet, durations for the rest."""
    best: dict[str, tuple[tuple, Decimal, Fact]] = {}
    for fact in instance.facts:
        if not fact.numeric or fact.value is None:
            continue
        context = _plain(instance, fact)
        if context is None or context.period_end != end:
            continue
        line, rank = line_of(fact.concept)
        if line is None:
            continue
        wanted_instant = line.statement == "BS"
        period_penalty = 0 if context.is_instant == wanted_instant else 1
        score = (period_penalty, rank, context.start, fact.order)    # earlier start = the longer period first
        if line.key not in best or score < best[line.key][0]:
            best[line.key] = (score, fact.value, fact)
    values = {key: (value, fact) for key, (_, value, fact) in best.items()}
    if "total_liabilities" not in values and "total_equity_and_liabilities" in values and "equity" in values:
        derived = values["total_equity_and_liabilities"][0] - values["equity"][0]
        values["total_liabilities"] = (derived, values["equity"][1])
    return values


# --------------------------------------------------------------------------- #
# Ratios and checks
# --------------------------------------------------------------------------- #

RATIOS: tuple[tuple[str, str, str, str, bool], ...] = (
    # name, formula in words, numerator key, denominator key, percent?
    ("Current ratio", "current assets / current liabilities", "current_assets", "current_liabilities", False),
    ("Quick ratio", "(current assets - inventories) / current liabilities", "quick_assets", "current_liabilities",
     False),
    ("Equity ratio", "equity / total assets", "equity", "total_assets", True),
    ("Debt to equity", "total liabilities / equity", "total_liabilities", "equity", False),
    ("ROE", "net income / equity", "net_income", "equity", True),
    ("ROA", "net income / total assets", "net_income", "total_assets", True),
    ("ROS (operating margin)", "operating result / revenue", "operating_result", "revenue", True),
    ("Net margin", "net income / revenue", "net_income", "revenue", True),
    ("EBITDA margin", "(operating result + depreciation) / revenue", "ebitda", "revenue", True),
    ("Asset turnover", "revenue / total assets", "revenue", "total_assets", False),
    ("Interest coverage", "operating result / interest charges", "operating_result", "interest_expense", False),
    ("Tax rate", "income taxes / result before taxes", "taxes", "pretax", True),
)
DERIVED_LABELS = {"quick_assets": "current assets - inventories", "ebitda": "operating result + depreciation"}


def ratios(values: dict[str, tuple[Decimal, Fact]], currency: str = "") -> list[tuple[str, str]]:
    """(name, "formula = numbers = result") for each ratio whose inputs are present."""
    numbers = {key: value for key, (value, _) in values.items()}
    if "current_assets" in numbers:
        numbers["quick_assets"] = numbers["current_assets"] - numbers.get("inventories", Decimal(0))
    if "operating_result" in numbers and "depreciation" in numbers:
        numbers["ebitda"] = numbers["operating_result"] + abs(numbers["depreciation"])
    if "interest_expense" in numbers:
        numbers["interest_expense"] = abs(numbers["interest_expense"])
    result = []
    for name, formula, top, bottom, percent in RATIOS:
        if top not in numbers or bottom not in numbers:
            continue
        try:
            value = numbers[top] / numbers[bottom]
        except (DivisionByZero, InvalidOperation, ZeroDivisionError):
            result.append((name, f"{formula}: denominator is zero"))
            continue
        shown = f"{value * 100:.1f}%" if percent else f"{value:.2f}"
        result.append((name, f"{formula} = {fmt_amount(numbers[top], currency)} / "
                             f"{fmt_amount(numbers[bottom], currency)} = {shown}"))
    if "ebitda" in numbers:
        result.append(("EBITDA", f"operating result + depreciation = {fmt_amount(numbers['operating_result'], currency)}"
                                 f" + {fmt_amount(abs(numbers['depreciation']), currency)} = "
                                 f"{fmt_amount(numbers['ebitda'], currency)}"))
    return result


def checks(values: dict[str, tuple[Decimal, Fact]], currency: str = "") -> list[str]:
    """Arithmetic checks between the main lines of one period (rounding tolerance from the decimals)."""
    found = []

    def compare(label: str, left_key: str, right: Decimal, right_text: str, facts: list[Fact]) -> None:
        left = values[left_key][0]
        tolerance = max(f.tolerance() for f in facts)
        status = "OK" if abs(left - right) <= tolerance else "MISMATCH"
        found.append(f"{status}: {label}: {fmt_amount(left, currency)} vs {right_text} = {fmt_amount(right, currency)}"
                     + ("" if status == "OK" else f" (difference {fmt_amount(left - right, currency)})"))

    if "total_assets" in values and "total_equity_and_liabilities" in values:
        compare("total assets = total equity and liabilities", "total_assets",
                values["total_equity_and_liabilities"][0], "total equity and liabilities",
                [values["total_assets"][1], values["total_equity_and_liabilities"][1]])
    elif "total_assets" in values and "equity" in values and "total_liabilities" in values:
        compare("total assets = equity + liabilities", "total_assets",
                values["equity"][0] + values["total_liabilities"][0], "equity + liabilities",
                [values["total_assets"][1], values["equity"][1], values["total_liabilities"][1]])
    if "net_income" in values and "year_result_in_equity" in values:
        compare("profit of the income statement = profit shown in equity", "net_income",
                values["year_result_in_equity"][0], "profit in equity",
                [values["net_income"][1], values["year_result_in_equity"][1]])
    if all(k in values for k in ("operating_result", "production_value", "production_costs")):
        compare("operating result = value of production - costs of production", "operating_result",
                values["production_value"][0] - abs(values["production_costs"][0]), "value - costs",
                [values["operating_result"][1], values["production_value"][1], values["production_costs"][1]])
    if all(k in values for k in ("net_income", "pretax", "taxes")):
        compare("net income = result before taxes - taxes", "net_income",
                values["pretax"][0] - values["taxes"][0], "before taxes - taxes",
                [values["net_income"][1], values["pretax"][1], values["taxes"][1]])
    return found
