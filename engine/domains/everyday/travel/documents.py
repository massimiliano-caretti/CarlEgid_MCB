"""
Travel documents and checklists, computed offline.

passport_check(...)  whether a passport satisfies an entry rule on the given dates: the date it must still be valid
                     on, the margin in days, the issue-date limit when the rule has one. The RULE comes from the
                     destination's OFFICIAL page (read by the agent): the common ones are named here (the Schengen
                     one is the Schengen Borders Code, Regulation (EU) 2016/399, art. 6(1)(a)); a custom rule is
                     months + "entry" / "departure". Requirements change: the answer always links the official page.
OFFICIAL_SOURCES     the official pages of the travel authorisations and travel advice (ETIAS, EES, ESTA, UK ETA,
                     Canada eTA, Australia ETA, New Zealand NZeTA, the Italian and other foreign ministries).
is_official_host()   a government / EU host (read without a per-site consent: public official pages).
packing_list(...)    a list with quantities from the days, the temperatures and rain of the forecast (geo_weather),
                     the activities, the luggage and the laundry; documents checklist from the trip's features.
"""

from __future__ import annotations

import calendar
import re
from datetime import date

RULES = {
    "schengen": {"months": 3, "anchor": "departure", "issued_within_years": 10,
                 "text": "valid at least 3 months after the planned departure from the Schengen area and issued "
                         "within the previous 10 years (Schengen Borders Code, Regulation (EU) 2016/399, art. 6): "
                         "for citizens of countries outside the EU / EEA / Switzerland"},
    "six_months_entry": {"months": 6, "anchor": "entry", "text": "valid at least 6 months after the date of entry"},
    "six_months_departure": {"months": 6, "anchor": "departure",
                             "text": "valid at least 6 months after the date of departure"},
    "three_months_departure": {"months": 3, "anchor": "departure",
                               "text": "valid at least 3 months after the date of departure"},
    "duration_of_stay": {"months": 0, "anchor": "departure", "text": "valid for the whole stay"},
}

OFFICIAL_SOURCES = {
    "etias": ("ETIAS — EU travel authorisation (official EU site)", "https://travel-europe.europa.eu/etias_en"),
    "ees": ("EES — EU Entry/Exit System (official EU site)", "https://travel-europe.europa.eu/ees_en"),
    "schengen_calculator": ("Schengen short-stay calculator (European Commission)",
                            "https://home-affairs.ec.europa.eu/policies/schengen-borders-and-visa/visa-policy/"
                            "short-stay-visa-calculator_en"),
    "esta": ("ESTA — United States travel authorisation (the ONLY official site; others charge extra fees)",
             "https://esta.cbp.dhs.gov/"),
    "us_travel": ("US Department of State — travel", "https://travel.state.gov/"),
    "uk_eta": ("UK ETA — electronic travel authorisation (GOV.UK)",
               "https://www.gov.uk/guidance/apply-for-an-electronic-travel-authorisation-eta"),
    "uk_advice": ("UK FCDO foreign travel advice", "https://www.gov.uk/foreign-travel-advice"),
    "canada_eta": ("Canada eTA (Government of Canada)",
                   "https://www.canada.ca/en/immigration-refugees-citizenship/services/visit-canada/eta.html"),
    "australia_eta": ("Australia ETA (subclass 601, Department of Home Affairs)",
                      "https://immi.homeaffairs.gov.au/visas/getting-a-visa/visa-listing/electronic-travel-authority-601"),
    "nz_eta": ("New Zealand NZeTA (Immigration New Zealand)",
               "https://www.immigration.govt.nz/new-zealand-visas/visas/visa/nzeta"),
    "viaggiare_sicuri": ("Viaggiare Sicuri — Italian Ministry of Foreign Affairs (entry rules, safety, health)",
                         "https://www.viaggiaresicuri.it/"),
    "your_europe": ("Your Europe — travel documents for EU citizens",
                  "https://europa.eu/youreurope/citizens/travel/entry-exit/index_en.htm"),
}

OFFICIAL_HOST = re.compile(
    r"(^|\.)(europa\.eu|gov|gov\.uk|gc\.ca|canada\.ca|gov\.au|govt\.nz|gov\.it|esteri\.it|viaggiaresicuri\.it|"
    r"poliziadistato\.it|interno\.gov\.it|diplomatie\.gouv\.fr|gouv\.fr|auswaertiges-amt\.de|exteriores\.gob\.es|"
    r"admin\.ch|state\.gov|dhs\.gov|cbp\.dhs\.gov|who\.int|iata\.org)$", re.IGNORECASE)


def is_official_host(host: str) -> bool:
    return bool(host) and bool(OFFICIAL_HOST.search(host.lower().rstrip(".")))


def add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def passport_check(expiry: date, entry: date, departure: date, rule: str = "schengen", months: int | None = None,
                   anchor: str = "", issued: date | None = None) -> dict:
    """The check of one passport against one rule (see the module docstring)."""
    if departure < entry:
        raise ValueError("the departure (end of the stay) comes before the entry")
    if rule == "custom":
        if months is None or anchor not in ("entry", "departure"):
            raise ValueError("a custom rule needs months and anchor (entry | departure)")
        spec = {"months": int(months), "anchor": anchor,
                "text": f"valid at least {int(months)} months after the date of {anchor}"}
    elif rule in RULES:
        spec = RULES[rule]
    else:
        raise ValueError(f"rule {rule!r}: one of {', '.join(RULES)} or custom")
    base = entry if spec["anchor"] == "entry" else departure
    needed = add_months(base, spec["months"])
    result = {"rule": rule, "rule_text": spec["text"], "valid_until_needed": needed.isoformat(),
              "expiry": expiry.isoformat(), "margin_days": (expiry - needed).days, "ok": expiry >= needed,
              "problems": []}
    if not result["ok"]:
        result["problems"].append(f"the passport expires {(needed - expiry).days} days too early "
                                  f"(it must be valid until at least {needed.isoformat()})")
    years = spec.get("issued_within_years")
    if years:
        if issued is None:
            result["problems"].append(f"issue date not given: the rule also needs it issued within the previous "
                                      f"{years} years")
            result["ok"] = False if not result["ok"] else None
        else:
            limit = add_months(entry, -12 * years)
            result["issued"] = issued.isoformat()
            result["issued_after_needed"] = limit.isoformat()
            if issued < limit:
                result["ok"] = False
                result["problems"].append(f"issued on {issued.isoformat()}, more than {years} years before the "
                                          f"entry (it must be issued after {limit.isoformat()})")
    return result


# --------------------------------------------------------------------------- #
# Packing list
# --------------------------------------------------------------------------- #

ACTIVITIES = {
    "beach": ["swimsuit", "beach towel", "sunscreen SPF 30+", "sunglasses", "sandals", "hat"],
    "hiking": ["hiking boots", "rain jacket", "daypack", "water bottle", "first-aid kit", "map / offline map",
               "headlamp"],
    "business": ["formal outfit", "formal shoes", "laptop and charger", "business cards", "notebook"],
    "ski": ["ski jacket", "ski trousers", "thermal base layers", "gloves", "goggles", "ski socks", "lip balm SPF"],
    "city": ["comfortable walking shoes", "small day bag", "power bank"],
    "camping": ["tent", "sleeping bag", "sleeping mat", "stove and fuel", "headlamp", "multitool"],
    "swimming_pool": ["swimsuit", "flip-flops", "swim cap"],
}


def packing_list(days: int, min_temp_c: float | None = None, max_temp_c: float | None = None, rain_days: int = 0,
                 activities: list[str] | None = None, luggage: str = "checked", laundry: bool = False,
                 abroad: bool = True, flight: bool = True, car_rental: bool = False, eu_trip: bool = False) -> dict:
    """{group: [item (quantity)]} plus the rules applied, all from the given numbers."""
    if days < 1:
        raise ValueError("days must be at least 1")
    cycle = min(days, 7) if laundry else days
    wear = min(cycle + 1, 14)
    groups: dict[str, list[str]] = {}
    clothes = [f"underwear ×{wear}", f"socks ×{wear}", f"T-shirts / tops ×{max(2, min(cycle, 10))}",
               f"trousers / skirts ×{max(1, min((cycle + 2) // 3, 4))}", "sleepwear ×1"]
    rules = [f"{days} days" + (", laundry every week: clothes for up to 7 days" if laundry and days > 7 else "")]
    if min_temp_c is not None and min_temp_c < 5:
        clothes += ["warm coat", "hat and gloves", "thermal layer ×2"]
        rules.append(f"minimum {min_temp_c:g} °C: cold-weather clothes")
    elif min_temp_c is not None and min_temp_c < 15:
        clothes += ["light jacket / fleece", "long-sleeved top ×2"]
        rules.append(f"minimum {min_temp_c:g} °C: a warm layer")
    if max_temp_c is not None and max_temp_c >= 25:
        clothes += [f"shorts ×{max(1, min(cycle // 3, 3))}", "sun hat", "sunscreen"]
        rules.append(f"maximum {max_temp_c:g} °C: summer clothes and sun protection")
    if rain_days > 0:
        clothes += ["umbrella or rain jacket", "waterproof shoes"]
        rules.append(f"{rain_days} rainy day(s) forecast")
    groups["clothes"] = clothes
    groups["toiletries"] = ["toothbrush and toothpaste", "deodorant", "medicines you take (enough for "
                            f"{days + 2} days)", "glasses / contact lenses"]
    groups["electronics"] = ["phone and charger", "power bank"] + (["plug adapter (check the country's plug type)"]
                                                                  if abroad else [])
    documents = ["ID card or passport", "booking confirmations / tickets (offline copy)", "payment card + some cash",
                 "travel insurance details"]
    if abroad:
        documents += ["visa / travel authorisation if required (official page)", "copies of the documents"]
    if eu_trip:
        documents.append("European Health Insurance Card (EHIC / TEAM)")
    if car_rental:
        documents += ["driving licence", "International Driving Permit if the country requires it"]
    groups["documents"] = documents
    for activity in activities or []:
        key = str(activity).lower().strip().replace(" ", "_")
        if key in ACTIVITIES:
            groups.setdefault(key.replace("_", " "), []).extend(ACTIVITIES[key])
            rules.append(f"activity: {key.replace('_', ' ')}")
        else:
            rules.append(f"activity {activity!r} not in the list ({', '.join(ACTIVITIES)}): add its items yourself")
    if flight and luggage in ("carry_on", "carry-on", "hand"):
        groups["hand luggage"] = ["liquids in containers within the airport's limit, in a clear bag (check the "
                                  "airport's current rule: new scanners change it)", "no blades or tools",
                                  "power banks in the cabin only (never in checked luggage)"]
        rules.append("hand luggage only")
    elif flight:
        groups["hand luggage"] = ["valuables, medicines and documents in the cabin bag",
                                  "power banks in the cabin only (never in checked luggage)"]
    return {"groups": groups, "rules": rules}
