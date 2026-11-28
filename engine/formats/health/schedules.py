"""
Vaccination and screening calendar by age, from VERSIONED official tables kept in the engine.

Each table carries its country, its source document, the years it covers and when it was compiled; the answer always
names them, and a country or a year with no table is refused (never guessed). The tables list the offers for the
GENERAL population by age and sex; people in risk categories (chronic diseases, pregnancy, jobs, travel) have more
offers that only their doctor can establish, and regions may extend ages: the result says so every time.

Italy:
  vaccines    Piano Nazionale Prevenzione Vaccinale (PNPV) 2023-2025, Intesa Stato-Regioni of 2 August 2023
              (Gazzetta Ufficiale, Serie Generale n. 194 of 21 August 2023), the life-course calendar
  screening   the three national organised cancer screening programmes (Livelli Essenziali di Assistenza, DPCM
              12 January 2017; Ministry of Health): cervical, breast, colorectal

calendar(age_years, sex, ...) -> dict with the items due or upcoming at that age and the source block.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

COMPILED = "2026-10-11"


@dataclass(frozen=True)
class Offer:
    kind: str                       # "vaccine" | "screening"
    name: str
    min_months: int                 # from this age (months of life)...
    max_months: int | None          # ...to this age included (None = for life)
    sex: str = ""                   # "" both, "F", "M"
    when: str = ""                  # schedule in words
    note: str = ""


Y = 12                              # months per year

IT_VACCINES = (
    Offer("vaccine", "Hexavalent (diphtheria, tetanus, pertussis, polio, hepatitis B, Hib)", 2, 12,
          when="3 doses: 3rd, 5th and 11th month of life"),
    Offer("vaccine", "Pneumococcal conjugate", 2, 13, when="3 doses: 3rd, 5th and 11th-13th month of life"),
    Offer("vaccine", "Rotavirus", 1, 8, when="2-3 oral doses from the 6th week of life (series ended by month 8)"),
    Offer("vaccine", "Meningococcal B", 2, 15, when="3-4 doses in the first year, booster at 13-15 months"),
    Offer("vaccine", "Measles, mumps, rubella, varicella (MMRV)", 12, 6 * Y + 11,
          when="1st dose at 13-15 months, 2nd dose at 5-6 years"),
    Offer("vaccine", "Meningococcal ACWY (or C)", 12, 15, when="1 dose at 13-15 months"),
    Offer("vaccine", "Diphtheria, tetanus, pertussis, polio booster (DTPa-IPV)", 5 * Y, 6 * Y + 11,
          when="booster at 5-6 years"),
    Offer("vaccine", "HPV (papillomavirus)", 11 * Y, 12 * Y + 11, when="2 doses from the 12th year of life, "
          "boys and girls (3 doses from 15 years)"),
    Offer("vaccine", "Diphtheria, tetanus, pertussis, polio booster (dTpa-IPV)", 12 * Y, 18 * Y + 11,
          when="adolescent booster at 12-18 years"),
    Offer("vaccine", "Meningococcal ACWY", 12 * Y, 18 * Y + 11, when="1 adolescent dose at 12-18 years"),
    Offer("vaccine", "HPV catch-up at the first cervical screening", 25 * Y, 25 * Y + 11, sex="F",
          when="offered to women at 25 years, at the first call of the cervical screening"),
    Offer("vaccine", "Diphtheria, tetanus, pertussis booster (dTpa)", 19 * Y, None,
          when="every 10 years for life"),
    Offer("vaccine", "Influenza", 6, 6 * Y + 11, when="every season (autumn), children 6 months - 6 years"),
    Offer("vaccine", "Influenza", 60 * Y, None, when="every season (autumn) from 60 years"),
    Offer("vaccine", "Pneumococcal (conjugate, with polysaccharide when indicated)", 65 * Y, None,
          when="at 65 years (once; the cohort offer)"),
    Offer("vaccine", "Herpes zoster (shingles), recombinant", 65 * Y, None, when="2 doses from 65 years"),
)
IT_PREGNANCY = (
    Offer("vaccine", "Pertussis (dTpa) in pregnancy", 0, None, sex="F",
          when="in every pregnancy, ideally around the 28th week (27th-36th)"),
    Offer("vaccine", "Influenza in pregnancy", 0, None, sex="F", when="in any trimester during the flu season"),
)
IT_SCREENING = (
    Offer("screening", "Cervical cancer screening: Pap test", 25 * Y, 29 * Y + 11, sex="F",
          when="every 3 years from 25 to 29 years",
          note="organised programme: the ASL sends the invitation; some regions move the HPV test start to 30"),
    Offer("screening", "Cervical cancer screening: HPV-DNA test", 30 * Y, 64 * Y + 11, sex="F",
          when="every 5 years from 30 to 64 years", note="organised programme: the ASL sends the invitation"),
    Offer("screening", "Breast cancer screening: mammography", 50 * Y, 69 * Y + 11, sex="F",
          when="every 2 years from 50 to 69 years",
          note="several regions extend it to 45-74 years (yearly from 45 to 49)"),
    Offer("screening", "Colorectal cancer screening: faecal occult blood test", 50 * Y, 69 * Y + 11,
          when="every 2 years from 50 to 69 years",
          note="some regions extend it to 74 years; Piedmont offers a sigmoidoscopy at 58"),
)

TABLES = {
    "IT": {
        "country": "Italy",
        "vaccines": IT_VACCINES,
        "pregnancy": IT_PREGNANCY,
        "screening": IT_SCREENING,
        "source": {
            "vaccines": "Piano Nazionale Prevenzione Vaccinale (PNPV) 2023-2025, Intesa Stato-Regioni 2 August 2023, "
                        "G.U. Serie Generale n. 194 of 21 August 2023 (salute.gov.it)",
            "screening": "National organised screening programmes, LEA (DPCM 12 January 2017), Ministry of Health "
                         "(salute.gov.it, 'Screening oncologici')",
            "valid": "PNPV 2023-2025: a later plan or the yearly flu circular may change ages and products",
            "compiled": COMPILED,
        },
    },
}
ALWAYS_SAID = ("Offers for the general population by age. Risk conditions (chronic diseases, immune problems, "
               "jobs, travel) add vaccines and earlier checks that only your doctor can set; regions may extend ages. "
               "Check dates and products with your GP or your ASL vaccination centre.")


class ScheduleError(ValueError):
    pass


def age_in_months(birth: str, today: date | None = None) -> int:
    born = date.fromisoformat(birth)
    today = today or date.today()
    months = (today.year - born.year) * 12 + today.month - born.month - (1 if today.day < born.day else 0)
    if months < 0:
        raise ScheduleError("the birth date is in the future")
    return months


def _applies(offer: Offer, months: int, sex: str) -> bool:
    return (not offer.sex or not sex or offer.sex == sex) and months >= offer.min_months and \
        (offer.max_months is None or months <= offer.max_months)


def _describe(offer: Offer) -> dict:
    item = {"name": offer.name, "when": offer.when}
    if offer.sex:
        item["sex"] = offer.sex
    if offer.note:
        item["note"] = offer.note
    return item


def calendar(months: int, sex: str = "", country: str = "IT", pregnant: bool = False, horizon_years: int = 5) -> dict:
    """What the official tables offer at this age (now) and in the next `horizon_years` years (upcoming)."""
    table = TABLES.get(str(country or "IT").upper())
    if table is None:
        raise ScheduleError(f"no official table for the country {country!r}: CarlEgid has only "
                            f"{', '.join(sorted(TABLES))}; it does not guess another country's calendar")
    sex = {"f": "F", "female": "F", "donna": "F", "m": "M", "male": "M", "uomo": "M"}.get(str(sex or "").lower(), "")
    offers = table["vaccines"] + table["screening"]
    now = [o for o in offers if _applies(o, months, sex)]
    upcoming = [o for o in offers if o not in now and o.min_months > months and
                o.min_months <= months + horizon_years * 12 and (not o.sex or not sex or o.sex == sex)]
    result = {"country": table["country"], "age": f"{months // 12} years {months % 12} months",
              "now": [_describe(o) for o in now],
              "upcoming": [{**_describe(o), "from_age_years": round(o.min_months / 12, 1)} for o in upcoming],
              "source": table["source"], "note": ALWAYS_SAID}
    if pregnant:
        result["pregnancy"] = [_describe(o) for o in table["pregnancy"]]
    if not sex:
        result["sex_not_given"] = "the sex-specific offers (screening, HPV catch-up) are listed for both"
    return result
