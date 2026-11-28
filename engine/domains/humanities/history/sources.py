"""
Online sources of the History agent: Wikipedia, Wikidata, Internet Archive and Europeana.

Every request goes through the HTTP layer of the scientific databases (engine/integrations/science_databases/client.py Session: the same
outbound policy as fetch_webpage, public sites only for network users, a polite rate per service, a bounded size),
AFTER the tool has declared the service with engine/domains/framework/online.ensure_online. Each answer gives the URL of
every item so the model cites it; the URLs are also registered as the turn's sources (numbered citations).

  wikipedia     search (MediaWiki API) + the summary of the best page (REST summary), any language edition
  wikidata      entity search + the dated statements of an entity (birth / death, inception / dissolution, start /
                end, point in time) with their PRECISION (day ... century) and CALENDAR MODEL (Gregorian / Julian)
                as Wikidata states them: a date is never rounded or completed by CarlEgid
  archive       Internet Archive advanced search (books, documents, maps, audio): identifier, title, year, creator
  europeana     Europeana search API (cultural heritage of European archives, libraries, museums): needs a free API
                key (env CARLEGID_EUROPEANA_KEY or data/secrets/europeana_key), with its rights statement per item
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIDATA_ENTITY = "https://www.wikidata.org/wiki/Special:EntityData/{id}.json"
ARCHIVE_SEARCH = "https://archive.org/advancedsearch.php"
EUROPEANA_SEARCH = "https://api.europeana.eu/record/v2/search.json"
EUROPEANA_KEY_FILE, EUROPEANA_KEY_ENV = "europeana_key", "CARLEGID_EUROPEANA_KEY"
LANGUAGE = re.compile(r"^[a-z]{2,3}(?:-[a-z]+)?$")
ENTITY = re.compile(r"^Q\d{1,12}$")
DATE_PROPERTIES = {"P569": "birth", "P570": "death", "P571": "inception", "P576": "dissolved / abolished",
                   "P580": "start", "P582": "end", "P585": "point in time", "P577": "publication"}
PRECISION = {14: "second", 13: "minute", 12: "hour", 11: "day", 10: "month", 9: "year", 8: "decade", 7: "century",
             6: "millennium"}
CALENDARS = {"Q1985727": "Gregorian", "Q1985786": "Julian"}


class SourceError(ValueError):
    """The query cannot be made (the text says why)."""


def _clean(text: Any, limit: int = 400) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(text or "")).split())[:limit]


def language(value: str) -> str:
    text = str(value or "en").strip().lower()
    if not LANGUAGE.match(text):
        raise SourceError(f"not a Wikipedia language code: {value!r}")
    return text


# --------------------------------------------------------------------------- #
# Wikipedia
# --------------------------------------------------------------------------- #

async def wikipedia(session, query: str, lang: str = "en", limit: int = 5) -> tuple[str, list[tuple[str, str]]]:
    lang = language(lang)
    api = f"https://{lang}.wikipedia.org/w/api.php"
    found = (await session.get("wikipedia", api, params={"action": "query", "list": "search", "srsearch": query,
                                                         "srlimit": max(1, min(limit, 10)), "format": "json"})).json()
    hits = ((found.get("query") or {}).get("search") or [])
    if not hits:
        return f"Wikipedia ({lang}): nothing found for {query!r}.", []
    links = []
    lines = [f"Wikipedia ({lang}) search {query!r}:"]
    for hit in hits:
        title = str(hit.get("title") or "")
        url = f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        links.append((url, title))
        lines.append(f"- {title}: {_clean(hit.get('snippet'), 200)} ({url})")
    best = links[0][1]
    summary = (await session.get("wikipedia", f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
                                 + quote(best.replace(" ", "_"), safe=""), accept_status=(404,))).json()
    if summary.get("extract"):
        lines.append(f"\nSummary of {best!r} (Wikipedia, a tertiary source: check its references):\n"
                     + _clean(summary.get("extract"), 3000))
    return "\n".join(lines), links


# --------------------------------------------------------------------------- #
# Wikidata
# --------------------------------------------------------------------------- #

def wikidata_time(value: dict) -> str:
    """'+1813-10-10T00:00:00Z' precision 11 Gregorian -> '1813-10-10 (day, Gregorian)'; BC years kept as written."""
    raw = str(value.get("time") or "")
    match = re.match(r"^([+-])(\d+)-(\d\d)-(\d\d)", raw)
    if not match:
        return raw
    sign, year, month, day = match.groups()
    precision = int(value.get("precision") or 0)
    year_text = f"{int(year)} BC" if sign == "-" else str(int(year))
    if precision >= 11:
        text = f"{year_text}-{month}-{day}" if sign == "+" else f"{day}-{month} {year_text}"
    elif precision == 10:
        text = f"{year_text}-{month}" if sign == "+" else f"{month} {year_text}"
    else:
        text = year_text
    model = str(value.get("calendarmodel") or "").rsplit("/", 1)[-1]
    return f"{text} ({PRECISION.get(precision, f'precision {precision}')}, {CALENDARS.get(model, model or '?')})"


async def wikidata(session, query: str, lang: str = "en") -> tuple[str, list[tuple[str, str]]]:
    lang = language(lang)
    entity = query.strip().upper() if ENTITY.match(query.strip().upper()) else ""
    links = []
    lines = []
    if not entity:
        found = (await session.get("wikidata", WIKIDATA_API, params={
            "action": "wbsearchentities", "search": query, "language": lang, "uselang": lang, "format": "json",
            "limit": 5})).json()
        hits = found.get("search") or []
        if not hits:
            return f"Wikidata: nothing found for {query!r}.", []
        lines.append(f"Wikidata search {query!r}:")
        for hit in hits:
            url = f"https://www.wikidata.org/wiki/{hit.get('id')}"
            links.append((url, str(hit.get("label") or hit.get("id"))))
            lines.append(f"- {hit.get('id')} {hit.get('label', '')}: {_clean(hit.get('description'), 160)} ({url})")
        entity = str(hits[0].get("id"))
    data = (await session.get("wikidata", WIKIDATA_ENTITY.format(id=entity))).json()
    record = (data.get("entities") or {}).get(entity) or next(iter((data.get("entities") or {}).values()), {})
    labels = record.get("labels") or {}
    label = (labels.get(lang) or labels.get("en") or {}).get("value", entity)
    url = f"https://www.wikidata.org/wiki/{entity}"
    links.append((url, label))
    lines.append(f"\nDated statements of {entity} {label} ({url}):")
    claims = record.get("claims") or {}
    for prop, name in DATE_PROPERTIES.items():
        for claim in claims.get(prop, [])[:3]:
            value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(value, dict):
                sources = len(claim.get("references") or [])
                lines.append(f"- {name} ({prop}): {wikidata_time(value)}; rank {claim.get('rank', '?')}; "
                             f"{sources} reference(s) on Wikidata")
    if len(lines) and lines[-1].startswith("\nDated"):
        lines.append("- no dated statement")
    return "\n".join(lines), links


# --------------------------------------------------------------------------- #
# Internet Archive and Europeana
# --------------------------------------------------------------------------- #

async def internet_archive(session, query: str, limit: int = 10) -> tuple[str, list[tuple[str, str]]]:
    params = [("q", query), ("rows", max(1, min(limit, 50))), ("output", "json"), ("page", 1)]
    params += [("fl[]", field) for field in ("identifier", "title", "year", "creator", "mediatype")]
    found = (await session.get("archive", ARCHIVE_SEARCH, params=params)).json()
    docs = ((found.get("response") or {}).get("docs") or [])
    if not docs:
        return f"Internet Archive: nothing found for {query!r}.", []
    links, lines = [], [f"Internet Archive search {query!r} ({(found.get('response') or {}).get('numFound', '?')} "
                        "items):"]
    for doc in docs:
        url = f"https://archive.org/details/{quote(str(doc.get('identifier') or ''))}"
        creator = doc.get("creator")
        creator = ", ".join(creator) if isinstance(creator, list) else creator
        links.append((url, _clean(doc.get("title"), 160)))
        lines.append(f"- {_clean(doc.get('title'), 160)} ({doc.get('year', 'n.d.')}; {creator or 'unknown author'}; "
                     f"{doc.get('mediatype', '')}) {url}")
    return "\n".join(lines), links


async def europeana(session, query: str, key: str, limit: int = 10) -> tuple[str, list[tuple[str, str]]]:
    if not key:
        raise SourceError(f"Europeana needs a free API key (https://pro.europeana.eu/page/get-api): the user puts it "
                          f"in the environment variable {EUROPEANA_KEY_ENV} or in data/secrets/{EUROPEANA_KEY_FILE}.")
    found = (await session.get("europeana", EUROPEANA_SEARCH, params={"wskey": key, "query": query,
                                                                      "rows": max(1, min(limit, 50))})).json()
    items = found.get("items") or []
    if not items:
        return f"Europeana: nothing found for {query!r}.", []
    links, lines = [], [f"Europeana search {query!r} ({found.get('totalResults', '?')} items):"]
    for item in items:
        title = _clean((item.get("title") or [""])[0], 160)
        url = str(item.get("guid") or "").split("?")[0]
        provider = _clean((item.get("dataProvider") or [""])[0], 80)
        rights = _clean((item.get("rights") or [""])[0], 80)
        year = (item.get("year") or [""])[0]
        links.append((url, title))
        lines.append(f"- {title} ({year or 'n.d.'}; {provider}; rights {rights or '?'}) {url}")
    return "\n".join(lines), links
