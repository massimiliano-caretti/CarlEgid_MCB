"""
The dates a timeline reads (kinds/timeline_text.py), as people and small models write them, in the interface
languages: a year ("1969", "-44", "44 BC", "44 a.C.", "300 av. J.-C.", "c. 1500"), a month ("1969-07", "07/1969",
"luglio 1969", "July 1969"), a day ("1969-07-20", "20/07/1969" day first, "20 luglio 1969", "July 20, 1969"), a
period ("1914–1918", "1914-18", "dal 1914 al 1918", "1939 to 1945", "XV secolo", "15th century", "anni '60",
"1960s").

  when(text)        (start, end or None, approximate) or None: start / end are {"y", "m", "d"} (m, d None when not
                    given; years before the common era negative: 44 BC is -44)
  value(point)      a number for ordering and spacing: the year plus the month and the day as a fraction
  key(point)        a sort key (y, m or 0, d or 0)
"""

from __future__ import annotations

import re

MONTHS = {}
for _number, _names in enumerate((
        "gennaio january janvier enero janeiro januar januari jan gen ene",
        "febbraio february février fevrier febrero fevereiro februar februari feb fév fev",
        "marzo march mars marzo março marco märz maart mar mär mrt",
        "aprile april avril abril april apr avr abr",
        "maggio may mai mayo maio mei mag",
        "giugno june juin junio junho juni jun giu",
        "luglio july juillet julio julho juli jul lug juil",
        "agosto august août aout agosto augustus ago aug aoû",
        "settembre september septembre septiembre setembro sept set sep",
        "ottobre october octobre octubre outubro oktober okt oct ott out",
        "novembre november noviembre novembro nov",
        "dicembre december décembre decembre diciembre dezembro dezember dic dec déc dez"), 1):
    for _name in _names.split():
        MONTHS.setdefault(_name, _number)

_BCE = re.compile(r"(?:\b(?:a\.\s?c\.|a\.?c\b|b\.?\s?c\.?\s?e?\.?|bce|av\.?\s?j\.?-?\s?c\.?|v\.\s?chr\.?|p\.?\s?n\.?\s?e\.?|"
                  r"f\.?\s?kr\.?|π\.?\s?χ\.?)(?!\w)|до\s+н\.?\s?э\.?|до\s+н\.?\s?е\.?|公元前|紀元前|기원전)", re.I)
_CE = re.compile(r"(?:\b(?:d\.\s?c\.|d\.?c\b|a\.?\s?d\.?|ce|ap\.?\s?j\.?-?\s?c\.?|n\.\s?chr\.?|n\.?\s?e\.?|e\.?\s?kr\.?|"
                 r"μ\.?\s?χ\.?)(?!\w)|н\.?\s?э\.?|公元|西暦)", re.I)
_APPROX = re.compile(r"^(?:c\.|ca\.?|circa|about|around|approx\.?|vers|hacia|um|ok\.|около|約|约|~|≈)\s*", re.I)
_RANGE = re.compile(r"\s*(?:–|—|→|->|\.\.|\s-\s|\s(?:to|until|al|a|au|à|bis|até|hasta|tot|till|do|"
                    r"až|ig|έως|по|до)\s)\s*", re.I)
_FROM = re.compile(r"^(?:from|dal|dall'|dalla|da|du|de|del|desde|von|van|vanaf|från|od|от|з|από)\s+", re.I)
_APPROX_AFTER = re.compile(r"\s+(?:circa|ca\.?|c\.|approx\.?|ungefähr|environ)$", re.I)
_FILLERS = frozenset({"de", "del", "di", "of", "the", "le", "la", "der", "den", "el", "em", "im", "en", "il", "lo",
                      "do", "da"})
_ROMAN = re.compile(r"^[ivxlc]+$", re.I)
_CENTURY = re.compile(r"^(?:(\d{1,2})(?:st|nd|rd|th|°|º|e|er|ème|\.)?|([ivxlc]+))\s*(?:secolo|sec\.?|century|"
                      r"siècle|siecle|siglo|século|seculo|jahrhundert|jh\.?|eeuw|wiek|století|század|århundradet|век)$|"
                      r"^(?:secolo|sec\.?|siglo|século|seculo|siècle)\s+([ivxlc]+|\d{1,2})$", re.I)
_DECADE = re.compile(r"^(?:(\d{3})0s|(\d{3})0er(?: jahre)?|anni\s*'?(\d)0|the\s*'?(\d)0s|années\s*(\d{3}0|\d0))$", re.I)


def _roman(text: str) -> int:
    values = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    total = 0
    for index, char in enumerate(text.lower()):
        value = values[char]
        total += -value if index + 1 < len(text) and values[text[index + 1].lower()] > value else value
    return total


def _point(y: int, m: int | None = None, d: int | None = None) -> dict | None:
    if m is not None and not 1 <= m <= 12 or d is not None and not 1 <= d <= 31 or abs(y) > 100000:
        return None
    return {"y": y, "m": m, "d": d}


def _single(text: str, bce: bool) -> dict | None:
    """One point in time from a cleaned text (no era marks, no range)."""
    text = text.strip(" ,.;").lower()
    sign = -1 if bce else 1
    found = re.fullmatch(r"(-?\d{1,5})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", text)
    if found:
        year = int(found.group(1))
        return _point(-abs(year) if bce else year, *(int(part) if part else None for part in found.group(2, 3)))
    found = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{1,5})", text)
    if found:
        first, second, year = (int(part) for part in found.groups())
        day, month = (second, first) if second > 12 >= first else (first, second)
        return _point(sign * year, month, day)
    found = re.fullmatch(r"(\d{1,2})[/.](\d{3,5})", text)
    if found:
        return _point(sign * int(found.group(2)), int(found.group(1)))
    words = re.findall(r"[^\W\d_]+\.?|\d+", text)
    month = next((MONTHS[word.rstrip(".")] for word in words if word.rstrip(".") in MONTHS), None)
    numbers = [int(word) for word in words if word.isdigit()]
    others = [word for word in words if not word.isdigit() and word.rstrip(".") not in MONTHS
              and word not in _FILLERS]
    if month and numbers and not others and len(numbers) <= 2:
        year = max(numbers) if len(numbers) == 2 else numbers[0]
        day = min(numbers) if len(numbers) == 2 else None
        if len(numbers) == 1 and year <= 31 and not re.search(r"\d{3,}", text):
            return None                                        # "20 luglio": no year
        return _point(sign * year, month, day)
    return None


def _special(text: str, bce: bool) -> tuple[dict, dict] | None:
    """A century or a decade as a period."""
    found = _CENTURY.match(text.strip(" ,.;"))
    if found:
        given = found.group(1) or found.group(2) or found.group(3)
        number = int(given) if given.isdigit() else _roman(given) if _ROMAN.match(given) else 0
        if not 1 <= number <= 40:
            return None
        if bce:
            return {"y": -number * 100, "m": None, "d": None}, {"y": -(number - 1) * 100 - 1, "m": None, "d": None}
        return {"y": (number - 1) * 100 + 1, "m": None, "d": None}, {"y": number * 100, "m": None, "d": None}
    found = _DECADE.match(text.strip(" ,.;"))
    if found:
        given = next(part for part in found.groups() if part)
        start = int(given) * 10 if len(given) == 3 else int(given) if len(given) == 4 else 1900 + int(given) * 10
        return {"y": start, "m": None, "d": None}, {"y": start + 9, "m": None, "d": None}
    return None


def when(text) -> tuple[dict, dict | None, bool] | None:
    """(start, end or None, approximate) of a date or a period as written, or None when it is not one."""
    raw = " ".join(str(text or "").replace(" ", " ").split())
    if not raw or len(raw) > 60:
        return None
    raw = raw.replace("−", "-")
    approx = bool(_APPROX.match(raw) or _APPROX_AFTER.search(raw))
    raw = _FROM.sub("", _APPROX_AFTER.sub("", _APPROX.sub("", raw)))
    raw = re.sub(r"^(\d{3,4})/(\d{3,4})$", r"\1 – \2", raw)                  # 1914/1918
    raw = re.sub(r"^(公元前|紀元前|기원전)\s*(\d+)\s*[年년]?$", r"\2 bc", raw)    # 公元前221年
    raw = re.sub(r"^(\d{1,5})\s*[年년]$", r"\1", raw)
    found = re.fullmatch(r"(-?\d{3,4})-(\d{2}|\d{4})", raw)
    if found and (len(found.group(2)) == 4 or int(found.group(2)) > 12):       # 1914-1918, 1914-18 (not 1969-07)
        first, second = found.group(1), found.group(2)
        if len(second) == 2 and int(second) <= int(first[-2:]):
            return None                                                         # 1969-13: neither a month nor a period
        raw = f"{first} – {first[:len(first) - 2] + second if len(second) == 2 else second}"
    parts = _RANGE.split(raw, maxsplit=1)
    bce_all = bool(_BCE.search(parts[-1]))
    points = []
    for part in parts:
        bce = bool(_BCE.search(part)) or bce_all and len(parts) == 2 and not _CE.search(part)
        clean = _CE.sub("", _BCE.sub("", part)).strip()
        clean = _APPROX.sub("", clean)
        special = _special(clean, bce)
        if special and len(parts) == 1:
            return special[0], special[1], approx
        if special:
            points.append(special[0] if not points else special[1])
            continue
        point = _single(clean, bce)
        if point is None:
            return None
        points.append(point)
    if len(points) == 2:
        start, end = points
        if key(end) < key(start):
            start, end = end, start
        return start, (end if end != start else None), approx
    return points[0], None, approx


def key(point: dict) -> tuple[int, int, int]:
    return point["y"], point["m"] or 0, point["d"] or 0


def value(point: dict) -> float:
    return point["y"] + ((point["m"] or 1) - 1) / 12 + ((point["d"] or 1) - 1) / 372
