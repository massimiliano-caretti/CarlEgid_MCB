"""
CN-5: the request side of scholarly.py (OpenAlex, Crossref, arXiv, PubMed, Semantic Scholar, DBLP), tested offline
with a recording session in place of engine/integrations/science_databases/client.Session. The parsers are tested on
saved answers in test_academic_engine.py; here: every source of SOURCES is reachable through search() with the
documented endpoint and parameters, the polite-pool contact and the Semantic Scholar key are sent only when set,
PubMed's two steps share the NCBI rate, identifiers are checked before any request, and the snowball asks OpenAlex
for the seed's references or citing works.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from engine.domains.science.academic import scholarly
from engine.domains.science.academic.scholarly import SOURCES, ScholarlyError

ARXIV_FEED = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2301.01234v2</id>'
              b'<title>A paper</title><published>2023-01-03</published><author><name>Ada L</name></author></entry></feed>')
ANSWERS = {
    "openalex": {"results": [{"id": "https://openalex.org/W1", "display_name": "A paper", "publication_year": 2023,
                              "doi": "https://doi.org/10.1/x", "cited_by_count": 4, "referenced_works": ["W2", "W3"]}]},
    "crossref": {"message": {"items": [{"title": ["A paper"], "DOI": "10.1/x", "issued": {"date-parts": [[2023]]}}]}},
    "semantic_scholar": {"data": [{"title": "A paper", "year": 2023, "externalIds": {"DOI": "10.1/x"}}]},
    "dblp": {"result": {"hits": {"hit": [{"info": {"title": "A paper.", "year": "2023",
                                                    "authors": {"author": {"text": "Ada L 0001"}}}}]}}},
}


class Fetched:
    def __init__(self, data: bytes, status: int = 200):
        self.data, self.status = data, status

    def json_object(self):
        return json.loads(self.data)


class Session:
    """Records every get(); answers by service (PubMed: esearch, then esummary)."""

    def __init__(self, pubmed_ids=("123",), status=200):
        self.calls: list[dict] = []
        self._pubmed_ids, self._status = list(pubmed_ids), status

    async def get(self, service, url, params=None, headers=None, rate_key=None, accept_status=()):
        self.calls.append({"service": service, "url": url, "params": dict(params or {}), "headers": headers,
                           "rate_key": rate_key})
        if self._status != 200 and self._status in accept_status:
            return Fetched(b"{}", self._status)
        if service == "arxiv":
            return Fetched(ARXIV_FEED)
        if service == "pubmed" and url.endswith("esearch.fcgi"):
            return Fetched(json.dumps({"esearchresult": {"idlist": self._pubmed_ids}}).encode())
        if service == "pubmed":
            return Fetched(json.dumps({"result": {"uids": self._pubmed_ids, **{
                uid: {"title": "A paper.", "pubdate": "2023 Jan"} for uid in self._pubmed_ids}}}).encode())
        if service == "openalex" and "/works/" in url:                  # one work by id
            return Fetched(json.dumps(ANSWERS["openalex"]["results"][0]).encode())
        return Fetched(json.dumps(ANSWERS[service]).encode())


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.mark.parametrize("source", SOURCES)
def test_every_source_answers_through_search(source):
    session = Session()
    records = run(scholarly.search(session, source, "graph neural networks", 5, contact="ada@example.org"))
    assert records and records[0]["title"] == "A paper" and source in records[0]["sources"]
    first = session.calls[0]
    assert first["service"] == source
    if source in ("openalex", "crossref"):
        assert first["params"]["mailto"] == "ada@example.org"            # the polite pool, only these two
    else:
        assert "mailto" not in first["params"]


def test_documented_endpoints_and_parameters():
    session = Session()
    run(scholarly.search(session, "openalex", "q", 7))
    run(scholarly.search(session, "crossref", "q", 7))
    run(scholarly.search(session, "arxiv", "ti:transformers", 7))
    run(scholarly.search(session, "dblp", "q", 7))
    urls = [(call["url"], call["params"]) for call in session.calls]
    assert urls[0] == ("https://api.openalex.org/works", {"search": "q", "per-page": 7})
    assert urls[1] == ("https://api.crossref.org/works", {"query.bibliographic": "q", "rows": 7})
    assert urls[2][0] == "https://export.arxiv.org/api/query" and urls[2][1]["search_query"] == "ti:transformers"
    assert urls[3] == ("https://dblp.org/search/publ/api", {"q": "q", "format": "json", "h": 7})
    run(scholarly.search(session, "arxiv", "plain words", 3))
    assert session.calls[-1]["params"]["search_query"] == "all:plain words"


def test_semantic_scholar_key_is_sent_only_when_set():
    session = Session()
    run(scholarly.search(session, "semantic_scholar", "q", 3))
    run(scholarly.search(session, "semantic_scholar", "q", 3, s2_key="k-123"))
    assert session.calls[0]["headers"] is None and session.calls[1]["headers"] == {"x-api-key": "k-123"}
    assert session.calls[0]["url"] == "https://api.semanticscholar.org/graph/v1/paper/search"


def test_pubmed_two_steps_share_the_ncbi_rate_and_stop_when_nothing_is_found():
    session = Session()
    records = run(scholarly.search(session, "pubmed", "q", 3))
    assert [call["url"].rsplit("/", 1)[-1] for call in session.calls] == ["esearch.fcgi", "esummary.fcgi"]
    assert {call["rate_key"] for call in session.calls} == {"ncbi"} and records[0]["pmid"] == "123"
    empty = Session(pubmed_ids=())
    assert run(scholarly.search(empty, "pubmed", "q", 3)) == [] and len(empty.calls) == 1


def test_identifiers_are_checked_before_any_request():
    session = Session()
    with pytest.raises(ScholarlyError):
        run(scholarly.get_arxiv(session, "not-an-id"))
    with pytest.raises(ScholarlyError):
        run(scholarly.work(session, "something else"))
    with pytest.raises(ScholarlyError):
        run(scholarly.search(session, "google_scholar", "q", 3))
    assert session.calls == []


def test_snowball_asks_openalex_for_references_or_citations():
    session = Session()
    seed, found = run(scholarly.snowball(session, "10.1234/x", "references", 10))
    assert seed["openalex"] == "W1" and found
    # the DOI's "/" is sent percent-encoded (quote(..., safe=":")); OpenAlex resolves it like the plain "/" (CN-5,
    # checked live 2026-11-16: test_openalex_answers_the_encoded_doi_like_the_plain_one)
    assert session.calls[0]["url"] == "https://api.openalex.org/works/doi:10.1234%2Fx"
    assert session.calls[1]["params"]["filter"] == "openalex:W2|W3"
    session = Session()
    run(scholarly.snowball(session, "W1", "cited_by", 10))
    assert session.calls[1]["params"]["filter"] == "cites:W1"
    with pytest.raises(ScholarlyError):
        run(scholarly.snowball(Session(), "W1", "sideways", 10))


def test_not_found_answers_are_reported_not_invented():
    with pytest.raises(ScholarlyError, match="NOT FOUND"):
        run(scholarly.work(Session(status=404), "W9"))
    assert run(scholarly.crossref_doi(Session(status=404), "10.1/none")) is None


RECORDED = Path(__file__).parents[4] / "fixtures" / "openalex" / "cn5_doi_encoding.json"


class RecordedOpenAlex:
    """Answers /works/<path> from the answers recorded live on 2026-11-16, by the exact path asked."""

    def __init__(self):
        recorded = json.loads(RECORDED.read_text(encoding="utf-8"))
        self.by_path = {answer[form]["path"]: answer[form]["body"]
                        for answer in recorded["answers"] for form in ("plain", "encoded")}
        self.urls: list[str] = []

    async def get(self, service, url, params=None, headers=None, rate_key=None, accept_status=()):
        self.urls.append(url)
        path = url.removeprefix("https://api.openalex.org/works/")
        return Fetched(json.dumps(self.by_path[path]).encode()) if path in self.by_path else Fetched(b"{}", 404)


def test_openalex_answers_the_encoded_doi_like_the_plain_one():
    """CN-5: the percent-encoded path work() sends is answered with the same work as the plain one (live record)."""
    recorded = json.loads(RECORDED.read_text(encoding="utf-8"))
    for answer in recorded["answers"]:
        assert answer["plain"]["status"] == answer["encoded"]["status"] == 200
        assert answer["plain"]["body"] == answer["encoded"]["body"]
        session = RecordedOpenAlex()
        found = run(scholarly.work(session, answer["doi"]))
        assert session.urls == ["https://api.openalex.org/works/" + answer["encoded"]["path"]]
        assert found["id"] == answer["plain"]["body"]["id"]
