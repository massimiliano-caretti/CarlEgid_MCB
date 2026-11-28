"""
Everything the Garmin agent reports is computed here from the local store (store.py); the model only explains it.

  periods        "today", "yesterday", "last_night", "this_week", "last_week", "this_month", "last_month",
                 "7d" / "30d" / "90d" / "365d", "2026-09", "2026-09-01..2026-09-30"
  summaries      per metric: n, mean, median, min, max, standard deviation, the trend (least-squares slope per
                 week) and the change between the first and the second half of the period
  compare        two periods side by side (difference and %)
  day_view       one day against the user's own baseline (the median of the 28 days before)
  alerts         observations, never a diagnosis: resting heart rate above the baseline for 3 days, HRV below it,
                 short sleep, high stress, low Body Battery. Thresholds are RELATIVE to the user's own history
                 (median and median absolute deviation of the baseline window) and need BASELINE_MIN_DAYS days of
                 data before saying anything
  correlations   Pearson and Spearman with the two-sided p-value (Student's t), optional lag in days, between any
                 daily metrics plus derived series: workday (Mon-Fri), calendar_hours (local calendar events),
                 training_load (Banister TRIMP per day), training_minutes
  training       heart-rate zones (% of max HR, or of the heart-rate reserve), time in zones from each activity's
                 histogram, Banister TRIMP, acute (7 days) / chronic (42 days) load as exponentially weighted
                 averages, their balance (TSB) and the 7:28 acute:chronic ratio, personal records, strength volume
                 and the estimated 1RM (Epley: weight x (1 + reps / 30))

Max heart rate: garmin.max_hr when set; else the watch's profile; else the highest heart rate of the last year's
activities; else Tanaka's 208 - 0.7 x age (an ESTIMATE, said so). Resting heart rate: the median of the last 14 days'
values. The formulas are the Fitness agent's, shared: the maximum heart rate estimate and the zones
(engine/domains/everyday/fitness/body.py), the acute:chronic ratio and the fitness-fatigue balance (engine/domains/everyday/fitness/load.py); this
module supplies the user's own data (the daily TRIMP of the watch's activities).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median

from engine.domains.everyday.fitness import body as fitness_body
from engine.domains.everyday.fitness import load as fitness_load
from engine.domains.everyday.garmin.store import DAILY_UNITS, HRV_STATUS_NAMES, GarminStore, day_of, to_ts

BASELINE_DAYS = 28
BASELINE_MIN_DAYS = 7
ALERT_DAYS = 3
# Zones 1-5 as fractions of max HR (or of the HR reserve): the Fitness agent's table, Garmin's defaults too
ZONE_BOUNDS = tuple(zone[2] for zone in fitness_body.ZONES) + (fitness_body.ZONES[-1][3],)
ACUTE_DAYS, CHRONIC_DAYS = fitness_load.ACUTE_DAYS, fitness_load.FITNESS_DAYS


# --------------------------------------------------------------------------- #
# Periods and statistics
# --------------------------------------------------------------------------- #

def parse_period(text: str | None, today: date) -> tuple[date, date, str]:
    """(first day, last day, label); ValueError when not understood."""
    raw = str(text or "7d").strip().lower().replace(" ", "_")
    month_start = today.replace(day=1)
    if raw in ("today", "oggi"):
        return today, today, "today"
    if raw in ("last_night", "stanotte"):
        return today, today, "last night (the sleep that ended today)"
    if raw in ("yesterday", "ieri"):
        return today - timedelta(days=1), today - timedelta(days=1), "yesterday"
    if raw in ("this_week", "week"):
        return today - timedelta(days=today.weekday()), today, "this week"
    if raw == "last_week":
        monday = today - timedelta(days=today.weekday() + 7)
        return monday, monday + timedelta(days=6), "last week"
    if raw in ("this_month", "month"):
        return month_start, today, "this month"
    if raw == "last_month":
        last = month_start - timedelta(days=1)
        return last.replace(day=1), last, "last month"
    match = re.fullmatch(r"(?:last_)?(\d{1,3})_?(d|days|w|weeks|m|months)", raw)
    if match:
        count = int(match.group(1))
        days = count * {"d": 1, "w": 7, "m": 30}[match.group(2)[0]]
        return today - timedelta(days=days - 1), today, f"last {days} days"
    if re.fullmatch(r"\d{4}-\d{2}", raw):
        first = date.fromisoformat(raw + "-01")
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        return first, nxt - timedelta(days=1), raw
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:\.\.|_to_|/)(\d{4}-\d{2}-\d{2})", raw)
    if match:
        first, last = sorted((date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))))
        return first, last, f"{first}..{last}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        day = date.fromisoformat(raw)
        return day, day, raw
    raise ValueError(f"period {text!r} not understood (today, yesterday, this_week, last_month, 30d, 2026-09, "
                     "2026-09-01..2026-09-30)")


@dataclass
class Summary:
    metric: str
    n: int
    mean: float | None = None
    median: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    sd: float | None = None
    slope_per_week: float | None = None
    first_half: float | None = None
    second_half: float | None = None

    def text(self) -> str:
        unit = DAILY_UNITS.get(self.metric, "")
        if not self.n:
            return f"{self.metric}: no data"
        if self.metric == "hrv_status":
            return f"{self.metric}: n={self.n}, last values as status names"
        parts = [f"{self.metric} ({unit})" if unit else self.metric, f"n={self.n}", f"mean {self.mean:.1f}",
                 f"median {self.median:.1f}", f"min {self.minimum:g}", f"max {self.maximum:g}"]
        if self.sd is not None:
            parts.append(f"sd {self.sd:.1f}")
        if self.slope_per_week is not None:
            parts.append(f"trend {self.slope_per_week:+.2f}/week")
        if self.first_half is not None and self.second_half is not None:
            parts.append(f"first half {self.first_half:.1f} -> second half {self.second_half:.1f}")
        return ", ".join(parts)


def summarise(metric: str, series: dict[str, float]) -> Summary:
    days = sorted(series)
    values = [series[d] for d in days]
    if not values:
        return Summary(metric, 0)
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else None
    result = Summary(metric, len(values), mean, median(values), min(values), max(values), sd)
    if len(values) >= 4:
        origin = date.fromisoformat(days[0])
        xs = [(date.fromisoformat(d) - origin).days for d in days]
        mx = sum(xs) / len(xs)
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx:
            result.slope_per_week = 7 * sum((x - mx) * (v - mean) for x, v in zip(xs, values)) / sxx
        half = len(values) // 2
        result.first_half = sum(values[:half]) / half
        result.second_half = sum(values[half:]) / (len(values) - half)
    return result


def _mad(values: list[float]) -> float:
    centre = median(values)
    return median(abs(v - centre) for v in values)


def _iso(day: date) -> str:
    return day.isoformat()


def day_start(day: date, store: GarminStore) -> int:
    """Unix time of the local midnight that starts `day`."""
    return to_ts(datetime.combine(day, time.min, tzinfo=store.zone))


def series(store: GarminStore, metric: str, first: date, last: date) -> dict[str, float]:
    """A daily metric, or a derived series (workday, training_load, training_minutes; calendar_hours is added by
    the tool, which can read the calendar)."""
    if metric == "workday":
        return {_iso(first + timedelta(days=i)): float((first + timedelta(days=i)).weekday() < 5)
                for i in range((last - first).days + 1)}
    if metric in ("training_load", "training_minutes"):
        loads = daily_training(store, first, last)
        return {day: values[0 if metric == "training_load" else 1] for day, values in loads.items()}
    return store.daily(metric, _iso(first), _iso(last))


# --------------------------------------------------------------------------- #
# Dashboard, comparison, one day
# --------------------------------------------------------------------------- #

DASHBOARD_METRICS = ("sleep_total_min", "sleep_score", "resting_hr", "hrv_last_night", "stress_avg",
                     "body_battery_max", "steps")


def dashboard(store: GarminStore, first: date, last: date, metrics: tuple[str, ...] = DASHBOARD_METRICS) -> dict:
    summaries = {m: summarise(m, series(store, m, first, last)) for m in metrics}
    statuses = store.daily("hrv_status", _iso(first), _iso(last))
    counts = {}
    for code in statuses.values():
        name = HRV_STATUS_NAMES.get(int(code), str(code))
        counts[name] = counts.get(name, 0) + 1
    return {"summaries": summaries, "hrv_status_days": counts}


def compare(store: GarminStore, metrics: list[str], a: tuple[date, date], b: tuple[date, date]) -> list[dict]:
    rows = []
    for metric in metrics:
        first, second = (summarise(metric, series(store, metric, *period)) for period in (a, b))
        change = pct = None
        if first.mean is not None and second.mean is not None:
            change = first.mean - second.mean
            pct = change / second.mean * 100 if second.mean else None
        rows.append({"metric": metric, "a": first, "b": second, "change": change, "pct": pct})
    return rows


def baseline(store: GarminStore, metric: str, before: date, days: int = BASELINE_DAYS) -> tuple[float, float, int] | None:
    """(median, MAD, n) of the `days` days before `before`; None with fewer than BASELINE_MIN_DAYS values."""
    values = list(store.daily(metric, _iso(before - timedelta(days=days)), _iso(before - timedelta(days=1))).values())
    if len(values) < BASELINE_MIN_DAYS:
        return None
    return median(values), _mad(values), len(values)


def day_view(store: GarminStore, day: date) -> list[dict]:
    """Every value of the day with the user's baseline next to it (and the previous day's training)."""
    rows = []
    for metric, (value, source, derived) in sorted(store.daily_sources(_iso(day)).items()):
        if metric.startswith(("steps_", "distance_")):
            continue
        base = baseline(store, metric, day)
        rows.append({"metric": metric, "value": value, "source": source + (" (computed from samples)" if derived else ""),
                     "baseline": base[0] if base else None, "baseline_n": base[2] if base else 0})
    return rows


# --------------------------------------------------------------------------- #
# Alerts
# --------------------------------------------------------------------------- #

def alerts(store: GarminStore, today: date) -> list[dict]:
    """
    Observations over the last ALERT_DAYS days against the baseline window before them. Each alert: kind, text,
    numbers. Nothing is said without BASELINE_MIN_DAYS of baseline.
    """
    found = []
    window_start = today - timedelta(days=ALERT_DAYS - 1)

    def recent(metric: str) -> list[float]:
        return list(store.daily(metric, _iso(window_start), _iso(today)).values())

    def check(metric: str, direction: int, floor: float, kind: str, text: str) -> None:
        values = recent(metric)
        base = baseline(store, metric, window_start)
        if base is None or len(values) < ALERT_DAYS:
            return
        centre, mad, n = base
        margin = max(2 * 1.4826 * mad, floor * abs(centre))
        if all((v - centre) * direction > margin for v in values):
            found.append({"kind": kind, "text": text.format(days=ALERT_DAYS), "values": values,
                          "baseline": centre, "margin": round(margin, 1), "baseline_days": n})

    check("resting_hr", +1, 0.05, "resting_hr_up", "resting heart rate above your usual level for {days} days")
    check("hrv_last_night", -1, 0.10, "hrv_low", "overnight HRV below your usual range for {days} nights")
    check("stress_avg", +1, 0.15, "stress_high", "average stress above your usual level for {days} days")
    check("sleep_total_min", -1, 0.15, "sleep_short", "sleep shorter than usual for {days} nights")
    statuses = recent("hrv_status")
    if len(statuses) >= 2 and sum(1 for s in statuses if HRV_STATUS_NAMES.get(int(s)) in ("low", "poor")) >= 2:
        found.append({"kind": "hrv_status_low", "text": "the watch rated HRV 'low' or 'poor' on most recent nights",
                      "values": [HRV_STATUS_NAMES.get(int(s)) for s in statuses]})
    battery = store.daily("body_battery_max", _iso(today), _iso(today))
    base = baseline(store, "body_battery_max", today)
    if battery and base is not None and battery[_iso(today)] < base[0] - max(2 * 1.4826 * base[1], 15):
        found.append({"kind": "body_battery_low", "text": "Body Battery today well below your usual morning level",
                      "values": [battery[_iso(today)]], "baseline": base[0]})
    kinds = {a["kind"] for a in found}
    if {"resting_hr_up"} & kinds and kinds & {"hrv_low", "hrv_status_low"}:
        found.append({"kind": "recovery", "text": "resting heart rate up AND HRV down together: often a sign the body "
                      "needs recovery (training, illness, stress, alcohol, poor sleep). Maybe an easy or rest day."})
    return found


ALERT_FOOTER = ("These are observations of your own data against your usual values, not a diagnosis. If you feel "
                "unwell, or the change persists, talk to a doctor.")


# --------------------------------------------------------------------------- #
# Correlations
# --------------------------------------------------------------------------- #

def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction of the incomplete beta function (Numerical Recipes, modified Lentz)."""
    tiny, qab, qap, qam = 1e-300, a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c if abs(1 + aa / c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c if abs(1 + aa / c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1) < 3e-14:
            break
    return h


def incomplete_beta(a: float, b: float, x: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def p_value(r: float, n: int) -> float | None:
    """Two-sided p-value of a correlation coefficient (Student's t with n - 2 degrees of freedom)."""
    if n < 3:
        return None
    if abs(r) >= 1:
        return 0.0
    df = n - 2
    t = r * math.sqrt(df / (1 - r * r))
    return incomplete_beta(df / 2, 0.5, df / (df + t * t))


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if not sxx or not syy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def correlate(a: dict[str, float], b: dict[str, float], lag: int = 0) -> dict:
    """b shifted by `lag` days (b of day d + lag against a of day d): r, rho, p-values, n."""
    pairs = []
    for day, x in a.items():
        other = _iso(date.fromisoformat(day) + timedelta(days=lag))
        if other in b:
            pairs.append((x, b[other]))
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    r = pearson(xs, ys)
    rho = pearson(_ranks(xs), _ranks(ys)) if len(xs) >= 3 else None
    return {"n": len(pairs), "pearson": r, "pearson_p": p_value(r, len(pairs)) if r is not None else None,
            "spearman": rho, "spearman_p": p_value(rho, len(pairs)) if rho is not None else None, "lag": lag}


# --------------------------------------------------------------------------- #
# Training
# --------------------------------------------------------------------------- #

def heart_limits(store: GarminStore, today: date, configured_max: float = 0, configured_rest: float = 0) -> dict:
    """{max_hr, max_source, rest_hr, rest_source, gender} with where each value comes from."""
    profile = store.get_meta("profile", {}) or {}
    result = {"gender": profile.get("gender") or "", "max_hr": None, "max_source": "", "rest_hr": None,
              "rest_source": ""}
    if configured_max:
        result["max_hr"], result["max_source"] = float(configured_max), "garmin.max_hr setting"
    elif profile.get("default_max_heart_rate"):
        result["max_hr"], result["max_source"] = float(profile["default_max_heart_rate"]), "the watch's user profile"
    else:
        year = store.activities(day_start(today - timedelta(days=365), store))
        highest = max((a["max_hr"] for a in year if a.get("max_hr")), default=None)
        if highest:
            result["max_hr"], result["max_source"] = float(highest), "the highest heart rate of the last year's activities"
        elif profile.get("age"):
            result["max_hr"] = fitness_body.max_heart_rate(float(profile["age"]))
            result["max_source"] = "ESTIMATE Tanaka 208 - 0.7 x age (individual values differ by 10 bpm or more)"
    if configured_rest:
        result["rest_hr"], result["rest_source"] = float(configured_rest), "garmin.resting_hr setting"
    else:
        recent = list(store.daily("resting_hr", _iso(today - timedelta(days=14)), _iso(today)).values())
        if recent:
            result["rest_hr"], result["rest_source"] = median(recent), f"median of {len(recent)} recent days"
        elif profile.get("resting_heart_rate"):
            result["rest_hr"], result["rest_source"] = float(profile["resting_heart_rate"]), "the watch's user profile"
    return result


def zones(limits: dict, method: str = "max_hr") -> list[tuple[int, float, float]]:
    """[(zone, low bpm, high bpm)] for zones 1-5 (method max_hr, or hrr = Karvonen with the resting heart rate)."""
    top = limits.get("max_hr")
    if not top:
        return []
    rest = limits.get("rest_hr") if method == "hrr" else None
    if method == "hrr" and not rest:
        rest = None
    out = []
    for index in range(5):
        low_f, high_f = ZONE_BOUNDS[index], ZONE_BOUNDS[index + 1]
        if rest:
            low, high = rest + low_f * (top - rest), rest + high_f * (top - rest)
        else:
            low, high = low_f * top, high_f * top
        out.append((index + 1, round(low, 1), round(high, 1)))
    return out


def zone_of(hr: float, zone_list: list[tuple[int, float, float]]) -> int:
    """0 = below zone 1; 5 includes anything above the max."""
    if not zone_list or hr < zone_list[0][1]:
        return 0
    for zone, low, high in zone_list:
        if low <= hr < high:
            return zone
    return 5


def time_in_zones(histogram: dict, zone_list: list[tuple[int, float, float]]) -> dict[int, float]:
    seconds = {zone: 0.0 for zone in range(6)}
    for bpm, spent in (histogram or {}).items():
        seconds[zone_of(float(bpm), zone_list)] += float(spent)
    return seconds


def trimp(histogram: dict, rest: float, top: float, gender: str = "") -> float | None:
    """Banister TRIMP: sum of minutes x HRr x a x e^(b x HRr); a, b = 0.64, 1.92 (men) / 0.86, 1.67 (women)."""
    if not histogram or not rest or not top or top <= rest:
        return None
    a, b = (0.86, 1.67) if str(gender).lower() == "female" else (0.64, 1.92)
    total = 0.0
    for bpm, seconds in histogram.items():
        reserve = min(max((float(bpm) - rest) / (top - rest), 0.0), 1.0)
        total += float(seconds) / 60 * reserve * a * math.exp(b * reserve)
    return total


def daily_training(store: GarminStore, first: date, last: date, limits: dict | None = None) -> dict[str, tuple[float, float]]:
    """{day: (TRIMP, minutes)} of the activities between the two days (days without one are 0)."""
    limits = limits or heart_limits(store, last)
    out = {_iso(first + timedelta(days=i)): (0.0, 0.0) for i in range((last - first).days + 1)}
    for activity in store.activities(day_start(first, store), day_start(last + timedelta(days=1), store)):
        day = day_of(activity["start"], store.zone)
        if day not in out:
            continue
        load = trimp(activity.get("hr_seconds") or {}, limits.get("rest_hr"), limits.get("max_hr"),
                     limits.get("gender") or "") or 0.0
        load_now, minutes = out[day]
        out[day] = (load_now + load, minutes + (activity.get("duration_s") or 0) / 60)
    return out


def load_status(store: GarminStore, today: date, limits: dict | None = None) -> dict:
    """
    The training status of the daily TRIMP: the fitness-fatigue balance (acute / chronic EWMA, TSB = chronic - acute)
    and the rolling 7:28 acute:chronic ratio, both computed by the shared load model (engine/domains/everyday/fitness/load.py).
    """
    limits = limits or heart_limits(store, today)
    loads = daily_training(store, today - timedelta(days=CHRONIC_DAYS * 2), today, limits)
    by_day = {date.fromisoformat(day): value[0] for day, value in loads.items()}
    status = fitness_load.balance(by_day, today)
    days = sorted(loads)
    week = sum(loads[d][0] for d in days[-7:])
    month = sum(loads[d][0] for d in days[-28:])
    ratio = fitness_load.acwr(by_day, today)["rolling_acwr"] if month else None
    return {**status, "week_trimp": week, "month_trimp": month, "acwr": ratio,
            "week_minutes": sum(loads[d][1] for d in days[-7:])}


# Best-effort distances, named in metres (the owner, 2026-10-19: every Garmin distance in metres)
RECORD_LABELS = {"400": "400 m", "1000": "1000 m", "1609.34": "1609 m (1 mile)", "5000": "5000 m", "10000": "10000 m",
                 "21097.5": "21097 m (half marathon)", "42195": "42195 m (marathon)"}


def records(store: GarminStore, sport: str = "") -> dict:
    """Best efforts (fastest time per distance), longest distance and duration, most climb."""
    best: dict[str, tuple[float, str]] = {}
    longest = duration = climb = None
    for activity in store.activities(sport=sport):
        when = day_of(activity["start"], store.zone)
        for distance, seconds in (activity.get("best_efforts") or {}).items():
            if distance not in best or seconds < best[distance][0]:
                best[distance] = (seconds, when)
        for key, current in (("distance_m", "longest"), ("duration_s", "duration"), ("ascent_m", "climb")):
            value = activity.get(key)
            if value:
                held = {"longest": longest, "duration": duration, "climb": climb}[current]
                if held is None or value > held[0]:
                    pair = (value, when, activity.get("sport") or "")
                    if current == "longest":
                        longest = pair
                    elif current == "duration":
                        duration = pair
                    else:
                        climb = pair
    return {"best_efforts": {RECORD_LABELS.get(k, k): v for k, v in
                             sorted(best.items(), key=lambda item: float(item[0]))},
            "longest_distance": longest, "longest_duration": duration, "most_climb": climb}


def epley(weight: float, reps: int) -> float:
    return weight * (1 + reps / 30) if reps > 1 else weight


def strength_summary(store: GarminStore, first: date, last: date) -> dict[str, dict]:
    ids = [a["id"] for a in store.activities(day_start(first, store), day_start(last + timedelta(days=1), store))]
    per: dict[str, dict] = {}
    for item in store.strength_sets(ids):
        name = item.get("exercise") or "unknown"
        entry = per.setdefault(name, {"sets": 0, "reps": 0, "volume_kg": 0.0, "best_1rm_kg": None, "heaviest_kg": None})
        reps, weight = int(item.get("reps") or 0), item.get("weight_kg")
        entry["sets"] += 1
        entry["reps"] += reps
        if weight:
            entry["volume_kg"] += weight * reps
            estimate = epley(weight, reps) if reps else None
            if estimate and (entry["best_1rm_kg"] is None or estimate > entry["best_1rm_kg"]):
                entry["best_1rm_kg"] = round(estimate, 1)
            if entry["heaviest_kg"] is None or weight > entry["heaviest_kg"]:
                entry["heaviest_kg"] = weight
    return per


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
