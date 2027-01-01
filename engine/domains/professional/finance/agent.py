"""
The "finance" domain agent: personal finance and Italian household taxes (engine/domains/professional/finance, the tools in
engine/domains/professional/finance/tools.py), on top of the readers of engine/formats/finance (bank and accounting files) and
engine/formats/fiscal (FatturaPA, F24, AdE files).

It plans with the user's own data: budget and spending categories from bank files and exports, recurring payments and
anomalies; loans and mortgages (French / Italian amortisation, early repayment, surroga, TAEG); savings and
investments (XIRR, fee drag, inflation-adjusted values, capital-gains tax 26% / 12.5%, stamp duty); household taxes
(IRPEF estimate, 730 / Redditi PF checklist, IMU, ISEE estimate, regime forfettario) from VERSIONED tables that name
the tax year, the source and the check date, refusing a year they do not hold. Every number is computed by a tool;
every result says "Technical calculation, not financial or tax advice."; nothing sends money (financial_files only
writes pain.001 files). Owner only; financial data mark the chat as sensitive (engine/security/privacy/sensitive.py).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency, OnlineService
from engine.domains.professional.finance.tools import (FinBudgetTool, FinInvestTool, FinLedgerTool, FinLoanTool,
                                                 FinRatesTool, FinTaxTool)

PUBLIC = "Public statistics, anonymous request: only the currency / period asked is sent."
SERVICES = {
    "ecb": OnlineService("ecb", "ECB exchange rates (online)", "euro foreign exchange reference rates",
                         consent=False, note=PUBLIC),
    "eurostat": OnlineService("eurostat", "Eurostat HICP (online)", "monthly price index of Italy for "
                              "inflation-adjusted values", consent=False, note=PUBLIC),
}


def _pip(module: str) -> dict:
    return {"any": f"python -m pip install {module}   (in CarlEgid's engine environment)"}


AGENT = load_agent(
    Path(__file__).with_name("finance.md"),
    agent_tools=(FinBudgetTool, FinLoanTool, FinInvestTool, FinTaxTool, FinLedgerTool, FinRatesTool),
    dependencies=(
        Dependency("hledger", "hledger", PROGRAM, "hledger", "balances of plain-text journals (.journal / .ledger)",
                   "GPL-3.0-or-later", {"linux": "sudo apt install hledger", "windows": "winget install "
                                        "simonmichael.hledger", "macos": "brew install hledger"},
                   url="https://hledger.org"),
        Dependency("beancount", "beancount", ENGINE, "beancount", "balances of beancount ledgers", "GPL-2.0-only",
                   _pip("beancount"), url="https://github.com/beancount/beancount"),
        Dependency("numpy_financial", "numpy-financial", ENGINE, "numpy_financial",
                   "independent check of the loan instalments", "BSD-3-Clause", _pip("numpy-financial"),
                   url="https://numpy.org/numpy-financial/"),
        Dependency("openpyxl", "openpyxl", ENGINE, "openpyxl", "bank exports in .xlsx", "MIT", _pip("openpyxl"),
                   url="https://openpyxl.readthedocs.io"),
    ),
    online=tuple(SERVICES.values()),
)
