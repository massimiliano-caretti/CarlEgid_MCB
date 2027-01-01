"""
Household finance and Italian taxes, computed locally (the "finance" domain agent, engine/domains/professional/finance/tools.py).

  tables.py   VERSIONED tax tables: one entry per rule and tax year, with its legal source and the date it was
              checked. A computation asks for (rule, year); a year that is not in the table is REFUSED with the
              years available (never guessed, never "the closest year").
  taxes.py    IRPEF estimate (brackets, work / pension / self-employment detractions, the 2025 cap on detractions),
              730 / Redditi PF checklist, IMU, ISEE estimate, regime forfettario, capital gains and stamp duty
  loans.py    amortisation (French / Italian), early repayment, surroga comparison, TAEG (APR) solved by bisection
  invest.py   XIRR on dated cash flows, fee drag over the years, real (inflation-adjusted) values
  budget.py   movements from bank files (engine/formats/finance/bank) and bank CSV / XLSX exports with column profiles,
              spending categories, recurring payments, anomalies, monthly totals
  ledgers.py  plain-text accounting (hledger .journal / .ledger through hledger, .beancount through beancount) and
              GnuCash books (SQLite and XML, read with the standard library)
  rates.py    public statistics online: ECB exchange rates, Eurostat HICP for Italy (declared, no consent needed)

Every result carries NOTICE. Nothing here sends money: transfer files are only written by financial_files.
"""

from __future__ import annotations

NOTICE = "Technical calculation, not financial or tax advice."


class PersonalFinanceError(ValueError):
    """A request that cannot be computed (readable message for the model and the user)."""
