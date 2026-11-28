"""
Public statistics read online (anonymous requests, declared to the user through engine/domains/framework/online.py by
the tool before the call; no personal data is sent):

  ecb_rates      euro reference exchange rates of the European Central Bank (data-api.ecb.europa.eu, EXR dataflow,
                 daily series D.<CUR>.EUR.SP00.A): 1 EUR = rate units of the currency; for a day without a fixing
                 (weekend, TARGET holiday) the last fixing before it
  hicp_index     the monthly HICP price index of Italy from Eurostat (JSON-stat), for inflation-adjusted values;
                 dataset / item / unit come from the settings (personal_finance.hicp_*), since Eurostat rebases

TRANSPORT is replaced by the tests (no real network in tests).
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import httpx

from engine.domains.professional.finance import PersonalFinanceError

TRANSPORT: httpx.AsyncBaseTransport | None = None
ECB_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.{currency}.EUR.SP00.A"
EUROSTAT_URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}"
USER_AGENT = "CarlEgid personal finance (public statistics)"


def _client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}, transport=TRANSPORT,
                             follow_redirects=True)


def _day(value) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise PersonalFinanceError(f"dates are YYYY-MM-DD, not {value!r}") from None


async def ecb_rates(currency: str, start: str, end: str | None = None, timeout: float = 20.0) -> dict:
    """{currency, rates: [{date, rate}]} between start and end (one day: the last fixing on or before it)."""
    currency = str(currency or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise PersonalFinanceError("currency is a 3-letter ISO code (USD, GBP, CHF...)")
    first, last = _day(start), _day(end or start)
    single = end in (None, "", start)
    query_from = first - timedelta(days=10) if single else first
    async with _client(timeout) as client:
        response = await client.get(ECB_URL.format(currency=currency),
                                    params={"startPeriod": query_from.isoformat(), "endPeriod": last.isoformat(),
                                            "format": "csvdata"})
    if response.status_code == 404:
        raise PersonalFinanceError(f"the ECB has no reference rate for {currency} in that period")
    if response.status_code >= 400:
        raise PersonalFinanceError(f"ECB data service answered HTTP {response.status_code}")
    rows = [(r.get("TIME_PERIOD", ""), r.get("OBS_VALUE", "")) for r in csv.DictReader(io.StringIO(response.text))]
    rates = [{"date": d, "rate": float(v)} for d, v in rows if d and v not in ("", "NaN")]
    if single:
        rates = [r for r in rates if r["date"] <= last.isoformat()][-1:]
    if not rates:
        raise PersonalFinanceError(f"no ECB fixing for {currency} in that period")
    return {"currency": currency, "meaning": f"1 EUR = rate {currency}", "rates": rates,
            "source": "European Central Bank, euro foreign exchange reference rates"}


async def hicp_index(month_from: str, month_to: str, *, dataset: str, item: str, unit: str, geo: str = "IT",
                     timeout: float = 20.0) -> dict:
    """{index_from, index_to, series} of the monthly HICP between two months (YYYY-MM)."""
    for value in (month_from, month_to):
        if len(str(value)) != 7 or str(value)[4] != "-":
            raise PersonalFinanceError("months are YYYY-MM")
    params = {"format": "JSON", "lang": "EN", "geo": geo, "coicop": item, "unit": unit,
              "sinceTimePeriod": month_from, "untilTimePeriod": month_to}
    async with _client(timeout) as client:
        response = await client.get(EUROSTAT_URL.format(dataset=dataset), params=params)
    if response.status_code >= 400:
        raise PersonalFinanceError(f"Eurostat answered HTTP {response.status_code} for {dataset} {item} {unit}: "
                                   "give the index values (ISTAT FOI / NIC or HICP) yourself, or update the "
                                   "personal_finance.hicp_* settings")
    data = response.json()
    times = data.get("dimension", {}).get("time", {}).get("category", {}).get("index", {})
    values = data.get("value", {})
    series = [{"month": month, "index": float(values[str(position)])}
              for month, position in sorted(times.items(), key=lambda kv: kv[1]) if str(position) in values]
    found = {row["month"]: row["index"] for row in series}
    if month_from not in found or month_to not in found:
        raise PersonalFinanceError(f"Eurostat has no {dataset} value for {month_from if month_from not in found else month_to}"
                                   " (not published yet?)")
    return {"index_from": found[month_from], "index_to": found[month_to], "series": series,
            "source": f"Eurostat {dataset} ({item}, {unit}, {geo})"}
