"""
Training load: the acute:chronic workload ratio (ACWR) and the session load.

  session load       sRPE method (Foster 2001): minutes * session RPE (0-10), in arbitrary units; or any load the
                     device gives (Garmin "training load", TRIMP...), one number per day
  rolling ACWR       mean daily load of the last 7 days / mean daily load of the last 28 days (coupled: the acute
                     week is inside the chronic window, Gabbett 2016)
  EWMA ACWR          exponentially weighted averages with lambda = 2 / (N + 1), N = 7 and 28 (Williams et al. 2017),
                     seeded with the first day's load
  balance            the fitness-fatigue model of the training-load charts (Banister): acute (fatigue) and chronic
                     (fitness) loads as exponentially weighted averages over 7 and 42 days, started at 0, and their
                     balance chronic - acute (TSB, "form")
  Days without training count as 0. Less than 28 days of history: the ratio is reported but flagged "not enough
  history". The zones (0.8-1.3 "sweet spot", above 1.5 a spike) are the ones commonly cited: the evidence linking
  them to injuries is debated, so the text presents them as a signal, never as a prediction.

This module is the one load model of CarlEgid: the Fitness agent's fitness_calc acwr and the Garmin agent's training
status (engine/domains/everyday/garmin/analysis.py load_status, on the daily TRIMP of the watch's activities) both compute here.

Garmin: when the Garmin agent's store exists (engine.domains.everyday.garmin, imported optionally), garmin_daily_loads() reads the
daily Banister TRIMP it computes from the watch's activities; without it (or without data) the tool says so and asks
for the loads or a log.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

logger = logging.getLogger(__name__)

ACUTE_DAYS = 7
CHRONIC_DAYS = 28
FITNESS_DAYS = 42                 # the chronic (fitness) time constant of the fitness-fatigue balance
SWEET_SPOT = (0.8, 1.3)
SPIKE = 1.5


def session_load(minutes: float, rpe: float) -> float:
    if minutes < 0 or not 0 <= rpe <= 10:
        raise ValueError("minutes >= 0 and session RPE 0-10")
    return minutes * rpe


def daily_series(loads: dict[date, float], end: date | None = None) -> list[tuple[date, float]]:
    """Every day from the first load to `end` (default: the last load), missing days = 0."""
    if not loads:
        return []
    days = sorted(loads)
    start, last = days[0], end or days[-1]
    series = []
    current = start
    while current <= last:
        series.append((current, float(loads.get(current, 0.0))))
        current += timedelta(days=1)
    return series


def zone(ratio: float | None) -> str:
    if ratio is None:
        return "undefined (no chronic load)"
    if ratio < SWEET_SPOT[0]:
        return "below 0.8: load lower than usual (detraining or a recovery week)"
    if ratio <= SWEET_SPOT[1]:
        return "0.8-1.3: load in line with the usual"
    if ratio <= SPIKE:
        return "1.3-1.5: load rising faster than usual"
    return "above 1.5: a spike of load (consider a lighter session or a deload)"


def acwr(loads: dict[date, float], end: date | None = None) -> dict:
    """Rolling and EWMA ratios at `end` (default: the last day with a load)."""
    series = daily_series(loads, end)
    if not series:
        raise ValueError("no daily loads")
    values = [v for _, v in series]
    acute = sum(values[-ACUTE_DAYS:]) / ACUTE_DAYS
    chronic = sum(values[-CHRONIC_DAYS:]) / CHRONIC_DAYS
    rolling = acute / chronic if chronic > 0 else None
    la, lc = 2 / (ACUTE_DAYS + 1), 2 / (CHRONIC_DAYS + 1)
    ea = ec = values[0]
    for value in values[1:]:
        ea = la * value + (1 - la) * ea
        ec = lc * value + (1 - lc) * ec
    ewma = ea / ec if ec > 0 else None
    result = {"end": series[-1][0].isoformat(), "days": len(series),
              "acute_mean": round(acute, 1), "chronic_mean": round(chronic, 1),
              "rolling_acwr": None if rolling is None else round(rolling, 2),
              "ewma_acwr": None if ewma is None else round(ewma, 2),
              "zone": zone(rolling if rolling is not None else ewma),
              "note": "a signal of how this week compares with the last four, not an injury prediction"}
    if len(series) < CHRONIC_DAYS:
        result["warning"] = f"only {len(series)} days of history: the chronic load needs {CHRONIC_DAYS}"
    return result


def balance(loads: dict[date, float], end: date | None = None) -> dict:
    """
    The fitness-fatigue balance at `end`: acute (7-day) and chronic (42-day) exponentially weighted loads started at
    0 on the first day, and balance = chronic - acute (negative: more fatigue than fitness).
    """
    series = daily_series(loads, end)
    acute = chronic = 0.0
    ka, kc = 2 / (ACUTE_DAYS + 1), 2 / (FITNESS_DAYS + 1)
    for _, value in series:
        acute += ka * (value - acute)
        chronic += kc * (value - chronic)
    return {"acute": acute, "chronic": chronic, "balance": chronic - acute}


def _garmin_store(settings: Any):
    """The Garmin agent's local store, or None when the Garmin package is not part of this CarlEgid."""
    try:
        from engine.domains.everyday.garmin.tools import store_for
    except ImportError:
        return None
    return store_for(settings)


def garmin_daily_loads(settings: Any, days: int = 42, today: date | None = None) -> tuple[dict[date, float], str]:
    """
    ({date: load}, "") from the Garmin agent's store: the daily Banister TRIMP it computes from the heart-rate
    histogram of each activity (engine/domains/everyday/garmin/analysis.py daily_training); or ({}, why it is not available).
    """
    try:
        from engine.domains.everyday.garmin.analysis import daily_training
    except ImportError:
        return {}, "the Garmin agent's data store is not available in this CarlEgid"
    try:
        store = _garmin_store(settings)
        if store is None:
            return {}, "the Garmin agent's data store is not available in this CarlEgid"
        last = today or date.today()
        raw = daily_training(store, last - timedelta(days=max(int(days), 1) - 1), last)
    except Exception as exc:                      # the Garmin side failing never breaks the fitness tools
        logger.info("Garmin daily loads not read: %s", exc)
        return {}, f"the Garmin store could not be read: {exc}"
    loads = {}
    for key, value in raw.items():
        try:
            loads[date.fromisoformat(str(key)[:10])] = float(value[0] if isinstance(value, (tuple, list)) else value)
        except (TypeError, ValueError):
            continue
    if not any(loads.values()):
        return {}, "the Garmin store has no activities with heart rate in this period (import the watch first)"
    return loads, ""
