"""
The Totocalcio coupon of the week and the results of past contests, read from calcioetotocalcio.it (public pages,
robots.txt without limits; declared online use), and the coupon's Italian team names mapped to the archive's.

  parse_next(html)      the next contest: number, days, closing time, state, the 20 events in order (8 compulsory +
                        up to 12 optional) with the site's own 1X2 estimate in percent
  parse_result(html)    a past contest: the events with their result and sign, the winning column, per formula the
                        columns played, the prize pool, the jackpot, the winners and the payout
  fetch_next / fetch_result   the pages, through CarlEgid's HTTP client (tests replace TRANSPORT)
  fetch_latest_result / result_text   a played contest (the latest by default) and its plain lines
  archive_name(name, known)   "Barcellona" -> "Barcelona", "Colonia" -> "FC Koln", "L.R. Vicenza" -> "Vicenza"...
"""

from __future__ import annotations

import html as html_module
import re
from dataclasses import dataclass, field

import httpx

from engine.core.platform.http_client import make_client
from engine.domains.everyday.football import FootballError

SITE = "https://www.calcioetotocalcio.it"
NEXT_URL = f"{SITE}/totocalcio"
RESULT_URL = SITE + "/totocalcio/risultati-schedina-concorso-{number}-{year}"
USER_AGENT = "CarlEgid/1.0 (local assistant; football agent)"
TIMEOUT_S = 30.0
TRANSPORT: httpx.AsyncBaseTransport | None = None

# The coupon's Italian names -> football-data's (the archive and the fixtures file)
ITALIAN = {
    "barcellona": "Barcelona", "atletico madrid": "Ath Madrid", "athletic bilbao": "Ath Bilbao", "siviglia": "Sevilla",
    "real sociedad": "Sociedad", "deportivo la coruña": "La Coruna", "deportivo la coruna": "La Coruna",
    "espanyol": "Espanol", "rayo vallecano": "Vallecano", "celta vigo": "Celta", "racing santander": "Santander",
    "manchester utd": "Man United", "manchester united": "Man United", "manchester city": "Man City",
    "nottingham f.": "Nott'm Forest", "nottingham forest": "Nott'm Forest", "wolverhampton": "Wolves",
    "ipswich town": "Ipswich", "leeds utd": "Leeds", "newcastle utd": "Newcastle", "west ham utd": "West Ham",
    "tottenham hotspur": "Tottenham", "sheffield utd": "Sheffield United", "coventry city": "Coventry",
    "hull city": "Hull", "marsiglia": "Marseille", "lione": "Lyon", "nizza": "Nice", "lilla": "Lille",
    "tolosa": "Toulouse", "strasburgo": "Strasbourg", "paris saint-germain": "Paris SG", "psg": "Paris SG",
    "bayern monaco": "Bayern Munich", "borussia dortmund": "Dortmund", "colonia": "FC Koln",
    "bayer leverkusen": "Leverkusen", "stoccarda": "Stuttgart", "werder brema": "Werder Bremen",
    "eintracht fr.": "Ein Frankfurt", "eintracht francoforte": "Ein Frankfurt", "amburgo": "Hamburg",
    "magonza": "Mainz", "friburgo": "Freiburg", "lipsia": "RB Leipzig", "borussia m.": "M'gladbach",
    "borussia monchengladbach": "M'gladbach", "union berlino": "Union Berlin", "hertha berlino": "Hertha",
    "hoffenheim": "Hoffenheim", "schalke 04": "Schalke 04", "l.r. vicenza": "Vicenza", "hellas verona": "Verona",
    "juve stabia": "Juve Stabia", "virtus entella": "Virtus Entella", "sudtirol": "Sudtirol", "alto adige": "Sudtirol",
    "psv eindhoven": "PSV Eindhoven", "sporting lisbona": "Sp Lisbon", "porto": "Porto", "benfica": "Benfica",
}


@dataclass
class Event:
    number: int
    home: str
    away: str
    compulsory: bool
    site_percent: list[float] | None = None     # the site's 1X2 estimate, when the coupon page gives it
    result: str = ""                             # "2 - 1" for a played contest
    sign: str = ""


@dataclass
class Contest:
    number: int
    days: str
    state: str = ""
    closing: str = ""
    events: list[Event] = field(default_factory=list)
    formulas: dict[str, dict] = field(default_factory=dict)   # formula -> columns, pool, jackpot, winners, payout

    @property
    def compulsory(self) -> list[Event]:
        return [e for e in self.events if e.compulsory]

    @property
    def optional(self) -> list[Event]:
        return [e for e in self.events if not e.compulsory]


def _lines(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S | re.I)
    text = html_module.unescape(re.sub(r"<[^>]+>", "\n", page))
    return [line.strip() for line in text.splitlines() if line.strip()]


def _events(lines: list[str], start: int, with_percent: bool) -> list[Event]:
    """The rows after 'Eventi obbligatori' / 'Eventi Opzionali' headings: N, home, away, then 3 percents or a
    result and a sign."""
    events, compulsory, i = [], True, start
    while i < len(lines):
        line = lines[i]
        if line.lower().startswith("eventi opzionali"):
            compulsory = False
        elif line.isdigit() and i + 2 < len(lines) and 1 <= int(line) <= 20:
            number = int(line)
            if events and number != events[-1].number + 1:
                break
            home, away = lines[i + 1], lines[i + 2]
            if with_percent:
                values = lines[i + 3:i + 6]
                if len(values) == 3 and all(v.replace(",", ".").replace(".", "", 1).isdigit() for v in values):
                    events.append(Event(number, home, away, compulsory, [float(v.replace(",", ".")) for v in values]))
                    i += 6
                    continue
            else:
                result, sign = (lines[i + 3], lines[i + 4]) if i + 4 < len(lines) else ("", "")
                if re.fullmatch(r"\d+\s*-\s*\d+", result) and sign in ("1", "X", "2"):
                    events.append(Event(number, home, away, compulsory, result=result, sign=sign))
                    i += 5
                    continue
            break
        elif events and line.lower().startswith(("scegli", "verifica", "colonna", "risultati")):
            break
        i += 1
    return events


def parse_next(page: str) -> Contest:
    lines = _lines(page)
    for i, line in enumerate(lines):
        if line.lower() == "prossima schedina" and i + 1 < len(lines) and "concorso" in lines[i + 1].lower():
            head = lines[i + 1]
            found = re.search(r"n\.\s*(\d+)\s+del\s+(.+?)\s*\(Stato:", head)
            if not found:
                continue
            state = lines[i + 2] if i + 2 < len(lines) else ""
            closing = next((lines[j + 1] for j in range(i, min(i + 40, len(lines) - 1))
                            if lines[j].lower().startswith("data di chiusura")), "")
            start = next(j for j in range(i, len(lines)) if lines[j].lower().startswith("eventi obbligatori"))
            contest = Contest(int(found.group(1)), found.group(2).strip(), state, closing,
                              _events(lines, start, True))
            if len(contest.compulsory) != 8 or len(contest.optional) < 5:
                raise FootballError(f"the coupon page changed: {len(contest.compulsory)} compulsory and "
                                    f"{len(contest.optional)} optional events read")
            return contest
    raise FootballError("no 'Prossima schedina' on the coupon page (the site changed or the contest is not out)")


FORMULA_NAMES = {"il tredici (il 13)": "13", "undici": "F11", "nove": "F9", "sette": "F7", "cinque": "F5", "tre": "F3"}


def parse_result(page: str) -> Contest:
    lines = _lines(page)
    head = next((x for x in lines if re.match(r"Concorso Totocalcio n\.\s*\d+", x)), "")
    found = re.search(r"n\.\s*(\d+)\s+del\s+(.+)$", head)
    if not found:
        raise FootballError("not a contest result page")
    start = next(j for j, x in enumerate(lines) if x.lower().startswith("eventi obbligatori"))
    contest = Contest(int(found.group(1)), found.group(2).strip(), events=_events(lines, start, False))
    order = [FORMULA_NAMES[lines[j + 1].lower()] for j in range(len(lines) - 1)
             if lines[j] == "Formula" and lines[j + 1].lower() in FORMULA_NAMES]
    blocks, current = [], None
    for j, x in enumerate(lines):
        if x == "Stato:":
            current = {}
            blocks.append(current)
        elif current is not None and x.endswith(":") and j + 1 < len(lines):
            current[x[:-1].lower()] = lines[j + 1]
    for name, block in zip(order, blocks):
        contest.formulas[name] = {"columns": _number(block.get("colonne valide")), "pool": _euro(block.get("montepremi")),
                                  "jackpot": _euro(block.get("jackpot")), "payout": _euro(block.get("quota")),
                                  "winners": _number(next((v for k, v in block.items() if k.startswith("unità vincenti")),
                                                          None))}
    return contest


def _number(text) -> int | None:
    digits = re.sub(r"[^\d]", "", str(text or ""))
    return int(digits) if digits else None


def _euro(text) -> float | None:
    value = re.sub(r"[^\d,]", "", str(text or "")).replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


async def _get(url: str) -> str:
    options = {"transport": TRANSPORT} if TRANSPORT is not None else {}
    async with make_client("online", timeout=TIMEOUT_S, follow_redirects=True, headers={"User-Agent": USER_AGENT},
                           **options) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.text


async def fetch_next() -> Contest:
    return parse_next(await _get(NEXT_URL))


async def fetch_result(number: int, year: int) -> Contest:
    return parse_result(await _get(RESULT_URL.format(number=number, year=year)))


async def fetch_latest_result(number: int | None = None, year: int | None = None) -> Contest:
    """A played contest: `number` of `year`, else the one before the coupon of the week (the latest played; the
    owner's chat of 17 November 2026: "i risultati del Totocalcio sono usciti ieri" told from nothing)."""
    from datetime import date

    year = int(year or date.today().year)
    if not number:
        upcoming = await fetch_next()
        number = upcoming.number - 1
        if number < 1:
            raise FootballError("the coupon of the week is the first of the year: pass the contest number and year")
    return await fetch_result(int(number), year)


def result_text(contest: Contest) -> str:
    """A played contest in plain lines: each event with its result and sign, the winning column, per formula the
    winners and the payout (what the person reads on the site)."""
    lines = [f"Totocalcio contest n. {contest.number} of {contest.days}"]
    for event in contest.events:
        kind = "compulsory" if event.compulsory else "optional"
        lines.append(f"{event.number}. {event.home} - {event.away}: {event.result or '?'} (sign {event.sign or '?'}, "
                     f"{kind})")
    signs = "".join(event.sign or "?" for event in contest.compulsory)
    if signs:
        lines.append(f"Winning column of the 8 compulsory events: {signs}")
    for name, info in contest.formulas.items():
        lines.append(f"Formula {name}: winners {info.get('winners')}, payout EUR {info.get('payout')}, "
                     f"pool EUR {info.get('pool')}, jackpot EUR {info.get('jackpot')}")
    return "\n".join(lines)


def archive_name(name: str, known: list[str]) -> str | None:
    """The archive's name of a coupon team (None when it is not there: Serie C, cups, national teams)."""
    from engine.domains.everyday.football.slip import resolve

    text = name.strip().lower()
    mapped = ITALIAN.get(text)
    if mapped and mapped in known:
        return mapped
    try:
        return resolve(mapped or name, known)
    except FootballError:
        return None


__all__ = ["Contest", "Event", "ITALIAN", "archive_name", "fetch_latest_result", "fetch_next", "fetch_result",
           "parse_next", "parse_result", "result_text"]
