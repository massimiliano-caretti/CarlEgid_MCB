"""
Literature search on the public scholarly APIs, the snowball and the verification of references.

Every request goes through the HTTP layer of the scientific databases (engine/integrations/science_databases/client.py Session: the outbound
policy of fetch_webpage, a polite rate per service, a bounded size) AFTER the tool has declared the service with
engine/domains/framework/online.ensure_online. The answers are turned into one record per work:

    {"title", "authors": [..], "year", "venue", "doi", "arxiv", "pmid", "openalex", "s2", "url", "citations",
     "retracted", "sources": ["openalex", ...]}

and deduplicated by DOI, then arXiv id, then normalised title + year (the citation count kept is the highest one
found, every source that returned the work is listed).

  arxiv            export.arxiv.org Atom API (one request every 3 s)
  semantic_scholar api.semanticscholar.org graph API (optional free key: header x-api-key)
  openalex         api.openalex.org works (the contact e-mail, when set, joins the polite pool)
  crossref         api.crossref.org works (idem); "updated-by" retraction notices flagged
  dblp             dblp.org publication search
  pubmed           NCBI E-utilities esearch + esummary

verify() checks ONE reference: by DOI (Crossref, then OpenAlex), by arXiv id, else by title (Crossref, then
OpenAlex); a title found only with a low similarity is NOT FOUND, and a DOI that resolves to another title is a
MISMATCH. Retractions come from Crossref (the Retraction Watch data are in Crossref since 2023: "updated-by" with
type "retraction") and OpenAlex (is_retracted). Nothing is ever completed by guessing.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import quote

from engine.domains.science.academic.bibliography import normal_doi, plain

ARXIV_API = "https://export.arxiv.org/api/query"
S2_API = "https://api.semanticscholar.org/graph/v1"
OPENALEX_API = "https://api.openalex.org"
CROSSREF_API = "https://api.crossref.org"
DBLP_API = "https://dblp.org/search/publ/api"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"
ARXIV_ID = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.IGNORECASE)
S2_FIELDS = "title,authors,year,venue,externalIds,citationCount,url"
SOURCES = ("openalex", "crossref", "arxiv", "semantic_scholar", "dblp", "pubmed")
TITLE_MATCH = 0.90                 # similarity of normalised titles to call a search hit the same work


class ScholarlyError(ValueError):
    """A query that cannot be made (the text says why)."""


def similarity(a: str, b: str) -> float:
    left, right = plain(a), plain(b)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def _record(**values) -> dict:
    record = {"title": "", "authors": [], "year": "", "venue": "", "doi": "", "arxiv": "", "pmid": "", "openalex": "",
              "s2": "", "url": "", "citations": None, "retracted": False, "sources": []}
    record.update({k: v for k, v in values.items() if v not in (None, "")})
    record["doi"] = normal_doi(record["doi"]) if record["doi"] else ""
    record["title"] = " ".join(str(record["title"]).split())
    return record


def _mailto(contact: str) -> dict:
    return {"mailto": contact} if contact and "@" in contact else {}


# --------------------------------------------------------------------------- #
# Parsers of each service (pure: tested on saved answers)
# --------------------------------------------------------------------------- #

def parse_arxiv(data: bytes) -> list[dict]:
    from xml.etree.ElementTree import ParseError

    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except (UnsafeDocument, ParseError) as exc:
        raise ScholarlyError(f"the arXiv answer is not usable XML: {exc}") from exc
    records = []
    for entry in root.findall(f"{ATOM}entry"):
        raw_id = (entry.findtext(f"{ATOM}id") or "").rsplit("/abs/", 1)[-1]
        paper = re.sub(r"v\d+$", "", raw_id.strip())
        if not paper:
            continue
        published = entry.findtext(f"{ATOM}published") or ""
        records.append(_record(
            title=entry.findtext(f"{ATOM}title") or "", year=published[:4], venue="arXiv",
            authors=[(a.findtext(f"{ATOM}name") or "").strip() for a in entry.findall(f"{ATOM}author")],
            doi=entry.findtext(f"{ARXIV_NS}doi") or "", arxiv=paper, url=f"https://arxiv.org/abs/{paper}",
            sources=["arxiv"]))
    return records


def parse_s2(item: dict) -> dict:
    ids = item.get("externalIds") or {}
    return _record(title=item.get("title") or "", year=str(item.get("year") or ""), venue=item.get("venue") or "",
                   authors=[str(a.get("name") or "") for a in item.get("authors") or []], doi=ids.get("DOI") or "",
                   arxiv=ids.get("ArXiv") or "", pmid=str(ids.get("PubMed") or ""), s2=item.get("paperId") or "",
                   url=item.get("url") or "", citations=item.get("citationCount"), sources=["semantic_scholar"])


def parse_openalex(work: dict) -> dict:
    ids = work.get("ids") or {}
    location = (work.get("primary_location") or {}).get("source") or {}
    arxiv = ""
    for loc in work.get("locations") or []:
        # the whole id, old style too (hep-th/9711200 was cut to "hep-th", merging papers) (review 2026-10-29)
        match = re.search(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+)", str((loc or {}).get("landing_page_url") or ""))
        paper = ARXIV_ID.match(match.group(1).removesuffix(".pdf")) if match else None
        if paper:
            arxiv = paper.group(1)
            break
    return _record(title=work.get("display_name") or work.get("title") or "",
                   year=str(work.get("publication_year") or ""), venue=location.get("display_name") or "",
                   authors=[str(((a or {}).get("author") or {}).get("display_name") or "")
                            for a in work.get("authorships") or []],
                   doi=work.get("doi") or "", arxiv=arxiv,
                   pmid=str(ids.get("pmid") or "").rsplit("/", 1)[-1],
                   openalex=str(work.get("id") or "").rsplit("/", 1)[-1], url=work.get("id") or "",
                   citations=work.get("cited_by_count"), retracted=bool(work.get("is_retracted")),
                   sources=["openalex"])


def crossref_retraction(item: dict) -> str:
    """'' or the DOI / label of the retraction notice of a Crossref work."""
    for update in item.get("updated-by") or []:
        if str((update or {}).get("type") or "").lower() in ("retraction", "removal", "withdrawal"):
            return str(update.get("DOI") or update.get("label") or "retraction notice")
    return ""


def parse_crossref(item: dict) -> dict:
    year = ""
    for key in ("published", "published-print", "published-online", "issued", "created"):
        parts = ((item.get(key) or {}).get("date-parts") or [[None]])[0]
        if parts and parts[0]:
            year = str(parts[0])
            break
    authors = []
    for author in item.get("author") or []:
        name = " ".join(x for x in (author.get("given"), author.get("family")) if x) or author.get("name") or ""
        authors.append(str(name))
    return _record(title=(item.get("title") or [""])[0], year=year, venue=(item.get("container-title") or [""])[0],
                   authors=authors, doi=item.get("DOI") or "", url=item.get("URL") or "",
                   citations=item.get("is-referenced-by-count"), retracted=bool(crossref_retraction(item)),
                   sources=["crossref"])


def parse_dblp(hit: dict) -> dict:
    info = hit.get("info") or {}
    authors = (info.get("authors") or {}).get("author") or []
    if isinstance(authors, dict):
        authors = [authors]
    names = [re.sub(r"\s+\d{4}$", "", str(a.get("text") if isinstance(a, dict) else a)) for a in authors]
    return _record(title=str(info.get("title") or "").rstrip("."), year=str(info.get("year") or ""),
                   venue=str(info.get("venue") or ""), authors=names, doi=str(info.get("doi") or ""),
                   url=str(info.get("ee") or info.get("url") or ""), sources=["dblp"])


def parse_pubmed(summary: dict) -> list[dict]:
    result = summary.get("result") or {}
    records = []
    for uid in result.get("uids") or []:
        item = result.get(uid) or {}
        doi = next((a.get("value") for a in item.get("articleids") or [] if a.get("idtype") == "doi"), "")
        records.append(_record(title=str(item.get("title") or "").rstrip("."),
                               year=(re.search(r"\d{4}", str(item.get("pubdate") or "")) or [""])[0],
                               venue=item.get("fulljournalname") or item.get("source") or "",
                               authors=[str(a.get("name") or "") for a in item.get("authors") or []],
                               doi=doi or "", pmid=str(uid), url=f"https://pubmed.ncbi.nlm.nih.gov/{uid}/",
                               sources=["pubmed"]))
    return records


# --------------------------------------------------------------------------- #
# Deduplication
# --------------------------------------------------------------------------- #

def _keys(record: dict) -> list[str]:
    keys = []
    if record["doi"]:
        keys.append("doi:" + record["doi"])
    if record["arxiv"]:
        keys.append("arxiv:" + record["arxiv"].lower())
    title = plain(record["title"])
    if title:
        keys.append(f"title:{title}|{record['year']}")
    return keys


def merge(records: list[dict]) -> list[dict]:
    """One record per work, in order of first appearance: identifiers and citation counts merged, sources joined."""
    merged: list[dict] = []
    index: dict[str, int] = {}
    for record in records:
        where = next((index[k] for k in _keys(record) if k in index), None)
        if where is None:
            merged.append(dict(record, sources=list(record["sources"]), authors=list(record["authors"])))
            where = len(merged) - 1
        else:
            target = merged[where]
            for name in ("title", "year", "venue", "doi", "arxiv", "pmid", "openalex", "s2", "url"):
                if not target[name] and record[name]:
                    target[name] = record[name]
            if not target["authors"]:
                target["authors"] = list(record["authors"])
            counts = [c for c in (target["citations"], record["citations"]) if isinstance(c, int)]
            target["citations"] = max(counts) if counts else None
            target["retracted"] = target["retracted"] or record["retracted"]
            target["sources"] += [s for s in record["sources"] if s not in target["sources"]]
        for key in _keys(merged[where]):
            index.setdefault(key, where)
    return merged


def format_record(record: dict, number: int | None = None) -> str:
    authors = record["authors"]
    who = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    ids = [f"doi:{record['doi']}" if record["doi"] else "", f"arXiv:{record['arxiv']}" if record["arxiv"] else "",
           f"PMID:{record['pmid']}" if record["pmid"] else "", record["openalex"]]
    cited = f"cited {record['citations']}" if isinstance(record["citations"], int) else "citations n/a"
    flag = " RETRACTED" if record["retracted"] else ""
    head = f"{number}. " if number is not None else "- "
    return (f"{head}{record['title'] or '(no title)'} - {who or 'unknown authors'} ({record['year'] or 'n.d.'}"
            f"{', ' + record['venue'] if record['venue'] else ''}) | {cited} | {' '.join(i for i in ids if i)} | "
            f"from {', '.join(record['sources'])}{flag}" + (f" | {record['url']}" if record["url"] else ""))


def to_bibtex_entry(record: dict) -> dict:
    """A bibliography entry (engine/domains/science/academic/bibliography) from a VERIFIED record: only its own fields."""
    from engine.domains.science.academic.bibliography import make_key

    kind = "misc" if not record["venue"] or "arxiv" in record["venue"].lower() else (
        "inproceedings" if re.search(r"conference|proceedings|symposium|workshop", record["venue"], re.I) else "article")
    fields: dict[str, str] = {"title": record["title"]}
    if record["authors"]:
        fields["author"] = " and ".join(record["authors"])
    if record["year"]:
        fields["year"] = record["year"]
    if record["venue"] and kind != "misc":
        fields["booktitle" if kind == "inproceedings" else "journal"] = record["venue"]
    if record["doi"]:
        fields["doi"] = record["doi"]
    if record["arxiv"]:
        fields.update({"eprint": record["arxiv"], "archiveprefix": "arXiv"})
    if record["url"] and not record["doi"]:
        fields["url"] = record["url"]
    entry = {"type": kind, "key": "", "fields": fields}
    entry["key"] = make_key({"fields": {**fields, "author": " and ".join(
        f"{a.split()[-1]}, {' '.join(a.split()[:-1])}" for a in record["authors"] if a.split())}})
    return entry


# --------------------------------------------------------------------------- #
# Requests (session = engine/integrations/science_databases/client.Session)
# --------------------------------------------------------------------------- #

async def search_arxiv(session, query: str, limit: int) -> list[dict]:
    search = query if re.match(r"^(all|ti|au|abs|cat|id):", query) else f"all:{query}"
    fetched = await session.get("arxiv", ARXIV_API, params={"search_query": search, "start": 0,
                                                            "max_results": limit, "sortBy": "relevance"})
    return parse_arxiv(fetched.data)


async def get_arxiv(session, paper: str) -> list[dict]:
    match = ARXIV_ID.match(paper.strip())
    if not match:
        raise ScholarlyError(f"invalid arXiv id {paper!r} (e.g. 2301.01234)")
    fetched = await session.get("arxiv", ARXIV_API, params={"id_list": match.group(1), "max_results": 1})
    return parse_arxiv(fetched.data)


async def search_s2(session, query: str, limit: int, key: str = "") -> list[dict]:
    fetched = await session.get("semantic_scholar", f"{S2_API}/paper/search",
                                params={"query": query, "limit": limit, "fields": S2_FIELDS},
                                headers={"x-api-key": key} if key else None)
    return [parse_s2(item) for item in fetched.json_object().get("data") or []]


async def search_openalex(session, query: str, limit: int, contact: str = "") -> list[dict]:
    fetched = await session.get("openalex", f"{OPENALEX_API}/works",
                                params={"search": query, "per-page": limit, **_mailto(contact)})
    return [parse_openalex(work) for work in fetched.json_object().get("results") or []]


async def search_crossref(session, query: str, limit: int, contact: str = "") -> list[dict]:
    fetched = await session.get("crossref", f"{CROSSREF_API}/works",
                                params={"query.bibliographic": query, "rows": limit, **_mailto(contact)})
    return [parse_crossref(item) for item in (fetched.json_object().get("message") or {}).get("items") or []]


async def search_dblp(session, query: str, limit: int) -> list[dict]:
    fetched = await session.get("dblp", DBLP_API, params={"q": query, "format": "json", "h": limit})
    hits = ((fetched.json_object().get("result") or {}).get("hits") or {}).get("hit") or []
    return [parse_dblp(hit) for hit in hits]


async def search_pubmed(session, query: str, limit: int) -> list[dict]:
    found = await session.get("pubmed", f"{EUTILS}/esearch.fcgi", rate_key="ncbi",
                              params={"db": "pubmed", "term": query, "retmode": "json", "retmax": limit})
    ids = (found.json_object().get("esearchresult") or {}).get("idlist") or []
    if not ids:
        return []
    summary = await session.get("pubmed", f"{EUTILS}/esummary.fcgi", rate_key="ncbi",
                                params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"})
    return parse_pubmed(summary.json_object())


async def search(session, source: str, query: str, limit: int, contact: str = "", s2_key: str = "") -> list[dict]:
    if source == "arxiv":
        return await search_arxiv(session, query, limit)
    if source == "semantic_scholar":
        return await search_s2(session, query, limit, s2_key)
    if source == "openalex":
        return await search_openalex(session, query, limit, contact)
    if source == "crossref":
        return await search_crossref(session, query, limit, contact)
    if source == "dblp":
        return await search_dblp(session, query, limit)
    if source == "pubmed":
        return await search_pubmed(session, query, limit)
    raise ScholarlyError(f"unknown source {source!r}: {', '.join(SOURCES)}")


def openalex_id(identifier: str) -> str:
    """The OpenAlex path of a DOI / arXiv id / OpenAlex W-id / PMID ('doi:10.1/x', 'W123', 'pmid:1')."""
    text = identifier.strip()
    if re.fullmatch(r"W\d+", text, re.IGNORECASE):
        return text.upper()
    doi = normal_doi(text)
    if doi:
        return "doi:" + doi
    match = ARXIV_ID.match(text)
    if match:
        return "doi:" + f"10.48550/arxiv.{match.group(1)}".lower()
    if re.fullmatch(r"(?:pmid:)?\d{5,9}", text, re.IGNORECASE):
        return "pmid:" + text.split(":")[-1]
    raise ScholarlyError(f"not a DOI, arXiv id, PMID or OpenAlex id: {identifier!r}")


async def work(session, identifier: str, contact: str = "") -> dict:
    fetched = await session.get("openalex", f"{OPENALEX_API}/works/{quote(openalex_id(identifier), safe=':')}",
                                params=_mailto(contact), accept_status=(404,))
    if fetched.status == 404:
        raise ScholarlyError(f"{identifier}: NOT FOUND on OpenAlex")
    return fetched.json_object()


async def snowball(session, identifier: str, direction: str, limit: int, contact: str = "") -> tuple[dict, list[dict]]:
    """(the seed work, its references or the works citing it) from OpenAlex, most cited first."""
    seed = await work(session, identifier, contact)
    seed_id = str(seed.get("id") or "").rsplit("/", 1)[-1]
    if direction == "references":
        referenced = [str(r).rsplit("/", 1)[-1] for r in seed.get("referenced_works") or []]
        if not referenced:
            return parse_openalex(seed), []
        fetched = await session.get("openalex", f"{OPENALEX_API}/works", params={
            "filter": "openalex:" + "|".join(referenced[:100]), "per-page": min(limit, 100),
            "sort": "cited_by_count:desc", **_mailto(contact)})
    elif direction == "cited_by":
        fetched = await session.get("openalex", f"{OPENALEX_API}/works", params={
            "filter": f"cites:{seed_id}", "per-page": min(limit, 100), "sort": "cited_by_count:desc",
            **_mailto(contact)})
    else:
        raise ScholarlyError("direction: references or cited_by")
    return parse_openalex(seed), [parse_openalex(w) for w in fetched.json_object().get("results") or []]


# --------------------------------------------------------------------------- #
# Verification of one reference
# --------------------------------------------------------------------------- #

async def crossref_doi(session, doi: str, contact: str = "") -> dict | None:
    fetched = await session.get("crossref", f"{CROSSREF_API}/works/{quote(doi, safe='/')}", params=_mailto(contact),
                                accept_status=(404,))
    if fetched.status == 404:
        return None
    return fetched.json_object().get("message") or {}


async def verify(session, reference: dict, contact: str = "", online_ok=None) -> dict:
    """
    reference: {"key", "title", "doi", "arxiv", "year", "authors"}. Returns {"key", "status", "detail", "record"}:
    status VERIFIED / MISMATCH / NOT FOUND / RETRACTED (retracted wins over verified). `online_ok(service)` is
    awaited before the first contact of each service (the declaration of online.ensure_online); it returns "" or
    a refusal.
    """
    async def allowed(service: str) -> bool:
        return online_ok is None or not await online_ok(service)

    title = str(reference.get("title") or "")
    doi = normal_doi(reference.get("doi") or "")
    record = None
    detail = ""
    if doi and await allowed("crossref"):
        openalex_asked = False
        item = await crossref_doi(session, doi, contact)
        if item is not None:
            record = parse_crossref(item)
            notice = crossref_retraction(item)
            if notice:
                detail = f"retraction notice {notice}"
        elif openalex_asked := await allowed("openalex"):
            try:
                record = parse_openalex(await work(session, doi, contact))
            except ScholarlyError:
                record = None
        if record is None:
            # OpenAlex is named only when it was asked (review 2026-10-29)
            where = "is registered neither on Crossref nor on OpenAlex" if openalex_asked else \
                "is not registered on Crossref (OpenAlex not consulted)"
            return {"key": reference.get("key"), "status": "NOT FOUND", "detail": f"the DOI {doi} {where}",
                    "record": None}
    elif reference.get("arxiv") and await allowed("arxiv"):
        found = await get_arxiv(session, str(reference["arxiv"]))
        record = found[0] if found else None
        if record is None:
            return {"key": reference.get("key"), "status": "NOT FOUND",
                    "detail": f"arXiv:{reference['arxiv']} does not exist", "record": None}
    elif title:
        query = title + (" " + reference["authors"][0] if reference.get("authors") else "")
        candidates = []
        if await allowed("crossref"):
            candidates += await search_crossref(session, query, 5, contact)
        best = max(candidates, key=lambda r: similarity(r["title"], title), default=None)
        if (best is None or similarity(best["title"], title) < TITLE_MATCH) and await allowed("openalex"):
            candidates += await search_openalex(session, title, 5, contact)
            best = max(candidates, key=lambda r: similarity(r["title"], title), default=None)
        if best is None or similarity(best["title"], title) < TITLE_MATCH:
            closest = f" (closest: {best['title']!r}, similarity {similarity(best['title'], title):.2f})" if best else ""
            return {"key": reference.get("key"), "status": "NOT FOUND",
                    "detail": f"no record with this title on Crossref / OpenAlex{closest}", "record": None}
        record = best
    else:
        return {"key": reference.get("key"), "status": "NOT FOUND", "detail": "no DOI, arXiv id or title to check",
                "record": None}
    if title and record["title"] and similarity(record["title"], title) < TITLE_MATCH:
        return {"key": reference.get("key"), "status": "MISMATCH",
                "detail": f"the identifier points to {record['title']!r} ({record['year']}), not to {title!r}",
                "record": record}
    year = str(reference.get("year") or "")
    notes = []
    if year and record["year"] and year != record["year"]:
        notes.append(f"year {year} in the bibliography, {record['year']} in the record")
    if not doi and record["doi"]:
        notes.append(f"DOI found: {record['doi']} (add it)")
    if record["retracted"]:
        return {"key": reference.get("key"), "status": "RETRACTED",
                "detail": "; ".join([detail or "flagged as retracted", *notes]), "record": record}
    return {"key": reference.get("key"), "status": "VERIFIED", "detail": "; ".join(notes), "record": record}


def reference_of(entry: dict) -> dict:
    """The verification input of a bibliography entry."""
    from engine.domains.science.academic.bibliography import arxiv_id, split_authors, year_of

    fields = entry["fields"]
    return {"key": entry["key"], "title": re.sub(r"[{}]", "", fields.get("title", "")), "doi": fields.get("doi", ""),
            "arxiv": arxiv_id(entry), "year": year_of(entry),
            "authors": [family for family, _ in split_authors(fields.get("author", ""))]}


def summary_line(result: dict[str, Any]) -> str:
    record = result.get("record") or {}
    source = f" [{', '.join(record.get('sources') or [])}]" if record else ""
    return f"- {result['key']}: {result['status']}{source}" + (f" - {result['detail']}" if result["detail"] else "")
