"""
STRIKES CALENDAR from the official list of the Italian Ministry of Infrastructure and Transport
(scioperi.mit.gov.it, an RSS feed of the announced strikes: every sector, not only transport).

Each item carries its data as "Key: value" lines (Data inizio / Data fine / Settore / Rilevanza / Regione / Provincia
/ Sindacati / Categoria interessata / modalità / Data proclamazione); parse_strikes() reads them into Strike records
(dates as real dates), filter_strikes() keeps the ones of a region / province / sector / date range (national
strikes are kept for every place: they concern it too), render() lists them and ics_events() turns them into all-day
calendar events (engine/formats/pim/ics.py write_calendar). The XML is read with the same safety rules as every feed.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from engine.domains.humanities.society.topics import fold
from engine.tools.web.rss import DTD_MARKUP, MAX_FEED_BYTES, PLAIN_DOCTYPE, FeedError

STRIKES_URL = "https://scioperi.mit.gov.it/mit2/public/scioperi/rss"
STRIKES_PAGE = "https://scioperi.mit.gov.it/mit2/public/scioperi"

FIELDS = {"data inizio": "start", "data fine": "end", "settore": "sector", "rilevanza": "relevance",
          "regione": "region", "provincia": "province", "sindacati": "unions", "categoria interessata": "category",
          "modalita": "mode", "data proclamazione": "proclaimed"}


@dataclass
class Strike:
    start: date | None
    end: date | None
    sector: str = ""
    relevance: str = ""          # Nazionale | Regionale | Provinciale | Locale ...
    region: str = ""
    province: str = ""
    unions: str = ""
    category: str = ""
    mode: str = ""               # hours / modalities, as written
    proclaimed: str = ""
    id: str = ""

    @property
    def national(self) -> bool:
        """Nationwide: said so, or the region is all of Italy. A strike with no region but a local relevance or a
        province (a Bari strike) is NOT national: it never counts for every place."""
        relevance = fold(self.relevance)
        if relevance.startswith("nazional") or fold(self.region) in ("italia", "tutte", "tutte le regioni"):
            return True
        return not (self.region or self.province or relevance)

    def to_dict(self) -> dict:
        data = dict(self.__dict__)
        data["start"] = self.start.isoformat() if self.start else ""
        data["end"] = self.end.isoformat() if self.end else ""
        return data


def _date(text: str) -> date | None:
    """dd/mm/yyyy (also with "-" or "."), or ISO yyyy-mm-dd."""
    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text or "")
    match = None if iso else re.search(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\b", text or "")
    if not (iso or match):
        return None
    year, month, day = (iso.groups() if iso else (match.group(3), match.group(2), match.group(1)))
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _fields(text: str) -> dict[str, str]:
    """{field: value} from "Key: value" pieces separated by <br/> or " - " (title and description)."""
    found: dict[str, str] = {}
    plain = html.unescape(re.sub(r"(?i)<br\s*/?>", "\n", text or ""))
    plain = re.sub(r"<[^>]+>", " ", plain)
    for piece in re.split(r"\n| - (?=[A-Za-zÀ-ú ]{3,30}:)", plain):
        if ":" not in piece:
            continue
        key, value = piece.split(":", 1)
        name = FIELDS.get(fold(key).strip())
        if name and value.strip() and name not in found:
            found[name] = " ".join(value.split())
    return found


def parse_strikes(document: bytes | str) -> list[Strike]:
    data = document.encode("utf-8") if isinstance(document, str) else document
    if len(data) > MAX_FEED_BYTES or b"\x00" in data:
        raise FeedError("not a readable strikes feed")
    data = PLAIN_DOCTYPE.sub(b"", data, count=1)
    if DTD_MARKUP.search(data):
        raise FeedError("feeds that declare a DTD or XML entities are not accepted")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise FeedError(f"not a valid feed (XML error: {exc})") from exc
    strikes = []
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] != "item":
            continue
        values = {child.tag.rsplit("}", 1)[-1]: "".join(child.itertext()) for child in item}
        found = _fields(values.get("description", ""))
        for key, value in _fields(values.get("title", "")).items():
            found.setdefault(key, value)
        start = _date(found.get("start", ""))
        end = _date(found.get("end", "")) or start
        strikes.append(Strike(start, end, found.get("sector", ""), found.get("relevance", ""),
                              found.get("region", ""), found.get("province", ""), found.get("unions", ""),
                              found.get("category", ""), found.get("mode", ""), found.get("proclaimed", ""),
                              values.get("guid", "")))
    strikes.sort(key=lambda s: (s.start or date.max, s.sector))
    return strikes


def filter_strikes(strikes: list[Strike], region: str = "", province: str = "", sector: str = "",
                   start: date | None = None, end: date | None = None, include_national: bool = True) -> list[Strike]:
    """The strikes of a place / sector / period (national strikes count for every place when include_national)."""
    kept = []
    for strike in strikes:
        if start and strike.end and strike.end < start:
            continue
        if end and strike.start and strike.start > end:
            continue
        if sector and fold(sector) not in fold(f"{strike.sector} {strike.category}"):
            continue
        place_ok = True
        if region or province:
            national = include_national and strike.national
            in_region = not region or fold(region) in fold(strike.region)
            all_provinces = fold(strike.province) in ("", "tutte")
            in_province = not province or fold(province) in fold(strike.province) or all_provinces
            place_ok = national or (in_region and in_province)
        if place_ok:
            kept.append(strike)
    return kept


def render(strikes: list[Strike], limit: int = 60) -> str:
    if not strikes:
        return "No announced strike matches."
    lines = []
    for strike in strikes[:limit]:
        when = strike.start.isoformat() if strike.start else "?"
        if strike.end and strike.end != strike.start:
            when += f" → {strike.end.isoformat()}"
        place = strike.region if strike.national else f"{strike.region} / {strike.province}".strip(" /")
        lines.append(f"- {when} | {strike.sector} | {strike.relevance} ({place}) | {strike.category}")
        details = [part for part in (strike.mode, f"unions: {strike.unions}" if strike.unions else "") if part]
        if details:
            lines.append("  " + " — ".join(details))
    if len(strikes) > limit:
        lines.append(f"… {len(strikes) - limit} more")
    return "\n".join(lines)


def _stable_key(strike: Strike) -> str:
    """A uid that is the same at every export of the same strike (id() changed at every run: duplicates in the
    calendar that imports the file twice)."""
    import hashlib

    fields = "|".join(str(v) for v in (strike.start, strike.end, strike.sector, strike.relevance, strike.region,
                                        strike.province, strike.category))
    return hashlib.sha1(fields.encode("utf-8")).hexdigest()[:16]


def ics_events(strikes: list[Strike]) -> list[dict]:
    """All-day events for engine/formats/pim/ics.py write_calendar (the end is exclusive: the day after the last one)."""
    events = []
    for strike in strikes:
        if not strike.start:
            continue
        last = strike.end or strike.start
        events.append({"summary": f"Sciopero {strike.sector} ({strike.relevance})".strip(),
                       "start": strike.start.isoformat(), "end": (last + timedelta(days=1)).isoformat(),
                       "location": ", ".join(p for p in (strike.province, strike.region) if p and fold(p) != "tutte"),
                       "description": "\n".join(p for p in (strike.category, strike.mode,
                                                            f"Sindacati: {strike.unions}" if strike.unions else "",
                                                            f"Fonte: {STRIKES_PAGE}") if p),
                       "uid": f"strike-{re.sub(r'[^0-9A-Za-z]+', '-', strike.id or _stable_key(strike))}@carlegid"})
    return events


def today() -> date:
    return datetime.now().date()
