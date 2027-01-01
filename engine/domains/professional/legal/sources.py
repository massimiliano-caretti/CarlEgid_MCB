"""
Official sources of the acts in force: Normattiva (Italian law, the version valid at a date) and EUR-Lex (EU law).

Addresses (built here, unit-tested, no network):
  Normattiva  the NIR URN of the act, resolved by https://www.normattiva.it/uri-res/N2Ls?<urn>; "~art<N>" selects
              one article and "!vig=<YYYY-MM-DD>" the version in force on that date (the multi-version database)
                urn:nir:stato:legge:1998-12-09;431~art2!vig=2020-01-01
  EUR-Lex     the CELEX number (sector 3: 3<year><R|L|D><number>) on
                https://eur-lex.europa.eu/legal-content/<LANG>/TXT/?uri=CELEX:32016R0679
              the consolidated text at a date is CELEX 0<year><R|L|D><number>-<YYYYMMDD> (an existing consolidation)

fetch_act() downloads the page (public, anonymous: only the act's identifier is sent, nothing of the user's
documents), turns the HTML into text, isolates the article asked for, and returns it with its citation line (act,
article, version date, address): the Legal agent cites only what this returned. An XML answer (Akoma Ntoso / NIR)
is read with engine/formats/legislation. The caller (the legal_source tool) declares the online use first (online.py).

Local files: version_at(paths, day) picks, among local versions of the same act (Akoma Ntoso / NIR), the one in
force on a date (the latest version date not after it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from engine.domains.professional.legal.citations import act_label, article_key

NORMATTIVA = "https://www.normattiva.it/uri-res/N2Ls?"
EURLEX = "https://eur-lex.europa.eu/legal-content/{lang}/TXT/?uri=CELEX:{celex}"
USER_AGENT = "CarlEgid/1.0 (local assistant; legal agent; reads public law texts)"
TRANSPORT: httpx.AsyncBaseTransport | None = None      # tests replace it (no real network in tests)
MAX_PAGE_BYTES = 8_000_000
MAX_ARTICLE_CHARS = 12000

# NIR kinds of act (urn:nir:stato:<kind>:<date>;<number>)
NIR_KINDS = {"legge": "legge", "l": "legge", "law": "legge", "dlgs": "decreto.legislativo",
             "decreto legislativo": "decreto.legislativo", "dl": "decreto.legge", "decreto legge": "decreto.legge",
             "dpr": "decreto.del.presidente.della.repubblica", "rd": "regio.decreto", "regio decreto": "regio.decreto",
             "dm": "decreto.ministeriale", "costituzione": "costituzione"}


@dataclass(frozen=True)
class Act:
    key: str                  # citation normal form (engine/domains/professional/legal/citations.py)
    label: str
    urn: str = ""             # Normattiva NIR URN (Italian acts)
    celex: str = ""           # EUR-Lex CELEX (EU acts)


# The acts asked most often by name (any other act: kind + date + number, or a CELEX)
ACTS = {
    "codice civile": Act("cc", "Codice civile", "urn:nir:stato:regio.decreto:1942-03-16;262"),
    "codice di procedura civile": Act("cpc", "Codice di procedura civile",
                                      "urn:nir:stato:regio.decreto:1940-10-28;1443"),
    "codice penale": Act("cp", "Codice penale", "urn:nir:stato:regio.decreto:1930-10-19;1398"),
    "codice di procedura penale": Act("cpp", "Codice di procedura penale",
                                      "urn:nir:stato:decreto.del.presidente.della.repubblica:1988-09-22;447"),
    "costituzione": Act("cost", "Costituzione della Repubblica italiana", "urn:nir:stato:costituzione:1947-12-27"),
    "codice del consumo": Act("dlgs:2005:206", "Codice del consumo (D.Lgs. 6 settembre 2005, n. 206)",
                              "urn:nir:stato:decreto.legislativo:2005-09-06;206"),
    "codice privacy": Act("dlgs:2003:196", "Codice in materia di protezione dei dati personali (D.Lgs. 196/2003)",
                          "urn:nir:stato:decreto.legislativo:2003-06-30;196"),
    "locazioni abitative": Act("l:1998:431", "L. 9 dicembre 1998, n. 431 (locazioni abitative)",
                               "urn:nir:stato:legge:1998-12-09;431"),
    "equo canone": Act("l:1978:392", "L. 27 luglio 1978, n. 392 (locazione di immobili urbani)",
                       "urn:nir:stato:legge:1978-07-27;392"),
    "statuto dei lavoratori": Act("l:1970:300", "L. 20 maggio 1970, n. 300 (Statuto dei lavoratori)",
                                  "urn:nir:stato:legge:1970-05-20;300"),
    "sospensione feriale": Act("l:1969:742", "L. 7 ottobre 1969, n. 742 (sospensione feriale dei termini)",
                               "urn:nir:stato:legge:1969-10-07;742"),
    "contratti di lavoro": Act("dlgs:2015:81", "D.Lgs. 15 giugno 2015, n. 81 (disciplina dei contratti di lavoro)",
                               "urn:nir:stato:decreto.legislativo:2015-06-15;81"),
    "gdpr": Act("eu:2016:679", "Regolamento (UE) 2016/679 (GDPR)", celex="32016R0679"),
}
ALIASES = {"c.c.": "codice civile", "cc": "codice civile", "civil code": "codice civile",
           "c.p.c.": "codice di procedura civile", "cpc": "codice di procedura civile",
           "c.p.": "codice penale", "cp": "codice penale", "c.p.p.": "codice di procedura penale",
           "cost": "costituzione", "constitution": "costituzione", "consumer code": "codice del consumo",
           "cod. consumo": "codice del consumo", "privacy code": "codice privacy", "l. 431/1998": "locazioni abitative",
           "legge 431/1998": "locazioni abitative", "l. 392/1978": "equo canone", "l. 300/1970": "statuto dei lavoratori",
           "l. 742/1969": "sospensione feriale", "d.lgs. 81/2015": "contratti di lavoro", "rgpd": "gdpr",
           "reg. ue 2016/679": "gdpr", "regolamento ue 2016/679": "gdpr"}


class SourceError(Exception):
    pass


def find_act(name: str) -> Act | None:
    text = " ".join(str(name or "").lower().split())
    text = ALIASES.get(text, text)
    return ACTS.get(text)


def nir_urn(kind: str, act_date: str, number: str = "") -> str:
    """'legge', '1998-12-09', '431' -> 'urn:nir:stato:legge:1998-12-09;431'."""
    nir = NIR_KINDS.get(" ".join(str(kind or "").lower().replace(".", " ").split()), "")
    if not nir:
        raise SourceError(f"unknown kind of act {kind!r}: one of {', '.join(sorted(set(NIR_KINDS)))}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(act_date or "")):
        raise SourceError("the date of the act is needed as YYYY-MM-DD (e.g. 1998-12-09 for L. 431/1998)")
    number = str(number or "").strip()
    if number and not re.fullmatch(r"\d{1,5}", number):
        raise SourceError(f"bad number of the act: {number!r}")
    return f"urn:nir:stato:{nir}:{act_date}" + (f";{number}" if number else "")


def normattiva_url(urn: str, article: str = "", version_date: str = "") -> str:
    """The Normattiva address of the act, of one article, at a date."""
    if not urn.startswith("urn:nir:"):
        raise SourceError(f"not a NIR URN: {urn!r}")
    suffix = ""
    if article:
        suffix += "~art" + article_key(article).replace("-", "")
    if version_date:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version_date):
            raise SourceError("version_date must be YYYY-MM-DD")
        suffix += f"!vig={version_date}"
    return NORMATTIVA + urn + suffix


def celex_number(kind: str, year: int, number: int) -> str:
    """('regulation', 2016, 679) -> '32016R0679'; directive L, decision D."""
    letter = {"regulation": "R", "regolamento": "R", "r": "R", "directive": "L", "direttiva": "L", "l": "L",
              "decision": "D", "decisione": "D", "d": "D"}.get(str(kind or "").lower())
    if not letter:
        raise SourceError("EU act kind: regulation, directive or decision")
    if not (1950 <= int(year) <= 2100 and 0 < int(number) < 10000):
        raise SourceError("bad EU act year / number")
    return f"3{int(year)}{letter}{int(number):04d}"


def eurlex_url(celex: str, language: str = "IT", consolidated_on: str = "") -> str:
    if not re.fullmatch(r"[0-9][0-9]{4}[A-Z][0-9]{4}(?:-[0-9]{8})?", celex):
        raise SourceError(f"not a CELEX number: {celex!r}")
    if consolidated_on:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", consolidated_on):
            raise SourceError("consolidated_on must be YYYY-MM-DD")
        celex = "0" + celex[1:] + "-" + consolidated_on.replace("-", "")
    return EURLEX.format(lang=(language or "IT").upper()[:2], celex=celex)


def _heading(article: str, eu: bool) -> re.Pattern:
    key = article_key(article)
    number, _, latin = key.partition("-")
    tail = rf"\s*[-‑]?\s*{latin}" if latin else r"(?!\s*[-‑]?\s*(?:bis|ter|quater|quinquies|sexies)\b)"
    word = r"(?:Articolo|Article|Art\.)" if eu else r"(?:Art\.|Articolo)"
    return re.compile(rf"(?:^|\n)\s*{word}\s*{number}{tail}\b", re.IGNORECASE)


def isolate_article(text: str, article: str, eu: bool = False) -> str:
    """The text of one article in a page's text: from its heading to the next article's heading ('' = not found)."""
    found = _heading(article, eu).search(text)
    if not found:
        return ""
    nxt = re.compile(r"\n\s*(?:Articolo|Article|Art\.)\s*\d+", re.IGNORECASE).search(text, found.end())
    body = text[found.start():nxt.start() if nxt else len(text)].strip()
    return body[:MAX_ARTICLE_CHARS]


def citation_line(act: Act | None, act_text: str, article: str, version_date: str, url: str) -> str:
    """The line the agent cites from: act, article, version, address."""
    label = act.label if act else act_text
    short = act_label(act.key) if act else ""
    parts = [f"Source: {label}"]
    if article:
        parts.append(f"art. {article_key(article)}" + (f" {short}" if short else ""))
    parts.append(f"version in force on {version_date}" if version_date else "current version (in force today)")
    parts.append(url)
    return " — ".join(parts)


def page_text(content: bytes, content_type: str) -> str:
    """Readable text of a downloaded page (HTML or plain); XML legislation is handled by the caller."""
    from engine.knowledge.loaders.documents import html_text

    raw = content.decode("utf-8", errors="replace")
    return html_text(raw) if "html" in content_type or "<html" in raw[:2000].lower() else raw


def _client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}, transport=TRANSPORT,
                             follow_redirects=True)


async def download(url: str, timeout: float = 30) -> tuple[bytes, str]:
    async with _client(timeout) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise SourceError(f"the source could not be reached: {exc}") from exc
    if response.status_code != 200:
        raise SourceError(f"the source answered HTTP {response.status_code} for {url}")
    if len(response.content) > MAX_PAGE_BYTES:
        raise SourceError("the page is too large")
    return response.content, response.headers.get("content-type", "")


def _xml_article(content: bytes, article: str) -> str:
    from engine.formats.legislation import LegislationError, parse_legislation, render_view

    try:
        document = parse_legislation(content)
    except (LegislationError, ValueError):
        return ""
    return render_view(document, article=article, max_chars=MAX_ARTICLE_CHARS)


async def fetch_act(url: str, article: str = "", eu: bool = False, timeout: float = 30) -> tuple[str, bool]:
    """(text, isolated): the article's text when found (isolated True), else the beginning of the page."""
    content, content_type = await download(url, timeout)
    head = content[:400].lstrip().lower()
    if "xml" in content_type and "html" not in content_type or head.startswith(b"<?xml") and b"<html" not in head:
        view = _xml_article(content, article)
        if view:
            return view, bool(article)
    text = page_text(content, content_type)
    if article:
        body = isolate_article(text, article, eu)
        if body:
            return body, True
    return text[:MAX_ARTICLE_CHARS], False


def version_at(paths: list[Path], day: str) -> tuple[Path, object]:
    """Among local versions of one act, the one in force on `day` (latest version date not after it)."""
    from engine.formats.legislation import read_legislation

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(day or "")):
        raise SourceError("the date must be YYYY-MM-DD")
    versions = []
    for path in paths:
        document = read_legislation(path)
        versions.append(((document.version_date or document.date or ""), path, document))
    works = {doc.work for _, _, doc in versions if doc.work}
    if len(works) > 1:
        raise SourceError("the files are not versions of the same act: " + ", ".join(sorted(works)))
    valid = sorted((v for v in versions if v[0] and v[0] <= day), key=lambda v: v[0])
    if not valid:
        raise SourceError(f"no version in force on {day}: the earliest is "
                          + min((v[0] for v in versions if v[0]), default="unknown"))
    return valid[-1][1], valid[-1][2]
